"""The Ollama provider, against a fake HTTP transport: request shape, limits and error mapping."""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.ai.ollama_provider import OllamaProvider
from app.ai.provider import LLMError, LLMRequest, Message
from app.ai.service import load_prompt
from app.core.config import Settings
from app.profile.extraction import PROMPT_NAME, PROMPT_VERSION
from app.profile.schemas import CvExtraction

SCHEMA = CvExtraction.model_json_schema()


def _ok(done_reason: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "qwen2.5:3b",
            "message": {"role": "assistant", "content": "{}"},
            "done_reason": done_reason,
            "prompt_eval_count": 12,
            "eval_count": 3,
        },
    )


def _provider(handler: Callable[[httpx.Request], httpx.Response]) -> OllamaProvider:
    defaults = Settings.model_fields
    return OllamaProvider(
        "http://ollama:11434/",
        "qwen2.5:3b",
        defaults["ollama_context_tokens"].default,
        defaults["ollama_part_chars"].default,
        httpx.MockTransport(handler),
    )


def _request(*messages: Message) -> LLMRequest:
    return LLMRequest("Extract.", list(messages) or [Message("user", "CV")], SCHEMA)


async def test_sends_a_constrained_request_and_reads_the_reply() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _ok()

    response = await _provider(handler).complete_json(_request())
    assert (response.text, response.input_tokens, response.output_tokens) == ("{}", 12, 3)
    assert str(sent[0].url) == "http://ollama:11434/api/chat"
    body = json.loads(sent[0].content)
    assert body["stream"] is False
    # Dates are held to their format as the model writes. Ollama ignores patterns with \d.
    start = body["format"]["$defs"]["ExtractedExperience"]["properties"]["start_date"]
    assert start["anyOf"][0]["pattern"].startswith("^[0-9]{4}")


async def test_a_full_part_and_its_correction_fit_the_context() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _ok()

    provider = _provider(handler)
    system = load_prompt(PROMPT_NAME, PROMPT_VERSION).system
    part = Message("user", "x" * provider.max_part_chars)
    rejected = Message("assistant", "y" * 12_000)
    for messages in ([part], [part, rejected, Message("user", "Fix these errors")]):
        await provider.complete_json(LLMRequest(system, messages, SCHEMA))
    for body in bodies:
        assert body["options"]["num_ctx"] == 8192
        assert 3000 < body["options"]["num_predict"] < 8192
    assert [m["role"] for m in bodies[1]["messages"]] == ["system", "user", "user"]


async def test_a_prompt_that_cannot_fit_is_refused_not_silently_cut() -> None:
    with pytest.raises(LLMError) as caught:
        await _provider(lambda _: _ok()).complete_json(_request(Message("user", "x" * 30_000)))
    assert (caught.value.code, caught.value.transient) == ("ai_request_too_large", False)


@pytest.mark.parametrize(
    ("response", "code", "transient"),
    [
        (httpx.Response(404, json={"error": "model not found"}), "ai_model_missing", False),
        (httpx.Response(400, json={"error": "bad"}), "ai_error", False),
        (httpx.Response(503, json={"error": "busy"}), "ai_error", True),
        (httpx.Response(200, text="not json"), "ai_error", True),
        (httpx.Response(200, json={}), "ai_error", True),
        (_ok("length"), "ai_output_truncated", False),
    ],
)
async def test_errors_are_mapped(response: httpx.Response, code: str, transient: bool) -> None:
    with pytest.raises(LLMError) as caught:
        await _provider(lambda _: response).complete_json(_request())
    assert (caught.value.code, caught.value.transient) == (code, transient)


async def test_ollama_not_running_is_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(LLMError) as caught:
        await _provider(handler).complete_json(_request())
    assert (caught.value.code, caught.value.transient) == ("ai_unreachable", True)
