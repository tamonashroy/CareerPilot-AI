"""A deterministic provider for tests. It replays scripted replies in order and records requests.

Only allowed with APP_ENV=test (see Settings), so it can never show invented data to a real user.
"""

from dataclasses import dataclass, field

from app.ai.provider import LLMError, LLMRequest, LLMResponse

MOCK_MODEL = "mock-model"


@dataclass
class MockProvider:
    name: str = "mock"
    model: str = MOCK_MODEL
    max_part_chars: int = 100_000
    compact_prompts: bool = False
    replies: list[str | LLMError] = field(default_factory=list)
    requests: list[LLMRequest] = field(default_factory=list)

    def script(self, *replies: str | LLMError) -> None:
        self.replies = list(replies)
        self.requests.clear()
        self.max_part_chars = 100_000
        self.compact_prompts = False

    async def complete_json(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if not self.replies:
            raise LLMError(
                "mock_exhausted", "The mock provider has no scripted reply.", transient=False
            )
        reply = self.replies.pop(0)
        if isinstance(reply, LLMError):
            raise reply
        prompt_chars = len(request.system) + sum(len(m.content) for m in request.messages)
        return LLMResponse(
            text=reply,
            model=MOCK_MODEL,
            input_tokens=prompt_chars // 4,
            output_tokens=len(reply) // 4,
        )
