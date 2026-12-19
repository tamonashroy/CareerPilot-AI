"""Claude through the official Anthropic SDK."""

import anthropic
from anthropic.types.beta import (
    BetaAssistantMessageParam,
    BetaMessageParam,
    BetaOutputConfigParam,
    BetaUserMessageParam,
)

from app.ai.provider import LLMError, LLMRequest, LLMResponse

# On a policy decline the API re-runs the request on a fallback model it picks for the category.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    name = "anthropic"
    compact_prompts = False
    max_part_chars = 100_000  # every CV the parser accepts

    def __init__(self, api_key: str, model: str) -> None:
        # The SDK retries rate limits, overloads and connection errors twice by itself.
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=300.0)
        self.model = model

    async def complete_json(self, request: LLMRequest) -> LLMResponse:
        messages: list[BetaMessageParam] = [
            BetaUserMessageParam(role="user", content=m.content)
            if m.role == "user"
            else BetaAssistantMessageParam(role="assistant", content=m.content)
            for m in request.messages
        ]
        output_config: BetaOutputConfigParam = {
            "effort": "medium",
            "format": {
                "type": "json_schema",
                "schema": anthropic.transform_schema(request.json_schema),
            },
        }
        try:
            response = await self._client.beta.messages.create(
                model=self.model,
                max_tokens=request.max_tokens,
                system=request.system,
                messages=messages,
                output_config=output_config,
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except (
            anthropic.AuthenticationError,
            anthropic.PermissionDeniedError,
        ) as exc:
            raise LLMError(
                "ai_auth_failed", "The AI provider rejected the API key.", transient=False
            ) from exc
        except (anthropic.BadRequestError, anthropic.NotFoundError) as exc:
            raise LLMError(
                "ai_bad_request",
                f"The AI provider rejected the request: {exc.message}",
                transient=False,
            ) from exc
        except anthropic.RateLimitError as exc:
            raise LLMError(
                "ai_rate_limited", "The AI provider is rate limiting us.", transient=True
            ) from exc
        except anthropic.APIStatusError as exc:
            transient = exc.status_code >= 500
            raise LLMError(
                "ai_error", f"AI provider error {exc.status_code}.", transient=transient
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(
                "ai_unreachable", "Couldn't reach the AI provider.", transient=True
            ) from exc

        usage = response.usage
        input_tokens = (
            usage.input_tokens
            + (usage.cache_creation_input_tokens or 0)
            + (usage.cache_read_input_tokens or 0)
        )
        if response.stop_reason == "refusal":
            raise LLMError(
                "ai_refused", "The AI declined to process this document.", transient=False
            )
        if response.stop_reason == "max_tokens":
            raise LLMError(
                "ai_output_truncated",
                "The AI's reply was too long and was cut off.",
                transient=False,
            )

        text = "".join(block.text for block in response.content if block.type == "text")
        return LLMResponse(
            text=text,
            model=response.model,
            input_tokens=input_tokens,
            output_tokens=usage.output_tokens,
            extra={"request_id": response._request_id},
        )
