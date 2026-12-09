import pytest
from fastapi import FastAPI

from app.auth.csrf import token_is_valid
from app.auth.sessions import new_csrf_token
from app.core.config import get_settings
from app.db.session import SessionFactory
from tests.support import PASSWORD, Accounts, make_client

pytestmark = pytest.mark.db

BODY = {"email": "ada@example.com", "password": PASSWORD}


def test_token_is_bound_to_its_session() -> None:
    settings = get_settings()
    token = new_csrf_token(settings, "session-a")
    assert token_is_valid(settings, token, "session-a")
    assert not token_is_valid(settings, token, "session-b")
    assert not token_is_valid(settings, token, None)
    assert not token_is_valid(settings, token + "x", "session-a")
    assert not token_is_valid(settings, "garbage", "session-a")


def _assert_csrf_failed(status: int, body: dict[str, object]) -> None:
    assert status == 403
    assert body["error"]["code"] == "csrf_failed"  # type: ignore[index]


async def test_write_without_token_is_refused(
    app: FastAPI, session_factory: SessionFactory
) -> None:
    async with make_client(app, csrf=False) as client:
        await client.get("/api/v1/auth/csrf")
        response = await client.post("/api/v1/auth/register", json=BODY)
    _assert_csrf_failed(response.status_code, response.json())


async def test_header_must_match_cookie(app: FastAPI, session_factory: SessionFactory) -> None:
    async with make_client(app, csrf=False) as client:
        await client.get("/api/v1/auth/csrf")
        forged = new_csrf_token(get_settings(), None)  # valid, but not this browser's cookie
        response = await client.post(
            "/api/v1/auth/register", json=BODY, headers={"X-CSRF-Token": forged}
        )
    _assert_csrf_failed(response.status_code, response.json())


async def test_unsigned_token_is_refused(app: FastAPI, session_factory: SessionFactory) -> None:
    async with make_client(app, csrf=False) as client:
        client.cookies.set("cp_csrf", "made.up", domain="app.test")
        response = await client.post(
            "/api/v1/auth/register", json=BODY, headers={"X-CSRF-Token": "made.up"}
        )
    _assert_csrf_failed(response.status_code, response.json())


async def test_token_from_before_sign_in_stops_working(accounts: Accounts) -> None:
    client = await accounts.signed_in("ada@example.com")
    stale = new_csrf_token(get_settings(), None)
    client.cookies.set("cp_csrf", stale, domain="app.test")
    response = await client.post("/api/v1/auth/logout")
    _assert_csrf_failed(response.status_code, response.json())


async def test_foreign_origin_is_refused(app: FastAPI, session_factory: SessionFactory) -> None:
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        refused = await client.post(
            "/api/v1/auth/register", json=BODY, headers={"Origin": "https://evil.example"}
        )
        allowed = await client.post(
            "/api/v1/auth/register", json=BODY, headers={"Origin": "http://app.test"}
        )
    _assert_csrf_failed(refused.status_code, refused.json())
    assert allowed.status_code == 202


async def test_reads_do_not_need_a_token(app: FastAPI) -> None:
    async with make_client(app, csrf=False) as client:
        response = await client.get("/api/v1/auth/providers")
    assert response.status_code == 200
