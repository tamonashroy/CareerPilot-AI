from datetime import timedelta

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update

from app.auth.models import AuthToken, User, UserSession
from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.auth.sessions import now
from app.db.session import SessionFactory
from tests.support import PASSWORD, Accounts, Outbox, drain_jobs, make_client

pytestmark = pytest.mark.db

EMAIL = "ada@example.com"


async def _register(app: FastAPI, email: str = EMAIL, password: str = PASSWORD) -> int:
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        response = await client.post(
            "/api/v1/auth/register", json={"email": email, "password": password}
        )
    return response.status_code


async def _session_count(session_factory: SessionFactory) -> int:
    async with session_factory() as db:
        return await db.scalar(select(func.count()).select_from(UserSession)) or 0


async def test_password_hashing() -> None:
    hashed = await hash_password(PASSWORD)
    assert hashed.startswith("$argon2id$")
    assert await verify_password(hashed, PASSWORD)
    assert not await verify_password(hashed, PASSWORD + "x")
    assert not await verify_password(None, PASSWORD)
    assert not await verify_password("not a hash", PASSWORD)
    assert not needs_rehash(hashed)


async def test_full_email_flow(accounts: Accounts, session_factory: SessionFactory) -> None:
    client = await accounts.signed_in("Ada@Example.com")
    me = (await client.get("/api/v1/auth/me")).json()
    assert me["email"] == "ada@example.com"
    assert me["role"] == "user"
    assert me["email_verified"] is True
    assert me["has_password"] is True
    assert me["google_linked"] is False

    response = await client.post("/api/v1/auth/logout")
    assert response.status_code == 204
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    assert await _session_count(session_factory) == 0


async def test_session_cookie_flags(accounts: Accounts) -> None:
    client = await accounts.signed_in(EMAIL)
    client.cookies.clear()
    await client.get("/api/v1/auth/csrf")
    response = await client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("cp_session="))
    assert "HttpOnly" in session_cookie
    assert "SameSite=lax" in session_cookie
    assert "Path=/" in session_cookie
    csrf_cookie = next(c for c in cookies if c.startswith("cp_csrf="))
    assert "HttpOnly" not in csrf_cookie


async def test_registration_does_not_reveal_existing_accounts(
    app: FastAPI, session_factory: SessionFactory, outbox: Outbox
) -> None:
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        body = {"email": EMAIL, "password": PASSWORD}
        first = await client.post("/api/v1/auth/register", json=body)
        second = await client.post("/api/v1/auth/register", json=body)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()

    await drain_jobs(session_factory)
    subjects = [m.subject for m in outbox.to(EMAIL)]
    assert subjects == [
        "Confirm your CareerPilot AI email address",
        "You already have a CareerPilot AI account",
    ]


async def test_weak_password_is_rejected(app: FastAPI, session_factory: SessionFactory) -> None:
    assert await _register(app, password="too short") == 422


async def test_login_rules(app: FastAPI, session_factory: SessionFactory, outbox: Outbox) -> None:
    await _register(app)
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")

        unverified = await client.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}
        )
        assert unverified.status_code == 403
        assert unverified.json()["error"]["code"] == "email_not_verified"

        wrong = await client.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": "wrong password!!"}
        )
        unknown = await client.post(
            "/api/v1/auth/login", json={"email": "nobody@example.com", "password": PASSWORD}
        )
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()
    assert await _session_count(session_factory) == 0


async def test_verification_link_works_once(
    app: FastAPI, session_factory: SessionFactory, outbox: Outbox
) -> None:
    await _register(app)
    await drain_jobs(session_factory)
    token = outbox.last_token(EMAIL)
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        assert (
            await client.post("/api/v1/auth/verify-email", json={"token": token})
        ).status_code == 200
        again = await client.post("/api/v1/auth/verify-email", json={"token": token})
        assert again.status_code == 400
        assert again.json()["error"]["code"] == "invalid_token"


