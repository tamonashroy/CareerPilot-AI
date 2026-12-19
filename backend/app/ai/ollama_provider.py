"""Models running on our own hardware through Ollama. No key, no cost, and no text leaves it."""

from typing import Any

import httpx

from app.ai.provider import LLMError, LLMRequest, LLMResponse
from app.ai.schema import estimate_tokens, strict_schema

# Ollama replies only once the whole answer is written, which takes minutes on a CPU. The job's
# own timeout is the real limit.
REPLY_TIMEOUT_SECONDS = 1800.0
MIN_REPLY_TOKENS = 1000
# A good reply to a full part is about half this. A small model that starts repeating itself would
# otherwise go on until the context is full.
MAX_REPLY_TOKENS = 3500


class OllamaProvider:
    name = "ollama"
    compact_prompts = True

    def __init__(
        self,
        base_url: str,
        model: str,
        context_tokens: int,
        max_part_chars: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"{base_url.rstrip('/')}/api/chat"
        self._context_tokens = context_tokens
        self._transport = transport
        self.model = model
        self.max_part_chars = max_part_chars

    async def complete_json(self, request: LLMRequest) -> LLMResponse:
        schema = strict_schema(request.json_schema, keep_limits=True)
        messages = request.messages
        # Ollama silently cuts a prompt that doesn't fit the context, so make sure it does. The
        # schema steers the output without being part of the prompt.
        room = self._context_tokens - estimate_tokens(request.system, messages)
        if room < self._context_tokens // 2 and any(m.role == "assistant" for m in messages):
            # A correction turn: leave out the rejected reply so the new one has room.
            messages = [m for m in messages if m.role != "assistant"]
            room = self._context_tokens - estimate_tokens(request.system, messages)
        if room < MIN_REPLY_TOKENS:
            raise LLMError(
                "ai_request_too_large",
                "This CV is too long for the AI model's context size.",
                transient=False,
            )
        body = await self._post(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": request.system},
                    *({"role": m.role, "content": m.content} for m in messages),
                ],
                "format": schema,
                "stream": False,
                "options": {
                    "temperature": 0,
                    "num_ctx": self._context_tokens,
                    "num_predict": min(request.max_tokens, room, MAX_REPLY_TOKENS),
                },
            }
        )
        try:
            result = LLMResponse(
                text=body["message"]["content"],
                model=body["model"],
                # Missing when Ollama reuses a cached prompt.
                input_tokens=body.get("prompt_eval_count", 0),
                output_tokens=body["eval_count"],
            )
        except (KeyError, TypeError) as exc:
            raise LLMError("ai_error", "Ollama sent an unreadable reply.", transient=True) from exc
        if body.get("done_reason") == "length":
            raise LLMError(
                "ai_output_truncated",
                "The AI's reply was too long and was cut off.",
                transient=False,
            )
        return result

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        timeout = httpx.Timeout(REPLY_TIMEOUT_SECONDS, connect=10.0)
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
                response = await client.post(self._url, json=payload)
        except httpx.TransportError as exc:
            raise LLMError("ai_unreachable", "Couldn't reach Ollama.", transient=True) from exc
        if response.status_code == 404:
            raise LLMError(
                "ai_model_missing",
                f"The AI model {self.model} isn't downloaded yet. Try again in a few minutes.",
                transient=False,
            )
        if not response.is_success:
            raise LLMError(
                "ai_error",
                f"Ollama error {response.status_code}.",
                transient=response.status_code >= 500,
            )
        try:
            body: dict[str, Any] = response.json()
        except ValueError as exc:
            raise LLMError("ai_error", "Ollama sent an unreadable reply.", transient=True) from exc
        return body
