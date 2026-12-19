"""Upload → worker → extracted facts, and the guarantees around failure."""

import json
from pathlib import Path

import pytest
from sqlalchemy import select, update

from app.ai.mock_provider import MockProvider
from app.ai.models import AICall
from app.ai.provider import LLMError
from app.ai.service import load_prompt
from app.core.config import get_settings
from app.db.session import SessionFactory
from app.profile.extraction import comparable, is_quoted, split_text
from app.profile.models import ExtractionRun
from app.queue.models import BackgroundJob, JobStatus
from tests.cv_files import CV_TEXT, make_docx, make_encrypted_pdf, make_pdf
from tests.profile_support import extraction, facts, upload
from tests.support import Accounts, drain_jobs

pytestmark = pytest.mark.db


async def test_upload_extracts_facts_for_review(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction())

    response = await upload(client)
    assert response.status_code == 202, response.text
    document = response.json()
    assert document["file_type"] == "pdf"
    assert document["latest_run"]["status"] == "queued"

    await drain_jobs(session_factory)

    document = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()
    run = document["latest_run"]
    assert run["status"] == "succeeded"
    assert (run["facts_created"], run["facts_dropped"]) == (4, 0)
    assert document["char_count"] > 0

    extracted = await facts(client, status="extracted")
    assert [f["section"] for f in extracted] == ["experience", "skill", "skill", "education"]
    assert all(f["source"] == "cv" and f["source_text"] for f in extracted)
    assert all(f["cv_document_id"] == document["id"] for f in extracted)
    # Nothing is confirmed, and no profile version exists, without the user's action.
    profile = (await client.get("/api/v1/profile")).json()
    assert profile["facts"] == [] and profile["version"] is None
    assert profile["pending_review"] == 4

    # The CV text went to the AI inside the data block, not in the instructions.
    request = mock_ai.requests[0]
    assert "Analytical Engines" not in request.system
    assert "<cv_document>" in request.messages[0].content
    assert "Analytical Engines" in request.messages[0].content


async def test_docx_upload_is_extracted(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction())
    response = await upload(client, make_docx(), "cv.docx")
    assert response.status_code == 202
    assert response.json()["file_type"] == "docx"
    await drain_jobs(session_factory)
    assert len(await facts(client, status="extracted")) == 4


