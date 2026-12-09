"""Manual entry, review actions, skill links and profile versions."""

from typing import Any

import pytest
from httpx import AsyncClient

from app.ai.mock_provider import MockProvider
from app.db.session import SessionFactory
from tests.profile_support import extraction, facts, upload
from tests.support import Accounts, drain_jobs

pytestmark = pytest.mark.db

EXPERIENCE = {
    "title": "Data Engineer",
    "employer": "Analytical Engines Ltd",
    "start_date": "2019-03",
    "is_current": True,
    "highlights": ["Built pipelines"],
}


async def _add(client: AsyncClient, section: str, data: dict[str, Any]) -> dict[str, Any]:
    response = await client.post("/api/v1/profile/facts", json={"section": section, "data": data})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _versions(client: AsyncClient) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = (await client.get("/api/v1/profile/versions")).json()["items"]
    return items


async def test_manual_facts_are_confirmed_and_versioned(accounts: Accounts) -> None:
    client = await accounts.signed_in("ada@example.com")
    fact = await _add(client, "experience", EXPERIENCE)
    assert (fact["source"], fact["status"]) == ("manual", "confirmed")
    assert fact["data"]["location"] is None  # optional fields are filled in

    profile = (await client.get("/api/v1/profile")).json()
    assert profile["version"]["version_number"] == 1
    assert profile["version"]["change_summary"] == "Added an experience entry"
    assert [f["id"] for f in profile["facts"]] == [fact["id"]]


@pytest.mark.parametrize(
    ("section", "data", "field"),
    [
        ("experience", {**EXPERIENCE, "start_date": "March 2019"}, "data.start_date"),
        ("experience", {**EXPERIENCE, "end_date": "2020"}, "data"),  # current role with an end
        ("experience", {"title": "No employer"}, "data.employer"),
        ("skill", {"name": "Go", "proficiency": "guru"}, "data.proficiency"),
        ("skill", {"name": "Go", "years": 5}, "data.years"),  # unknown fields are refused
        ("education", {"institution": "X", "start_date": "2020", "end_date": "2019"}, "data"),
    ],
)
async def test_invalid_fact_data_is_rejected(
    accounts: Accounts, section: str, data: dict[str, Any], field: str
) -> None:
    client = await accounts.signed_in("ada@example.com")
    response = await client.post("/api/v1/profile/facts", json={"section": section, "data": data})
    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "validation_error"
    assert field in [d["field"] for d in body["details"]]
    assert await _versions(client) == []


async def test_versions_follow_confirmed_changes_only(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction())
    await upload(client)
    await drain_jobs(session_factory)
    extracted = await facts(client, status="extracted")

    # Editing an unreviewed fact creates no version.
    skill = next(f for f in extracted if f["section"] == "skill")
    edited = await client.patch(
        f"/api/v1/profile/facts/{skill['id']}",
        json={"data": {"name": "Python 3", "proficiency": "advanced"}},
    )
    assert edited.status_code == 200
    assert edited.json()["status"] == "extracted"
    assert await _versions(client) == []

    # Confirming several facts at once is one version.
    ids = [f["id"] for f in extracted[:3]]
    confirmed = await client.post("/api/v1/profile/facts/confirm", json={"ids": ids})
    assert confirmed.status_code == 200
    assert all(f["status"] == "confirmed" for f in confirmed.json()["items"])
    assert [v["change_summary"] for v in await _versions(client)] == ["Confirmed 3 facts from a CV"]

    # Confirming again changes nothing.
    await client.post("/api/v1/profile/facts/confirm", json={"ids": ids})
    assert len(await _versions(client)) == 1

    # Editing a confirmed fact, then deleting one, each add a version.
    await client.patch(f"/api/v1/profile/facts/{skill['id']}", json={"data": {"name": "Python"}})
    await client.delete(f"/api/v1/profile/facts/{ids[0]}")
    # Discarding an unreviewed fact doesn't.
    await client.delete(f"/api/v1/profile/facts/{extracted[3]['id']}")
    versions = await _versions(client)
    assert [v["version_number"] for v in versions] == [3, 2, 1]
    assert versions[0]["change_summary"] == "Removed an experience entry"

    # Each snapshot holds exactly the confirmed facts at that time.
    snapshot = (await client.get("/api/v1/profile/versions/3")).json()["snapshot"]
    assert sorted(f["id"] for f in snapshot["facts"]) == sorted(ids[1:])
    first = (await client.get("/api/v1/profile/versions/1")).json()["snapshot"]
    assert {f["id"] for f in first["facts"]} == set(ids)
    python_then = next(f for f in first["facts"] if f["id"] == skill["id"])
    assert python_then["data"]["name"] == "Python 3"


