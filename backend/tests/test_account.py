import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.auth.models import AuthToken, User, UserSession
from app.db.session import SessionFactory
from app.features.models import UserFeature
from tests.conftest import TEST_DATABASE_URL
from tests.support import PASSWORD, Accounts, make_client

pytestmark = pytest.mark.db

BACKEND_ROOT = Path(__file__).resolve().parents[1]


async def test_list_and_revoke_sessions(accounts: Accounts) -> None:
    first = await accounts.signed_in("ada@example.com")
    second = make_client(accounts.app)
    accounts.clients.append(second)
    await second.get("/api/v1/auth/csrf")
    await second.post("/api/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD})

    items = (await first.get("/api/v1/account/sessions")).json()["items"]
    assert len(items) == 2
    current = [i for i in items if i["current"]]
    other = [i for i in items if not i["current"]]
    assert len(current) == len(other) == 1

    assert (await first.delete(f"/api/v1/account/sessions/{other[0]['id']}")).status_code == 204
    assert (await second.get("/api/v1/auth/me")).status_code == 401
    assert (await first.get("/api/v1/auth/me")).status_code == 200


async def test_export_has_no_secrets(accounts: Accounts) -> None:
    client = await accounts.signed_in("ada@example.com")
    response = await client.get("/api/v1/account/export")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    bundle = response.json()
    assert bundle["format_version"] == 2
    assert bundle["features"] == {"cv_import": True, "data_export": True}
    assert bundle["profile"] == {"cv_documents": [], "facts": [], "versions": []}
    text = json.dumps(bundle)
    for secret in ("argon2", "token", "hash", client.cookies.get("cp_session") or "-"):
        assert secret not in text


async def test_export_needs_the_feature(
    accounts: Accounts, session_factory: SessionFactory
) -> None:
    client = await accounts.signed_in("ada@example.com")
    user_id = (await client.get("/api/v1/auth/me")).json()["id"]
    async with session_factory.begin() as db:
        await db.execute(
            insert(UserFeature).values(owner_id=user_id, feature_key="data_export", enabled=False)
        )
    response = await client.get("/api/v1/account/export")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "feature_not_available"


async def test_delete_account_needs_the_password(
    accounts: Accounts, session_factory: SessionFactory
) -> None:
    client = await accounts.signed_in("ada@example.com")
    wrong = await client.request("DELETE", "/api/v1/account", json={"password": "not my password"})
    assert wrong.status_code == 403
    assert (await client.get("/api/v1/auth/me")).status_code == 200

    response = await client.request("DELETE", "/api/v1/account", json={"password": PASSWORD})
    assert response.status_code == 204
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    async with session_factory() as db:
        for model in (User, UserSession, AuthToken):
            assert await db.scalar(select(func.count()).select_from(model)) == 0


async def test_admin_endpoints_need_the_admin_role(
    accounts: Accounts, session_factory: SessionFactory
) -> None:
    client = await accounts.signed_in("ada@example.com")
    forbidden = await client.get("/api/v1/admin/users")
    assert forbidden.status_code == 403

    async with session_factory.begin() as db:
        await db.execute(update(User).values(role="admin"))
    page = (await client.get("/api/v1/admin/users")).json()
    assert page["total"] == 1
    assert page["items"][0]["email"] == "ada@example.com"


async def test_endpoints_need_a_session(app: FastAPI) -> None:
    async with make_client(app) as client:
        for path in ("/api/v1/auth/me", "/api/v1/account/sessions", "/api/v1/account/export"):
            response = await client.get(path)
            assert response.status_code == 401
            assert response.json()["error"]["code"] == "not_authenticated"


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": TEST_DATABASE_URL}
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "app.cli", *args],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


async def test_make_admin_command(accounts: Accounts, session_factory: SessionFactory) -> None:
    await accounts.signed_in("ada@example.com")
    missing = _cli("make-admin", "--email", "nobody@example.com")
    assert missing.returncode == 1

    result = _cli("make-admin", "--email", "ADA@example.com")
    assert result.returncode == 0, result.stderr
    async with session_factory() as db:
        assert await db.scalar(select(User.role)) == "admin"


async def test_prune_auth_command(accounts: Accounts) -> None:
    await accounts.signed_in("ada@example.com")
    result = _cli("prune-auth")
    assert result.returncode == 0, result.stderr
    removed = json.loads(result.stdout)["removed"]
    assert removed["sessions"] == 0  # the live session stays
    assert removed["tokens"] == 1  # the used verification token goes