async def test_facts_without_a_real_source_passage_are_dropped(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    invented = {
        "name": "Kubernetes",
        "proficiency": "expert",
        "last_used": None,
        "source_text": "Expert in Kubernetes",
    }
    mock_ai.script(extraction(skills=[invented, {"name": "Python", "source_text": "Python"}]))
    document = (await upload(client)).json()
    await drain_jobs(session_factory)

    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert run["facts_dropped"] == 1
    names = [f["data"].get("name") for f in await facts(client, section="skill")]
    assert names == ["Python"]


async def test_invalid_ai_output_twice_fails_cleanly_and_keeps_the_profile(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    # A confirmed profile exists already.
    created = await client.post(
        "/api/v1/profile/facts",
        json={"section": "skill", "data": {"name": "Rust", "proficiency": "advanced"}},
    )
    assert created.status_code == 201
    before = (await client.get("/api/v1/profile")).json()
    versions_before = (await client.get("/api/v1/profile/versions")).json()

    mock_ai.script("{broken", json.dumps({"experience": "not a list"}))
    document = (await upload(client)).json()
    await drain_jobs(session_factory)

    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert run["status"] == "failed"
    assert run["error_code"] == "ai_output_invalid"
    assert (await client.get("/api/v1/profile")).json() == before
    assert (await client.get("/api/v1/profile/versions")).json() == versions_before
    assert await facts(client, status="extracted") == []
    async with session_factory() as db:
        job = await db.scalar(select(BackgroundJob).where(BackgroundJob.type == "cv.extract"))
        statuses = (await db.execute(select(AICall.status))).scalars().all()
    assert job is not None and job.status == JobStatus.FAILED
    assert sorted(statuses) == ["invalid_output", "invalid_output"]


async def test_password_protected_pdf_fails_with_a_clear_message(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    document = (await upload(client, make_encrypted_pdf())).json()
    await drain_jobs(session_factory)
    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert run["status"] == "failed"
    assert run["error_code"] == "password_protected"
    assert "password" in run["error_message"]
    assert mock_ai.requests == []  # the AI was never called


async def test_rerun_replaces_only_unreviewed_facts_from_that_cv(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction())
    document = (await upload(client)).json()
    await drain_jobs(session_factory)

    first = await facts(client, status="extracted")
    experience = next(f for f in first if f["section"] == "experience")
    confirm = await client.post(f"/api/v1/profile/facts/{experience['id']}/confirm")
    assert confirm.status_code == 200

    mock_ai.script(extraction(skills=[], education=[]))
    response = await client.post(f"/api/v1/profile/cv/{document['id']}/extract")
    assert response.status_code == 202
    await drain_jobs(session_factory)

    # The confirmed fact is untouched; the old unreviewed ones were replaced by the new result.
    assert [f["id"] for f in await facts(client, status="confirmed")] == [experience["id"]]
    remaining = await facts(client, status="extracted")
    assert [f["section"] for f in remaining] == ["experience"]
    assert remaining[0]["id"] not in {f["id"] for f in first}


async def test_rerun_while_one_is_pending_is_refused(
    accounts: Accounts, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    document = (await upload(client)).json()
    response = await client.post(f"/api/v1/profile/cv/{document['id']}/extract")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "extraction_in_progress"


async def test_the_job_is_idempotent(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction())
    await upload(client)
    await drain_jobs(session_factory)
    count = len(await facts(client))

    # Run the same job again, as if the worker crashed after finishing.
    async with session_factory.begin() as db:
        await db.execute(
            update(BackgroundJob)
            .where(BackgroundJob.type == "cv.extract")
            .values(status=JobStatus.QUEUED.value, attempts=0)
        )
    assert await drain_jobs(session_factory) == 1
    assert len(await facts(client)) == count
    assert len(mock_ai.requests) == 1  # finished runs aren't sent to the AI again


async def test_transient_ai_errors_are_retried_by_the_queue(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(LLMError("ai_unreachable", "down", transient=True), extraction())
    document = (await upload(client)).json()
    await drain_jobs(session_factory)

    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert run["status"] == "running"  # waiting for the retry
    async with session_factory.begin() as db:
        await db.execute(update(BackgroundJob).values(run_at=BackgroundJob.created_at))
    await drain_jobs(session_factory)
    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert run["status"] == "succeeded"


async def test_a_run_whose_job_died_shows_as_failed(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    document = (await upload(client)).json()
    async with session_factory.begin() as db:
        await db.execute(update(BackgroundJob).values(status=JobStatus.DEAD.value))
    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert (run["status"], run["error_code"]) == ("failed", "extraction_failed")
    # A new run can start.
    assert (await client.post(f"/api/v1/profile/cv/{document['id']}/extract")).status_code == 202


async def test_missing_api_key_fails_with_a_clear_message(
    accounts: Accounts,
    session_factory: SessionFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ai import service as ai_service

    def not_configured() -> None:
        raise ai_service.AINotConfiguredError("no key")

    monkeypatch.setattr(ai_service, "get_provider", not_configured)
    client = await accounts.signed_in("ada@example.com")
    document = (await upload(client)).json()
    await drain_jobs(session_factory)
    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert (run["status"], run["error_code"]) == ("failed", "ai_not_configured")


async def test_uploading_the_same_file_twice_returns_the_first(
    accounts: Accounts, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    first = await upload(client)
    second = await upload(client, filename="renamed.pdf")
    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["id"] == second.json()["id"]
    assert (await client.get("/api/v1/profile/cv")).json()["total"] == 1


async def test_oversized_and_wrong_files_are_rejected(
    accounts: Accounts, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = await accounts.signed_in("ada@example.com")
    monkeypatch.setattr(get_settings(), "cv_max_bytes", 1000)
    response = await upload(client, make_pdf() + b"\n" + b"%" * 2000)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"

    response = await upload(client, b"plain text, not a CV file", "cv.pdf")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "file_type_unsupported"
    assert (await client.get("/api/v1/profile/cv")).json()["total"] == 0


async def test_original_is_kept_untouched_and_downloadable(
    accounts: Accounts, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    data = make_pdf()
    document = (await upload(client, data, "Ada CV.pdf")).json()
    response = await client.get(f"/api/v1/profile/cv/{document['id']}/file")
    assert response.status_code == 200
    assert response.content == data
    assert response.headers["content-type"] == "application/pdf"
    assert "Ada%20CV.pdf" in response.headers["content-disposition"]


async def test_deleting_a_cv_removes_files_and_unreviewed_facts_only(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction())
    document = (await upload(client)).json()
    await drain_jobs(session_factory)
    kept = (await facts(client, status="extracted"))[0]
    await client.post(f"/api/v1/profile/facts/{kept['id']}/confirm")

    async with session_factory() as db:
        run = await db.scalar(select(ExtractionRun))
    assert run is not None
    storage_root = Path(get_settings().storage_dir)
    owner_folder = storage_root / str(run.owner_id)
    assert len(list(owner_folder.iterdir())) == 2  # the original and its text

    assert (await client.delete(f"/api/v1/profile/cv/{document['id']}")).status_code == 204
    assert list(owner_folder.iterdir()) == []
    remaining = await facts(client)
    assert [f["id"] for f in remaining] == [kept["id"]]
    assert remaining[0]["cv_document_id"] is None


def test_source_passages_match_despite_pdf_formatting() -> None:
    en_dash, left, right, bullet = chr(0x2013), chr(0x201C), chr(0x201D), chr(0x2022)
    cv = f"Built  batch\npipelines {en_dash} in {left}Python{right} {bullet} fast"
    assert comparable('built batch pipelines - in "Python" fast') in comparable(cv)


def test_split_text_keeps_every_word_and_prefers_blank_lines() -> None:
    text = "\n\n".join(f"Role {n}\n" + "did things " * 20 for n in range(12))
    parts = split_text(text, 600)
    assert len(parts) > 1 and all(len(part) <= 600 for part in parts)
    assert " ".join(parts).split() == text.split()
    assert all(part.startswith("Role") for part in parts)
    assert split_text("short", 600) == ["short"]
    assert split_text("x" * 1300, 600) == ["x" * 600, "x" * 600, "x" * 100]


async def test_a_long_cv_is_read_in_parts_and_a_split_role_is_rejoined(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    first = json.loads(extraction())
    role = first["experience"][0]
    second = {**role, "highlights": ["Skills: Python, PostgreSQL, Apache Airflow"]}
    mock_ai.script(
        extraction(education=[]),
        # The skills repeat, as they would if both parts mention them.
        extraction(experience=[second]),
    )
    mock_ai.max_part_chars = 170
    await upload(client)
    await drain_jobs(session_factory)

    extracted = await facts(client, status="extracted")
    assert [f["section"] for f in extracted] == ["experience", "skill", "skill", "education"]
    assert extracted[0]["data"]["highlights"] == role["highlights"] + second["highlights"]

    one, two = (request.messages[0].content for request in mock_ai.requests)
    assert CV_TEXT[0] in one and CV_TEXT[-1] not in one and "<previous_role>" not in one
    assert CV_TEXT[-1] in two and CV_TEXT[0] not in two
    assert "<previous_role>" in two and role["employer"] in two


async def test_roles_with_different_dates_are_not_joined(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    role = json.loads(extraction())["experience"][0]
    mock_ai.script(
        extraction(),
        extraction(
            experience=[{**role, "start_date": "2012", "end_date": "2014", "is_current": False}]
        ),
    )
    mock_ai.max_part_chars = 170
    await upload(client)
    await drain_jobs(session_factory)
    assert len(await facts(client, status="extracted", section="experience")) == 2


async def test_a_part_whose_reply_is_cut_off_is_split_again(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(
        LLMError("ai_output_truncated", "cut off", transient=False), extraction(), extraction()
    )
    await upload(client, make_pdf(CV_TEXT + [f"Line {n} of more detail" for n in range(100)]))
    await drain_jobs(session_factory)
    assert len(mock_ai.requests) == 3
    assert len(await facts(client, status="extracted")) == 4


async def test_a_cv_needing_too_many_parts_fails_clearly(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction())
    mock_ai.max_part_chars = 10
    document = (await upload(client)).json()
    await drain_jobs(session_factory)
    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert (run["status"], run["error_code"]) == ("failed", "ai_request_too_large")
    assert mock_ai.requests == []


def test_quotes_match_across_pdf_line_breaks_but_not_when_words_change() -> None:
    cv = "Built a system for real-\ntime risk assessment in fixed-income assets and more."
    assert is_quoted("Built a system for real-time risk assessment", cv)
    assert is_quoted("risk assessment in fixed-income assets.", cv)
    assert not is_quoted("Led a system for real-time risk assessment", cv)
    assert not is_quoted("Built a system for risk assessment", cv)
    assert not is_quoted(".", cv)


@pytest.mark.parametrize(
    "dates", ["(Sep 2018 - Dec 2023)", "03/2019 \u2013 Present", "2018 to 2020"]
)
def test_a_role_heading_is_never_parted_from_its_bullets(dates: str) -> None:
    bullets = "\n".join(f"Did thing number {n} for the team." for n in range(8))
    # The blank line after the heading is a tempting but wrong place to cut.
    role = f"Engineer\nAcme Ltd {dates}\n\n{bullets}\n"
    for limit in range(420, 900, 7):
        for part in split_text(role * 6, limit)[:-1]:
            last_lines = [line for line in part.split("\n") if line.strip()][-2:]
            assert all(line.startswith("Did thing") for line in last_lines), (limit, last_lines)


async def test_invented_values_beside_a_real_quote_are_removed(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    role = json.loads(extraction())["experience"][0]
    skill = {"name": "Python", "proficiency": "expert", "last_used": "2019"}
    mock_ai.script(
        extraction(
            experience=[
                {
                    **role,
                    "location": "Paris",
                    "start_date": "1999-01",
                    "description": "Built batch pipelines in Python and SQL for 40 analysts. "
                    "Led the whole company.",
                    "highlights": [*role["highlights"], "Won an award."],
                },
                {**role, "employer": "Invented Corp"},
            ],
            skills=[
                {**skill, "source_text": "Skills: Python, PostgreSQL"},
                {"name": "Skills", "source_text": "Skills: Python, PostgreSQL"},
            ],
        )
    )
    document = (await upload(client)).json()
    await drain_jobs(session_factory)

    extracted = await facts(client, status="extracted")
    assert [f["section"] for f in extracted] == ["experience", "skill", "education"]
    data = extracted[0]["data"]
    assert (data["location"], data["start_date"]) == (None, None)
    assert data["description"] == role["highlights"][0]
    assert data["highlights"] == role["highlights"]
    assert extracted[1]["data"] == {"name": "Python", "proficiency": None, "last_used": None}
    run = (await client.get(f"/api/v1/profile/cv/{document['id']}")).json()["latest_run"]
    assert run["facts_dropped"] == 2  # the invented employer, and a heading posing as a skill


async def test_a_real_role_with_a_bad_quote_gets_its_line_from_the_cv(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    role = json.loads(extraction())["experience"][0]
    mock_ai.script(extraction(experience=[{**role, "source_text": "<cv_document>"}]))
    await upload(client)
    await drain_jobs(session_factory)
    [fact] = await facts(client, status="extracted", section="experience")
    assert fact["source_text"] == CV_TEXT[1]


async def test_small_models_get_a_short_prompt_and_limits(
    accounts: Accounts, session_factory: SessionFactory, mock_ai: MockProvider
) -> None:
    client = await accounts.signed_in("ada@example.com")
    mock_ai.script(extraction(skills=[], education=[]), extraction(experience=[]))
    mock_ai.compact_prompts = True
    mock_ai.max_part_chars = 170
    await upload(client)
    await drain_jobs(session_factory)

    extracted = await facts(client, status="extracted")
    assert [f["section"] for f in extracted] == ["experience", "skill", "skill", "education"]
    assert all(
        request.system == load_prompt("cv_extract_compact", "v1").system
        and "<previous_role>" not in request.messages[0].content
        for request in mock_ai.requests
    )
    asked = [request.json_schema["properties"] for request in mock_ai.requests]
    assert [a["skills"].get("maxItems") for a in asked] == [40, 40]
    # The first part has "March 2019 - Present". The second has no date range, so no roles.
    assert [a["experience"].get("maxItems") for a in asked] == [6, None]
    async with session_factory() as db:
        run = (await db.execute(select(ExtractionRun))).scalar_one()
    assert (run.status, run.prompt_version) == ("succeeded", "cv_extract_compact_v1")
