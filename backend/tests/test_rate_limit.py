from datetime import timedelta

import pytest
from fastapi import FastAPI
from sqlalchemy import update

from app.auth import rate_limit
from app.auth.models import RateLimitBucket
from app.db.session import SessionFactory
from tests.support import PASSWORD, make_client

pytestmark = pytest.mark.db

LOGIN = {"email": "ada@example.com", "password": "wrong password!!"}


async def _age_windows(session_factory: SessionFactory, by: timedelta) -> None:
    async with session_factory.begin() as db:
        await db.execute(
            update(RateLimitBucket).values(window_start=RateLimitBucket.window_start - by)
        )


async def test_failed_logins_are_limited_per_account(
    app: FastAPI, session_factory: SessionFactory
) -> None:
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        statuses = [
            (await client.post("/api/v1/auth/login", json=LOGIN)).status_code for _ in range(6)
        ]
        assert statuses == [401] * 5 + [429]

        limited = await client.post("/api/v1/auth/login", json=LOGIN)
        assert limited.json()["error"]["code"] == "rate_limited"
        retry_after = int(limited.headers["Retry-After"])
        assert 1 <= retry_after <= 60

        # Another account from the same address isn't affected by this account's limit.
        other = await client.post(
            "/api/v1/auth/login", json={**LOGIN, "email": "grace@example.com"}
        )
        assert other.status_code == 401

        # Once the window has passed, attempts are allowed again.
        await _age_windows(session_factory, timedelta(minutes=2))
        assert (await client.post("/api/v1/auth/login", json=LOGIN)).status_code == 401


async def test_registration_is_limited_per_ip(
    app: FastAPI, session_factory: SessionFactory
) -> None:
    async with make_client(app, ip="10.0.0.1") as client, make_client(app, ip="10.0.0.2") as other:
        await client.get("/api/v1/auth/csrf")
        await other.get("/api/v1/auth/csrf")
        for n in range(rate_limit.REGISTER_PER_IP.limit):
            body = {"email": f"user{n}@example.com", "password": PASSWORD}
            assert (await client.post("/api/v1/auth/register", json=body)).status_code == 202
        body = {"email": "one-more@example.com", "password": PASSWORD}
        assert (await client.post("/api/v1/auth/register", json=body)).status_code == 429
        assert (await other.post("/api/v1/auth/register", json=body)).status_code == 202


async def test_password_reset_emails_are_limited_per_address(
    app: FastAPI, session_factory: SessionFactory
) -> None:
    async with make_client(app) as client:
        await client.get("/api/v1/auth/csrf")
        body = {"email": "ada@example.com"}
        statuses = [
            (await client.post("/api/v1/auth/forgot-password", json=body)).status_code
            for _ in range(4)
        ]
    assert statuses == [202, 202, 202, 429]


async def test_prune_removes_old_windows(session_factory: SessionFactory) -> None:
    await rate_limit.hit(session_factory, rate_limit.LOGIN_PER_IP, "subject")
    assert await rate_limit.prune(session_factory, older_than=timedelta(days=1)) == 0
    await _age_windows(session_factory, timedelta(days=2))
    assert await rate_limit.prune(session_factory, older_than=timedelta(days=1)) == 1
