"""Runs a structured AI task: call the provider, validate the reply against a Pydantic model, retry
once with the validation errors, and log every attempt to `ai_calls`.

Untrusted text (CVs, job descriptions) must arrive in `data`, which goes into the user message
inside a named data block. It never goes into the system prompt.
"""

import json
import logging
import time
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.ai.anthropic_provider import AnthropicProvider
from app.ai.groq_provider import GroqProvider
from app.ai.mock_provider import MockProvider
from app.ai.models import AICall
from app.ai.ollama_provider import OllamaProvider
from app.ai.pricing import cost_usd
from app.ai.provider import LLMError, LLMProvider, LLMRequest, Message
from app.core.config import get_settings
from app.db.session import SessionFactory

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"
MAX_ERRORS_SHOWN = 20


class AINotConfiguredError(Exception):
    pass


class AIOutputInvalidError(Exception):
    """The reply failed validation twice. Carries the last errors, without any input values."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("AI output failed validation after a retry")
        self.errors = errors


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    system: str

    @property
    def id(self) -> str:
        return f"{self.name}_{self.version}"


@lru_cache
def load_prompt(name: str, version: str) -> Prompt:
    system = (PROMPTS_DIR / f"{name}_{version}.md").read_text(encoding="utf-8").strip()
    return Prompt(name=name, version=version, system=system)


@lru_cache
def get_provider() -> LLMProvider:
    settings = get_settings()
    if settings.llm_provider == "mock":
        return MockProvider()
    if settings.llm_provider == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            context_tokens=settings.ollama_context_tokens,
            max_part_chars=settings.ollama_part_chars,
        )
    if settings.llm_provider == "groq":
        key = settings.groq_api_key.get_secret_value()
        if not key:
            raise AINotConfiguredError("GROQ_API_KEY is not set")
        return GroqProvider(
            api_key=key,
            model=settings.groq_model,
            tokens_per_minute=settings.groq_tokens_per_minute,
        )
    key = settings.anthropic_api_key.get_secret_value()
    if not key:
        raise AINotConfiguredError("ANTHROPIC_API_KEY is not set")
    return AnthropicProvider(api_key=key, model=settings.anthropic_model)


def data_block(tag: str, text: str) -> str:
    """Wraps untrusted text in a named block. A closing tag inside the text can't end it early."""
    safe = text.replace(f"</{tag}>", f"</ {tag}>")
    return f"<{tag}>\n{safe}\n</{tag}>"


def _describe_errors(exc: ValidationError) -> list[str]:
    # include_input=False keeps CV text out of error messages, logs and the retry prompt.
    errors = exc.errors(include_input=False, include_url=False)
    described = [f"{'.'.join(str(p) for p in e['loc']) or '(root)'}: {e['msg']}" for e in errors]
    return described[:MAX_ERRORS_SHOWN]


async def run_structured[ModelT: BaseModel](
    session_factory: SessionFactory,
    *,
    owner_id: uuid.UUID | None,
    purpose: str,
    prompt: Prompt,
    user_message: str,
    output_model: type[ModelT],
) -> ModelT:
    provider = get_provider()
    schema = output_model.model_json_schema()
    messages = [Message("user", user_message)]
    errors: list[str] = []

    for attempt in (1, 2):
        request = LLMRequest(system=prompt.system, messages=list(messages), json_schema=schema)
        started = time.perf_counter()
        try:
            response = await provider.complete_json(request)
        except LLMError as exc:
            await _log_call(
                session_factory,
                owner_id=owner_id,
                purpose=purpose,
                provider=provider.name,
                model=provider.model,
                prompt=prompt,
                attempt=attempt,
                status="error",
                error_code=exc.code,
                started=started,
            )
            raise

        try:
            result = output_model.model_validate_json(response.text)
        except ValidationError as exc:
            errors = _describe_errors(exc)
            await _log_call(
                session_factory,
                owner_id=owner_id,
                purpose=purpose,
                provider=provider.name,
                model=response.model,
                prompt=prompt,
                attempt=attempt,
                status="invalid_output",
                error_code="validation_failed",
                started=started,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
            )
            logger.warning(
                "ai_output_invalid",
                extra={"purpose": purpose, "attempt": attempt, "errors": errors},
            )
            messages.append(Message("assistant", response.text))
            messages.append(
                Message(
                    "user",
                    "Your reply failed validation with these errors:\n"
                    + json.dumps(errors, indent=1)
                    + "\nReturn the complete corrected JSON. Change only what the errors require.",
                )
            )
            continue

        await _log_call(
            session_factory,
            owner_id=owner_id,
            purpose=purpose,
            provider=provider.name,
            model=response.model,
            prompt=prompt,
            attempt=attempt,
            status="succeeded",
            error_code=None,
            started=started,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )
        return result

    raise AIOutputInvalidError(errors)


async def _log_call(
    session_factory: SessionFactory,
    *,
    owner_id: uuid.UUID | None,
    purpose: str,
    provider: str,
    model: str,
    prompt: Prompt,
    attempt: int,
    status: str,
    error_code: str | None,
    started: float,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> None:
    latency_ms = int((time.perf_counter() - started) * 1000)
    cost = (
        cost_usd(model, input_tokens, output_tokens)
        if input_tokens is not None and output_tokens is not None
        else None
    )
    # Its own transaction, so the call is recorded even if the caller's work then fails.
    async with session_factory.begin() as db:
        db.add(
            AICall(
                owner_id=owner_id,
                purpose=purpose,
                provider=provider,
                model=model,
                prompt_version=prompt.id,
                attempt=attempt,
                status=status,
                error_code=error_code,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
            )
        )
    logger.info(
        "ai_call",
        extra={
            "purpose": purpose,
            "provider": provider,
            "model": model,
            "prompt_version": prompt.id,
            "attempt": attempt,
            "status": status,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": str(cost) if cost is not None else None,
            "latency_ms": latency_ms,
        },
    )
