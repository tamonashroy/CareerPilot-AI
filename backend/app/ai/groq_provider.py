"""Open-weight models (GPT-OSS, Qwen) hosted by Groq, through its OpenAI-compatible REST API.

Groq limits tokens per minute, and a request whose input plus `max_completion_tokens` is over that
limit can be refused outright. So the reply budget is sized to fit, and rate-limit waits happen
here: they last up to a minute, far longer than the queue's first backoff.
"""

import asyncio
import json
import logging
from typing import Any

import httpx

from app.ai.provider import LLMError, LLMRequest, LLMResponse, Message

logger = logging.getLogger(__name__)

API_URL = "https://api.groq.com/openai/v1/chat/completions"
# The most time one call spends waiting. The waits Groq asks for can be short and repeated.
MAX_TOTAL_WAIT_SECONDS = 180.0
DEFAULT_WAIT_SECONDS = 30.0
# A longer wait than this means a daily limit, not the per-minute one.
MAX_WAIT_SECONDS = 90.0
# Deliberately pessimistic (English is nearer 4), so the estimate errs towards fitting.
CHARS_PER_TOKEN = 3.3
MIN_REPLY_TOKENS = 1000
# Even without a tight token limit, one reply can only hold so many facts.
MAX_PART_CHARS = 40_000


def strict_schema(node: Any) -> Any:
    """Adapts a JSON schema to Groq's strict mode, where every property must be required (optional
    ones are already nullable), and drops labels that only cost tokens."""
    if isinstance(node, list):
        return [strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    result: dict[str, Any] = {}
    for key, value in node.items():
        if key in ("properties", "$defs"):
            # The keys here are names, not schema keywords: a property may be called "title".
            result[key] = {name: strict_schema(child) for name, child in value.items()}
        elif key in ("title", "default"):
            continue
        elif key == "description" and value.startswith("{"):
            continue  # constraints such as "{maxLength: 300}", which Pydantic checks anyway
        else:
            result[key] = strict_schema(value)
    if "properties" in result:
        result["required"] = list(result["properties"])
        result["additionalProperties"] = False
    return result


def _estimate_tokens(system: str, messages: list[Message], schema: dict[str, Any]) -> int:
    chars = len(system) + sum(len(m.content) for m in messages)
    chars += len(json.dumps(schema, separators=(",", ":")))
    return int(chars / CHARS_PER_TOKEN) + 100


def _wait_seconds(response: httpx.Response) -> float:
    try:
        return max(float(response.headers["retry-after"]), 1.0)
    except (KeyError, ValueError):
        return DEFAULT_WAIT_SECONDS


def _error_for(response: httpx.Response) -> LLMError:
    status = response.status_code
    # Only `message` and `code` are read: the error body can also echo generated CV content.
    try:
        error = response.json()["error"]
        message, code = str(error.get("message", "")), str(error.get("code", ""))
    except (ValueError, KeyError, TypeError, AttributeError):
        message, code = "", ""
    if status in (401, 403):
        return LLMError("ai_auth_failed", "The AI provider rejected the API key.", transient=False)
    if status == 413:
        return LLMError(
            "ai_request_too_large",
            "This CV is too long for the AI provider's current plan.",
            transient=False,
        )
    if code == "json_validate_failed":
        if "max completion tokens" in message.lower():
            return _truncated()
        return LLMError("ai_error", "The AI provider produced invalid JSON.", transient=True)
    if status in (408, 498) or status >= 500:
        return LLMError("ai_error", f"AI provider error {status}.", transient=True)
    return LLMError(
        "ai_bad_request", f"The AI provider rejected the request: {message}", transient=False
    )


def _truncated() -> LLMError:
    return LLMError(
        "ai_output_truncated", "The AI's reply was too long and was cut off.", transient=False
    )


class GroqProvider:
    name = "groq"

    def __init__(
        self,
        api_key: str,
        model: str,
        tokens_per_minute: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._transport = transport
        self._tokens_per_minute = tokens_per_minute
        self.model = model
        # Leaves room for the prompt, the schema, and a reply longer than the text it quotes.
        self.max_part_chars = min(tokens_per_minute * 3 // 4, MAX_PART_CHARS)

    async def complete_json(self, request: LLMRequest) -> LLMResponse:
        schema = strict_schema(request.json_schema)
        messages = request.messages
        room = self._tokens_per_minute - _estimate_tokens(request.system, messages, schema)
        if room < request.max_tokens and any(m.role == "assistant" for m in messages):
            # A correction turn: leave out the rejected reply so the new one has room. The
            # validation errors, in the last message, still say what to fix.
            messages = [m for m in messages if m.role != "assistant"]
            room = self._tokens_per_minute - _estimate_tokens(request.system, messages, schema)
        if room < MIN_REPLY_TOKENS:
            raise LLMError(
                "ai_request_too_large",
                "This CV is too long for the AI provider's current plan.",
                transient=False,
            )
        response = await self._post(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": request.system},
                    *({"role": m.role, "content": m.content} for m in messages),
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "result", "strict": True, "schema": schema},
                },
                "max_completion_tokens": min(request.max_tokens, room),
                # Extraction is copying, not problem solving, and reasoning uses up the limit.
                "reasoning_effort": "low",
                "temperature": 0,
            }
        )
        try:
            body = response.json()
            choice = body["choices"][0]
            text = choice["message"]["content"] or ""
            usage = body["usage"]
            result = LLMResponse(
                text=text,
                model=body["model"],
                input_tokens=usage["prompt_tokens"],
                output_tokens=usage["completion_tokens"],
                extra={"request_id": body.get("id")},
            )
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(
                "ai_error", "The AI provider sent an unreadable reply.", transient=True
            ) from exc
        if choice.get("finish_reason") == "length":
            raise _truncated()
        return result

    async def _post(self, payload: dict[str, Any]) -> httpx.Response:
        async with httpx.AsyncClient(
            headers=self._headers, timeout=120.0, transport=self._transport
        ) as client:
            waited = 0.0
            while True:
                try:
                    response = await client.post(API_URL, json=payload)
                except httpx.TransportError as exc:
                    raise LLMError(
                        "ai_unreachable", "Couldn't reach the AI provider.", transient=True
                    ) from exc
                if response.is_success:
                    return response
                if response.status_code != 429:
                    raise _error_for(response)
                wait = _wait_seconds(response)
                if wait > MAX_WAIT_SECONDS:
                    raise LLMError(
                        "ai_quota_exceeded",
                        "The AI provider's usage limit is reached for now. Try again later.",
                        transient=False,
                    )
                if waited + wait > MAX_TOTAL_WAIT_SECONDS:
                    raise LLMError(
                        "ai_rate_limited", "The AI provider is rate limiting us.", transient=True
                    )
                logger.info("ai_rate_limit_wait", extra={"wait_seconds": wait})
                await asyncio.sleep(wait)
                waited += wait
