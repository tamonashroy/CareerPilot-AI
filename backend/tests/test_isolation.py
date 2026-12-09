"""Cross-user isolation: user A can never read or change user B's data.

Every user-owned resource gets a test here. Someone else's row must look exactly like a missing one
(404), so its existence isn't revealed.
"""

import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.ai.mock_provider import MockProvider
from app.ai.models import AICall
from app.auth.models import User, UserSession
from app.core.config import get_settings
from app.db.session import SessionFactory
from app.profile.models import CvDocument, ExtractionRun, ProfileFact, ProfileVersion
from tests.cv_files import CV_TEXT, make_pdf
from tests.profile_support import extraction, facts, upload
from tests.support import PASSWORD, Accounts, drain_jobs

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


# --- Profile: CVs, facts, links and versions ---------------------------------------------------


async def _alice_with_profile(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> tuple[AsyncClient, AsyncClient, dict[str, Any]]:
    alice = await accounts.signed_in("alice@example.com")
    bob = await accounts.signed_in("bob@example.com")
    mock_ai.script(extraction())
    document = (await upload(alice)).json()
    await drain_jobs(session_factory)
    pending = await facts(alice, status="extracted")
    skill = (
        await alice.post("/api/v1/profile/facts", json={"section": "skill", "data": {"name": "Go"}})
    ).json()
    job = (
        await alice.post(
            "/api/v1/profile/facts",
            json={"section": "project", "data": {"name": "Engine"}},
        )
    ).json()
    ids = {
        "document": document["id"],
        "pending": pending[0]["id"],
        "skill": skill["id"],
        "project": job["id"],
    }
    return alice, bob, ids


async def _same_as_missing(client: AsyncClient, method: str, path: str, **kwargs: Any) -> None:
    """Someone else's resource must answer exactly like one that doesn't exist."""
    stolen = await client.request(method, path.format(**_STOLEN), **kwargs)
    missing = await client.request(method, path.format(**_MISSING), **kwargs)
    assert stolen.status_code == missing.status_code == 404, (path, stolen.text)
    assert stolen.json() == missing.json()


_STOLEN: dict[str, str] = {}
_MISSING: dict[str, str] = {}


async def test_profile_resources_are_isolated(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    alice, bob, ids = await _alice_with_profile(accounts, session_factory, mock_ai)
    _STOLEN.clear()
    _STOLEN.update({"doc": ids["document"], "fact": ids["pending"], "skill": ids["skill"]})
    _MISSING.clear()
    _MISSING.update({k: str(uuid.uuid4()) for k in _STOLEN})

    await _same_as_missing(bob, "GET", "/api/v1/profile/cv/{doc}")
    await _same_as_missing(bob, "GET", "/api/v1/profile/cv/{doc}/file")
    await _same_as_missing(bob, "POST", "/api/v1/profile/cv/{doc}/extract")
    await _same_as_missing(bob, "DELETE", "/api/v1/profile/cv/{doc}")
    await _same_as_missing(
        bob, "PATCH", "/api/v1/profile/facts/{fact}", json={"data": {"name": "Hacked"}}
    )
    await _same_as_missing(bob, "POST", "/api/v1/profile/facts/{fact}/confirm")
    await _same_as_missing(bob, "DELETE", "/api/v1/profile/facts/{fact}")
    await _same_as_missing(
        bob, "PUT", "/api/v1/profile/facts/{skill}/links", json={"supporting_fact_ids": []}
    )
    await _same_as_missing(bob, "GET", "/api/v1/profile/versions/1")

    # Bulk confirm can't include another user's fact.
    response = await bob.post("/api/v1/profile/facts/confirm", json={"ids": [ids["pending"]]})
    assert response.status_code == 404

    # Bob's own skill can't be linked to Alice's project.
    bob_skill = (
        await bob.post("/api/v1/profile/facts", json={"section": "skill", "data": {"name": "C"}})
    ).json()
    response = await bob.put(
        f"/api/v1/profile/facts/{bob_skill['id']}/links",
        json={"supporting_fact_ids": [ids["project"]]},
    )
    assert response.status_code == 404

    # Bob's lists show only Bob's data.
    assert (await bob.get("/api/v1/profile/cv")).json()["total"] == 0
    assert [f["id"] for f in await facts(bob)] == [bob_skill["id"]]
    assert (await bob.get("/api/v1/profile/versions")).json()["total"] == 1
    bob_profile = (await bob.get("/api/v1/profile")).json()
    assert bob_profile["pending_review"] == 0

    # And nothing of Alice's changed.
    assert len(await facts(alice, status="extracted")) == 4
    assert (await alice.get(f"/api/v1/profile/cv/{ids['document']}")).status_code == 200


async def test_deleting_an_account_removes_its_profile_and_files(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    alice, bob, _ = await _alice_with_profile(accounts, session_factory, mock_ai)
    mock_ai.script(extraction())
    await upload(bob, make_pdf(["Bob Builder", *CV_TEXT[1:]]))
    await drain_jobs(session_factory)
    alice_id = (await alice.get("/api/v1/auth/me")).json()["id"]
    bob_id = (await bob.get("/api/v1/auth/me")).json()["id"]
    storage = Path(get_settings().storage_dir)
    assert (storage / alice_id).exists() and (storage / bob_id).exists()

    response = await alice.request("DELETE", "/api/v1/account", json={"password": PASSWORD})
    assert response.status_code == 204

    assert not (storage / alice_id).exists()
    assert (storage / bob_id).exists()
    async with session_factory() as db:
        for model in (CvDocument, ProfileFact, ProfileVersion, ExtractionRun):
            owners = (await db.execute(select(model.owner_id).distinct())).scalars().all()
            assert alice_id not in {str(o) for o in owners}, model.__name__
        bob_documents = (await db.execute(select(CvDocument.owner_id))).scalars().all()
        assert [str(o) for o in bob_documents] == [bob_id]
        # AI call records stay for cost totals, but no longer point at the deleted user.
        call_owners = (await db.execute(select(AICall.owner_id).distinct())).scalars().all()
    assert alice_id not in {str(o) for o in call_owners}
