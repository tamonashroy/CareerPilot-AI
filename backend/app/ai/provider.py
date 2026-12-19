"""The interface every LLM provider implements. Providers return raw JSON text; validation against
the Pydantic schema, retries and logging happen once, in `app.ai.service`."""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Role = Literal["user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True)
class LLMRequest:
    system: str
    messages: list[Message]
    # The JSON schema the reply must follow. Each provider adapts it to what its API accepts.
    json_schema: dict[str, Any]
    max_tokens: int = 16000


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    extra: dict[str, Any] = field(default_factory=dict)


class LLMError(Exception):
    """A provider call that produced no usable reply.

    `transient` errors (rate limits, network, server errors) are worth retrying later. The others
    (bad credentials, refusal, truncated output) are not.
    """

    def __init__(self, code: str, message: str, *, transient: bool) -> None:
        super().__init__(message)
        self.code = code
        self.transient = transient


class LLMProvider(Protocol):
    name: str
    model: str
    # The most document text one call can take. Callers split longer documents into parts.
    max_part_chars: int
    # True for small models, which follow a short prompt better than a thorough one.
    compact_prompts: bool

    async def complete_json(self, request: LLMRequest) -> LLMResponse: ...