async def test_saving_unchanged_data_creates_no_version(accounts: Accounts) -> None:
    client = await accounts.signed_in("ada@example.com")
    fact = await _add(client, "skill", {"name": "Go"})
    response = await client.patch(
        f"/api/v1/profile/facts/{fact['id']}", json={"data": {"name": " Go "}}
    )
    assert response.status_code == 200
    assert len(await _versions(client)) == 1


async def test_skills_link_to_supporting_facts(accounts: Accounts) -> None:
    client = await accounts.signed_in("ada@example.com")
    job = await _add(client, "experience", EXPERIENCE)
    project = await _add(client, "project", {"name": "Engine", "technologies": ["Go"]})
    skill = await _add(client, "skill", {"name": "Go", "last_used": "2024-06"})

    response = await client.put(
        f"/api/v1/profile/facts/{skill['id']}/links",
        json={"supporting_fact_ids": [job["id"], project["id"]]},
    )
    assert response.status_code == 200
    assert set(response.json()["linked_fact_ids"]) == {job["id"], project["id"]}
    versions = await _versions(client)
    assert versions[0]["change_summary"] == "Updated the evidence for Go"
    snapshot = (await client.get("/api/v1/profile/versions/4")).json()["snapshot"]
    assert len(snapshot["links"]) == 2

    # The same links again: no new version.
    await client.put(
        f"/api/v1/profile/facts/{skill['id']}/links",
        json={"supporting_fact_ids": [project["id"], job["id"]]},
    )
    assert len(await _versions(client)) == 4

    # Deleting a supporting fact removes its link too.
    await client.delete(f"/api/v1/profile/facts/{job['id']}")
    skills = await facts(client, section="skill")
    assert skills[0]["linked_fact_ids"] == [project["id"]]


async def test_invalid_links_are_refused(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    skill = await _add(client, "skill", {"name": "Go"})
    other_skill = await _add(client, "skill", {"name": "Rust"})
    job = await _add(client, "experience", EXPERIENCE)

    links = f"/api/v1/profile/facts/{skill['id']}/links"
    response = await client.put(links, json={"supporting_fact_ids": [other_skill["id"]]})
    assert response.json()["error"]["code"] == "invalid_link"
    response = await client.put(
        f"/api/v1/profile/facts/{job['id']}/links", json={"supporting_fact_ids": []}
    )
    assert response.json()["error"]["code"] == "not_a_skill"

    # An unreviewed fact can't be evidence yet.
    mock_ai.script(extraction(skills=[], education=[]))
    await upload(client)
    await drain_jobs(session_factory)
    [pending] = await facts(client, status="extracted")
    response = await client.put(links, json={"supporting_fact_ids": [pending["id"]]})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "fact_not_confirmed"


async def test_lists_are_paginated(accounts: Accounts) -> None:
    client = await accounts.signed_in("ada@example.com")
    for name in ("A", "B", "C"):
        await _add(client, "skill", {"name": name})
    page = (await client.get("/api/v1/profile/facts", params={"limit": 2, "offset": 1})).json()
    assert (page["total"], page["offset"], page["limit"]) == (3, 1, 2)
    assert [f["data"]["name"] for f in page["items"]] == ["B", "C"]
    response = await client.get("/api/v1/profile/facts", params={"limit": 1000})
    assert response.status_code == 422


async def test_profile_needs_sign_in(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/profile")).status_code == 401
    assert (await client.get("/api/v1/profile/facts")).status_code == 401


async def test_export_includes_the_profile(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction())
    await upload(client)
    await drain_jobs(session_factory)
    await _add(client, "skill", {"name": "Go"})

    profile = (await client.get("/api/v1/account/export")).json()["profile"]
    assert len(profile["cv_documents"]) == 1
    assert len(profile["facts"]) == 5
    assert len(profile["versions"]) == 1
