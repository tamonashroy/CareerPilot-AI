"""Cross-user isolation: user A can never read or change user B's data.

Every user-owned resource gets a test here. Someone else's row must look exactly like a missing one
(404), so its existence isn't revealed.
"""

import uuid

import pytest
from sqlalchemy import func, select

from app.auth.models import User, UserSession
from app.db.session import SessionFactory
from tests.support import PASSWORD, Accounts

pytestmark = pytest.mark.db


async def _session_ids(client: object) -> list[str]:
    response = await client.get("/api/v1/account/sessions")  # type: ignore[attr-defined]
    assert response.status_code == 200
    return [item["id"] for item in response.json()["items"]]


async def test_sessions_are_isolated(accounts: Accounts, session_factory: SessionFactory) -> None:
    alice = await accounts.signed_in("alice@example.com")
    bob = await accounts.signed_in("bob@example.com")
    alice_sessions = await _session_ids(alice)
    bob_sessions = await _session_ids(bob)
    assert len(alice_sessions) == len(bob_sessions) == 1
    assert set(alice_sessions).isdisjoint(bob_sessions)

    # Alice can't revoke Bob's session, and gets the same answer as for one that doesn't exist.
    stolen = await alice.delete(f"/api/v1/account/sessions/{bob_sessions[0]}")
    missing = await alice.delete(f"/api/v1/account/sessions/{uuid.uuid4()}")
    assert stolen.status_code == missing.status_code == 404
    assert stolen.json() == missing.json()
    assert (await bob.get("/api/v1/auth/me")).status_code == 200


async def test_export_contains_only_own_data(accounts: Accounts) -> None:
    alice = await accounts.signed_in("alice@example.com")
    await accounts.signed_in("bob@example.com")
    bundle = (await alice.get("/api/v1/account/export")).json()
    assert bundle["account"]["email"] == "alice@example.com"
    assert "bob@example.com" not in str(bundle)
    assert len(bundle["sessions"]) == 1


async def test_client_supplied_user_ids_are_ignored(
    accounts: Accounts, session_factory: SessionFactory
) -> None:
    alice = await accounts.signed_in("alice@example.com")
    bob = await accounts.signed_in("bob@example.com")
    bob_id = (await bob.get("/api/v1/auth/me")).json()["id"]

    # Extra fields naming another user are ignored: Alice's request only touches Alice.
    response = await alice.request(
        "DELETE",
        "/api/v1/account",
        json={"password": PASSWORD, "user_id": bob_id, "owner_id": bob_id},
    )
    assert response.status_code == 204
    async with session_factory() as db:
        emails = (await db.execute(select(User.email))).scalars().all()
    assert emails == ["bob@example.com"]
    assert (await bob.get("/api/v1/auth/me")).status_code == 200


async def test_deleting_an_account_removes_only_its_data(
    accounts: Accounts, session_factory: SessionFactory
) -> None:
    alice = await accounts.signed_in("alice@example.com")
    await accounts.signed_in("bob@example.com")
    response = await alice.request("DELETE", "/api/v1/account", json={"password": PASSWORD})
    assert response.status_code == 204
    async with session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(UserSession)) == 1