async def test_expired_verification_link(
    app: FastAPI, session_factory: SessionFactory, outbox: Outbox
) -> None:
    await _register(app)
    await drain_jobs(session_factory)
    async with session_factory.begin() as db:
        await db.execute(update(AuthToken).values(expires_at=now() - timedelta(seconds=1)))
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        response = await client.post(
            "/api/v1/auth/verify-email", json={"token": outbox.last_token(EMAIL)}
        )
    assert response.status_code == 400


async def test_resend_replaces_the_old_link(
    app: FastAPI, session_factory: SessionFactory, outbox: Outbox
) -> None:
    await _register(app)
    await drain_jobs(session_factory)
    old_token = outbox.last_token(EMAIL)
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        response = await client.post("/api/v1/auth/resend-verification", json={"email": EMAIL})
        assert response.status_code == 202
        await drain_jobs(session_factory)
        new_token = outbox.last_token(EMAIL)
        assert new_token != old_token
        old = await client.post("/api/v1/auth/verify-email", json={"token": old_token})
        assert old.status_code == 400
        new = await client.post("/api/v1/auth/verify-email", json={"token": new_token})
        assert new.status_code == 200


async def test_password_reset_signs_out_everywhere(
    accounts: Accounts, app: FastAPI, session_factory: SessionFactory, outbox: Outbox
) -> None:
    signed_in = await accounts.signed_in(EMAIL)
    async with make_client(app) as other:
        await other.get("/api/v1/auth/csrf")
        response = await other.post("/api/v1/auth/forgot-password", json={"email": EMAIL})
        assert response.status_code == 202
        await drain_jobs(session_factory)
        token = outbox.last_token(EMAIL)

        new_password = "a brand new long password"
        response = await other.post(
            "/api/v1/auth/reset-password", json={"token": token, "password": new_password}
        )
        assert response.status_code == 200
        assert (await signed_in.get("/api/v1/auth/me")).status_code == 401

        old = await other.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert old.status_code == 401
        new = await other.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": new_password}
        )
        assert new.status_code == 200

        reused = await other.post(
            "/api/v1/auth/reset-password", json={"token": token, "password": new_password}
        )
        assert reused.status_code == 400


async def test_forgot_password_does_not_reveal_accounts(
    app: FastAPI, session_factory: SessionFactory, outbox: Outbox
) -> None:
    await _register(app)
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        known = await client.post("/api/v1/auth/forgot-password", json={"email": EMAIL})
        unknown = await client.post(
            "/api/v1/auth/forgot-password", json={"email": "nobody@example.com"}
        )
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()


async def test_idle_session_expires(accounts: Accounts, session_factory: SessionFactory) -> None:
    client = await accounts.signed_in(EMAIL)
    async with session_factory.begin() as db:
        await db.execute(update(UserSession).values(last_seen_at=now() - timedelta(days=15)))
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    assert await _session_count(session_factory) == 0


async def test_absolute_session_expiry(accounts: Accounts, session_factory: SessionFactory) -> None:
    client = await accounts.signed_in(EMAIL)
    async with session_factory.begin() as db:
        await db.execute(update(UserSession).values(expires_at=now() - timedelta(seconds=1)))
    assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_login_replaces_the_browsers_old_session(
    accounts: Accounts, session_factory: SessionFactory
) -> None:
    client = await accounts.signed_in(EMAIL)
    old_cookie = client.cookies.get("cp_session")
    response = await client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert response.status_code == 200
    assert client.cookies.get("cp_session") != old_cookie
    assert await _session_count(session_factory) == 1


async def test_email_is_stored_lowercase(
    accounts: Accounts, session_factory: SessionFactory
) -> None:
    await accounts.signed_in("  MiXeD@Example.COM ")
    async with session_factory() as db:
        assert await db.scalar(select(User.email)) == "mixed@example.com"
