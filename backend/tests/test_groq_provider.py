"""The Groq provider, against a fake HTTP transport: request shape, limits and error mapping."""

import asyncio
import json
from collections.abc import Callable
from typing import Any

import anthropic
import httpx
import pytest

from app.ai.groq_provider import GroqProvider, strict_schema
from app.ai.provider import LLMError, LLMRequest, Message
from app.ai.service import load_prompt
from app.profile.schemas import CvExtraction

SCHEMA = anthropic.transform_schema(CvExtraction)


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waited: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return waited


def _ok(finish_reason: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "req-1",
            "model": "openai/gpt-oss-120b",
            "choices": [{"message": {"content": "{}"}, "finish_reason": finish_reason}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3},
        },
    )


def _provider(
    handler: Callable[[httpx.Request], httpx.Response], tokens_per_minute: int = 8000
) -> GroqProvider:
    return GroqProvider(
        "test-key", "openai/gpt-oss-120b", tokens_per_minute, httpx.MockTransport(handler)
    )


def _request(*messages: Message) -> LLMRequest:
    return LLMRequest(
        system="Extract.", messages=list(messages) or [Message("user", "CV")], json_schema=SCHEMA
    )


def _assert_strict(node: Any) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("properties"), dict):
            assert node["required"] == list(node["properties"])
            assert node["additionalProperties"] is False
        for value in node.values():
            _assert_strict(value)
    elif isinstance(node, list):
        for value in node:
            _assert_strict(value)


def test_strict_schema_requires_every_property_and_keeps_a_field_called_title() -> None:
    schema = strict_schema(SCHEMA)
    _assert_strict(schema)
    experience = schema["$defs"]["ExtractedExperience"]
    assert experience["properties"]["title"] == {"type": "string"}
    assert "title" not in experience


async def test_sends_a_strict_request_and_reads_the_reply() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _ok()

    response = await _provider(handler).complete_json(_request())
    assert (response.text, response.input_tokens, response.output_tokens) == ("{}", 12, 3)
    assert sent[0].headers["authorization"] == "Bearer test-key"
    body = json.loads(sent[0].content)
    assert body["response_format"]["json_schema"]["strict"] is True
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


async def test_a_full_part_and_its_correction_fit_the_free_plan() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _ok()

    provider = _provider(handler)
    system = load_prompt("cv_extract", "v3").system
    part = Message("user", "x" * provider.max_part_chars)
    rejected = Message("assistant", "y" * 10_000)
    for messages in ([part], [part, rejected, Message("user", "Fix these errors")]):
        await provider.complete_json(LLMRequest(system, messages, SCHEMA))

    for body in bodies:
        assert 3000 < body["max_completion_tokens"] < 8000
    # The rejected reply is left out of the correction to make room.
    assert [m["role"] for m in bodies[1]["messages"]] == ["system", "user", "user"]


async def test_waits_out_the_per_minute_limit(sleeps: list[float]) -> None:
    replies = [httpx.Response(429, headers={"retry-after": "42"}), _ok()]
    await _provider(lambda _: replies.pop(0)).complete_json(_request())
    assert sleeps == [42.0]


async def test_gives_up_waiting_eventually(sleeps: list[float]) -> None:
    with pytest.raises(LLMError) as caught:
        await _provider(lambda _: httpx.Response(429)).complete_json(_request())
    assert (caught.value.code, caught.value.transient) == ("ai_rate_limited", True)
    assert sum(sleeps) == 180


async def test_a_daily_limit_fails_at_once(sleeps: list[float]) -> None:
    limited = httpx.Response(429, headers={"retry-after": "5000"})
    with pytest.raises(LLMError) as caught:
        await _provider(lambda _: limited).complete_json(_request())
    assert (caught.value.code, caught.value.transient) == ("ai_quota_exceeded", False)
    assert sleeps == []


@pytest.mark.parametrize(
    ("response", "code", "transient"),
    [
        (httpx.Response(401), "ai_auth_failed", False),
        (httpx.Response(413), "ai_request_too_large", False),
        (httpx.Response(400, json={"error": {"message": "bad"}}), "ai_bad_request", False),
        (
            httpx.Response(400, json={"error": {"message": "x", "code": "json_validate_failed"}}),
            "ai_error",
            True,
        ),
        (httpx.Response(503, text="down"), "ai_error", True),
        (httpx.Response(200, text="not json"), "ai_error", True),
        (_ok("length"), "ai_output_truncated", False),
    ],
)
async def test_errors_are_mapped(response: httpx.Response, code: str, transient: bool) -> None:
    with pytest.raises(LLMError) as caught:
        await _provider(lambda _: response).complete_json(_request())
    assert (caught.value.code, caught.value.transient) == (code, transient)


async def test_error_text_never_echoes_generated_content() -> None:
    error = {"message": "bad", "failed_generation": "SECRET-CV-CONTENT"}
    with pytest.raises(LLMError) as caught:
        await _provider(lambda _: httpx.Response(400, json={"error": error})).complete_json(
            _request()
        )
    assert "SECRET" not in str(caught.value)


async def test_network_failure_is_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    with pytest.raises(LLMError) as caught:
        await _provider(handler).complete_json(_request())
    assert (caught.value.code, caught.value.transient) == ("ai_unreachable", True)
