"""The profile: uploaded CVs, facts, skill links and versions. Every query is scoped by owner.

Versioning rule: any change to the confirmed profile (confirming, editing or deleting a confirmed
fact, or changing a skill's links) writes a new `profile_versions` row in the same transaction,
through `_record_version`. Unreviewed (`extracted`) facts never create versions.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, case, delete, func, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.owned import get_owned, select_owned
from app.profile import files
from app.profile.models import (
    CvDocument,
    ExtractionRun,
    ExtractionStatus,
    ProfileFact,
    ProfileFactLink,
    ProfileVersion,
)
from app.profile.schemas import (
    FactSource,
    FactStatus,
    Section,
    ValidationError,
    validate_section_data,
)
from app.queue import service as queue
from app.queue.models import BackgroundJob, JobStatus
from app.storage import get_storage, new_key

CV_EXTRACT_JOB_TYPE = "cv.extract"
# A local model on a CPU needs about 15 minutes for a long CV.
CV_EXTRACT_TIMEOUT_SECONDS = 3600
SUPPORTING_SECTIONS = {
    Section.EXPERIENCE.value,
    Section.PROJECT.value,
    Section.EDUCATION.value,
    Section.CERTIFICATION.value,
}
SECTION_ORDER = [s.value for s in Section]


def _now() -> datetime:
    return datetime.now(UTC)


def _not_found(what: str) -> AppError:
    return AppError(404, "not_found", f"{what} not found.")


# --- CV documents and extraction runs ----------------------------------------------------------


@dataclass(frozen=True)
class DocumentView:
    document: CvDocument
    latest_run: ExtractionRun | None


async def upload_cv(
    db: AsyncSession, owner_id: uuid.UUID, filename: str | None, data: bytes
) -> tuple[DocumentView, bool]:
    """Stores the original and queues extraction. The same file twice returns the first upload."""
    file_type = files.detect_type(data)
    digest = hashlib.sha256(data).hexdigest()

    existing = await _document_by_hash(db, owner_id, digest)
    if existing is not None:
        return await _view(db, owner_id, existing), False

    storage = get_storage()
    key = new_key(owner_id, f".{file_type}")
    await storage.put(key, data)
    document = CvDocument(
        owner_id=owner_id,
        original_filename=files.clean_filename(filename),
        file_type=file_type,
        size_bytes=len(data),
        sha256=digest,
        storage_key=key,
    )
    db.add(document)
    try:
        await db.flush()
    except IntegrityError:
        # The same file uploaded twice at once: keep the first.
        await db.rollback()
        await storage.delete(key)
        existing = await _document_by_hash(db, owner_id, digest)
        if existing is None:
            raise
        return await _view(db, owner_id, existing), False

    run = await _queue_run(db, owner_id, document.id)
    await db.commit()
    return DocumentView(document, run), True


async def _document_by_hash(
    db: AsyncSession, owner_id: uuid.UUID, digest: str
) -> CvDocument | None:
    statement = select_owned(CvDocument, owner_id).where(CvDocument.sha256 == digest)
    return (await db.execute(statement)).scalar_one_or_none()


async def _queue_run(
    db: AsyncSession, owner_id: uuid.UUID, document_id: uuid.UUID
) -> ExtractionRun:
    run = ExtractionRun(owner_id=owner_id, cv_document_id=document_id)
    db.add(run)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise AppError(
            409, "extraction_in_progress", "This CV is already being processed."
        ) from exc
    job = await queue.enqueue(
        db,
        job_type=CV_EXTRACT_JOB_TYPE,
        payload={"run_id": str(run.id), "owner_id": str(owner_id)},
        idempotency_key=f"{CV_EXTRACT_JOB_TYPE}:{run.id}",
        max_attempts=3,
        timeout_seconds=CV_EXTRACT_TIMEOUT_SECONDS,
    )
    run.background_job_id = job.job_id
    return run


async def start_extraction(
    db: AsyncSession, owner_id: uuid.UUID, document_id: uuid.UUID
) -> DocumentView:
    document = await get_owned(db, CvDocument, owner_id, document_id)
    if document is None:
        raise _not_found("CV")
    await _reconcile_runs(db, owner_id)
    run = await _queue_run(db, owner_id, document.id)
    await db.commit()
    return DocumentView(document, run)


async def _reconcile_runs(db: AsyncSession, owner_id: uuid.UUID) -> None:
    """Marks runs failed whose job ended without finishing them (every attempt crashed or timed
    out), so the UI never waits forever."""
    stuck = (
        await db.execute(
            select(ExtractionRun)
            .join(BackgroundJob, BackgroundJob.id == ExtractionRun.background_job_id)
            .where(
                ExtractionRun.owner_id == owner_id,
                ExtractionRun.status.in_(ExtractionStatus.ACTIVE),
                BackgroundJob.status.in_([JobStatus.FAILED.value, JobStatus.DEAD.value]),
            )
        )
    ).scalars()
    changed = False
    for run in stuck:
        run.status = ExtractionStatus.FAILED
        run.error_code = "extraction_failed"
        run.error_message = "Processing failed repeatedly. Try again later."
        run.finished_at = _now()
        changed = True
    if changed:
        await db.commit()


async def _latest_runs(
    db: AsyncSession, owner_id: uuid.UUID, document_ids: list[uuid.UUID]
) -> dict[uuid.UUID, ExtractionRun]:
    if not document_ids:
        return {}
    statement = (
        select_owned(ExtractionRun, owner_id)
        .where(ExtractionRun.cv_document_id.in_(document_ids))
        .order_by(ExtractionRun.cv_document_id, ExtractionRun.created_at.desc())
        .ext(distinct_on(ExtractionRun.cv_document_id))
    )
    return {run.cv_document_id: run for run in (await db.execute(statement)).scalars()}


async def _view(db: AsyncSession, owner_id: uuid.UUID, document: CvDocument) -> DocumentView:
    runs = await _latest_runs(db, owner_id, [document.id])
    return DocumentView(document, runs.get(document.id))


async def list_documents(
    db: AsyncSession, owner_id: uuid.UUID, *, offset: int, limit: int
) -> tuple[list[DocumentView], int]:
    await _reconcile_runs(db, owner_id)
    base = select_owned(CvDocument, owner_id)
    total = await _count(db, base)
    documents = list(
        (
            await db.execute(
                base.order_by(CvDocument.created_at.desc(), CvDocument.id)
                .offset(offset)
                .limit(limit)
            )
        ).scalars()
    )
    runs = await _latest_runs(db, owner_id, [d.id for d in documents])
    return [DocumentView(d, runs.get(d.id)) for d in documents], total


async def get_document(
    db: AsyncSession, owner_id: uuid.UUID, document_id: uuid.UUID
) -> DocumentView:
    await _reconcile_runs(db, owner_id)
    document = await get_owned(db, CvDocument, owner_id, document_id)
    if document is None:
        raise _not_found("CV")
    return await _view(db, owner_id, document)


async def read_original(
    db: AsyncSession, owner_id: uuid.UUID, document_id: uuid.UUID
) -> tuple[CvDocument, bytes]:
    document = await get_owned(db, CvDocument, owner_id, document_id)
    if document is None:
        raise _not_found("CV")
    return document, await get_storage().get(document.storage_key)


async def delete_document(db: AsyncSession, owner_id: uuid.UUID, document_id: uuid.UUID) -> None:
    """Deletes the CV, its files and its unreviewed facts. Confirmed facts stay: they're the
    user's now."""
    document = await get_owned(db, CvDocument, owner_id, document_id)
    if document is None:
        raise _not_found("CV")
    keys = [document.storage_key, document.text_storage_key]
    await db.execute(
        delete(ProfileFact).where(
            ProfileFact.owner_id == owner_id,
            ProfileFact.cv_document_id == document.id,
            ProfileFact.status == FactStatus.EXTRACTED.value,
        )
    )
    await db.delete(document)
    await db.commit()
    storage = get_storage()
    for key in keys:
        if key:
            await storage.delete(key)


# --- Facts -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FactView:
    fact: ProfileFact
    linked_fact_ids: list[uuid.UUID]


def _validated(section: Section, data: dict[str, Any]) -> dict[str, Any]:
    try:
        return validate_section_data(section, data)
    except ValidationError as exc:
        details = [
            {
                "field": ".".join(["data", *(str(p) for p in e["loc"])]),
                "message": e["msg"],
                "type": e["type"],
            }
            for e in exc.errors(include_input=False, include_url=False)
        ]
        raise AppError(422, "validation_error", "Invalid request.", details) from exc


async def _links_for(
    db: AsyncSession, owner_id: uuid.UUID, skill_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    if not skill_ids:
        return {}
    rows = await db.execute(
        select(ProfileFactLink.skill_fact_id, ProfileFactLink.supporting_fact_id)
        .where(ProfileFactLink.owner_id == owner_id, ProfileFactLink.skill_fact_id.in_(skill_ids))
        .order_by(ProfileFactLink.created_at, ProfileFactLink.supporting_fact_id)
    )
    links: dict[uuid.UUID, list[uuid.UUID]] = {}
    for skill_id, supporting_id in rows:
        links.setdefault(skill_id, []).append(supporting_id)
    return links


async def _views(db: AsyncSession, owner_id: uuid.UUID, facts: list[ProfileFact]) -> list[FactView]:
    links = await _links_for(db, owner_id, [f.id for f in facts if f.section == Section.SKILL])
    return [FactView(f, links.get(f.id, [])) for f in facts]


_SECTION_POSITION = case(
    {name: index for index, name in enumerate(SECTION_ORDER)}, value=ProfileFact.section
)


def _fact_order[RowT: Any](statement: Select[RowT]) -> Select[RowT]:
    return statement.order_by(_SECTION_POSITION, ProfileFact.created_at, ProfileFact.id)


async def list_facts(
    db: AsyncSession,
    owner_id: uuid.UUID,
    *,
    status: FactStatus | None,
    section: Section | None,
    offset: int,
    limit: int,
) -> tuple[list[FactView], int]:
    statement = select_owned(ProfileFact, owner_id)
    if status is not None:
        statement = statement.where(ProfileFact.status == status.value)
    if section is not None:
        statement = statement.where(ProfileFact.section == section.value)
    total = await _count(db, statement)
    facts = list((await db.execute(_fact_order(statement).offset(offset).limit(limit))).scalars())
    return await _views(db, owner_id, facts), total


async def _owned_fact(db: AsyncSession, owner_id: uuid.UUID, fact_id: uuid.UUID) -> ProfileFact:
    fact = await get_owned(db, ProfileFact, owner_id, fact_id)
    if fact is None:
        raise _not_found("Fact")
    return fact


async def create_fact(
    db: AsyncSession, owner_id: uuid.UUID, section: Section, data: dict[str, Any]
) -> FactView:
    """A fact the user typed in is theirs already, so it's confirmed straight away."""
    fact = ProfileFact(
        owner_id=owner_id,
        section=section.value,
        data=_validated(section, data),
        source=FactSource.MANUAL.value,
        status=FactStatus.CONFIRMED.value,
        confirmed_at=_now(),
    )
    db.add(fact)
    await db.flush()
    await _record_version(db, owner_id, f"Added {_label(section)}")
    await db.commit()
    return FactView(fact, [])


async def update_fact(
    db: AsyncSession, owner_id: uuid.UUID, fact_id: uuid.UUID, data: dict[str, Any]
) -> FactView:
    fact = await _owned_fact(db, owner_id, fact_id)
    section = Section(fact.section)
    new_data = _validated(section, data)
    if new_data != fact.data:
        fact.data = new_data
        fact.updated_at = _now()
        if fact.status == FactStatus.CONFIRMED.value:
            await db.flush()
            await _record_version(db, owner_id, f"Edited {_label(section)}")
        await db.commit()
    return (await _views(db, owner_id, [fact]))[0]


async def confirm_facts(
    db: AsyncSession, owner_id: uuid.UUID, fact_ids: list[uuid.UUID]
) -> list[FactView]:
    """Confirms the given facts in one version. Facts already confirmed are left as they are."""
    unique_ids = list(dict.fromkeys(fact_ids))
    facts = list(
        (
            await db.execute(
                select_owned(ProfileFact, owner_id)
                .where(ProfileFact.id.in_(unique_ids))
                .with_for_update()
            )
        ).scalars()
    )
    if len(facts) != len(unique_ids):
        raise _not_found("Fact")
    pending = [f for f in facts if f.status == FactStatus.EXTRACTED.value]
    if pending:
        confirmed_at = _now()
        for fact in pending:
            fact.status = FactStatus.CONFIRMED.value
            fact.confirmed_at = confirmed_at
        await db.flush()
        noun = "fact" if len(pending) == 1 else "facts"
        await _record_version(db, owner_id, f"Confirmed {len(pending)} {noun} from a CV")
        await db.commit()
    by_id = {f.id: f for f in facts}
    return await _views(db, owner_id, [by_id[i] for i in unique_ids])


async def delete_fact(db: AsyncSession, owner_id: uuid.UUID, fact_id: uuid.UUID) -> None:
    fact = await _owned_fact(db, owner_id, fact_id)
    was_confirmed = fact.status == FactStatus.CONFIRMED.value
    section = Section(fact.section)
    await db.delete(fact)
    await db.flush()
    if was_confirmed:
        await _record_version(db, owner_id, f"Removed {_label(section)}")
    await db.commit()


async def set_links(
    db: AsyncSession, owner_id: uuid.UUID, skill_id: uuid.UUID, supporting_ids: list[uuid.UUID]
) -> FactView:
    """Replaces the facts that support a confirmed skill."""
    skill = await _owned_fact(db, owner_id, skill_id)
    if skill.section != Section.SKILL.value:
        raise AppError(422, "not_a_skill", "Only skills can be linked to supporting facts.")
    if skill.status != FactStatus.CONFIRMED.value:
        raise AppError(409, "fact_not_confirmed", "Confirm the skill before linking it.")

    wanted = list(dict.fromkeys(supporting_ids))
    supporting = list(
        (
            await db.execute(select_owned(ProfileFact, owner_id).where(ProfileFact.id.in_(wanted)))
        ).scalars()
    )
    if len(supporting) != len(wanted):
        raise _not_found("Fact")
    for fact in supporting:
        if fact.section not in SUPPORTING_SECTIONS:
            raise AppError(
                422,
                "invalid_link",
                "A skill can only be linked to experience, projects, education or certifications.",
            )
        if fact.status != FactStatus.CONFIRMED.value:
            raise AppError(
                409, "fact_not_confirmed", "Confirm a fact before linking a skill to it."
            )

    current = (await _links_for(db, owner_id, [skill.id])).get(skill.id, [])
    if set(current) != set(wanted):
        await db.execute(
            delete(ProfileFactLink).where(
                ProfileFactLink.owner_id == owner_id, ProfileFactLink.skill_fact_id == skill.id
            )
        )
        for supporting_id in wanted:
            db.add(
                ProfileFactLink(
                    owner_id=owner_id, skill_fact_id=skill.id, supporting_fact_id=supporting_id
                )
            )
        await db.flush()
        await _record_version(db, owner_id, f"Updated the evidence for {skill.data.get('name')}")
        await db.commit()
    return (await _views(db, owner_id, [skill]))[0]


# --- Versions ----------------------------------------------------------------------------------


def _label(section: Section) -> str:
    return {
        Section.SUMMARY: "the summary",
        Section.EXPERIENCE: "an experience entry",
        Section.SKILL: "a skill",
        Section.PROJECT: "a project",
        Section.EDUCATION: "an education entry",
        Section.CERTIFICATION: "a certification",
    }[section]


async def _record_version(db: AsyncSession, owner_id: uuid.UUID, summary: str) -> ProfileVersion:
    """Writes the next version, holding a per-owner lock so two changes can't take one number."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"profile_version:{owner_id}"},
    )
    current = await db.scalar(
        select(func.coalesce(func.max(ProfileVersion.version_number), 0)).where(
            ProfileVersion.owner_id == owner_id
        )
    )
    version = ProfileVersion(
        owner_id=owner_id,
        version_number=int(current or 0) + 1,
        change_summary=summary,
        snapshot=await _snapshot(db, owner_id),
    )
    db.add(version)
    await db.flush()
    return version


async def _snapshot(db: AsyncSession, owner_id: uuid.UUID) -> dict[str, Any]:
    statement = select_owned(ProfileFact, owner_id).where(
        ProfileFact.status == FactStatus.CONFIRMED.value
    )
    facts = list((await db.execute(_fact_order(statement))).scalars())
    links = await _links_for(db, owner_id, [f.id for f in facts if f.section == Section.SKILL])
    return {
        "facts": [
            {
                "id": str(f.id),
                "section": f.section,
                "source": f.source,
                "data": f.data,
                "confirmed_at": f.confirmed_at.isoformat() if f.confirmed_at else None,
            }
            for f in facts
        ],
        "links": [
            {"skill_fact_id": str(skill_id), "supporting_fact_id": str(supporting_id)}
            for skill_id, supporting in links.items()
            for supporting_id in supporting
        ],
    }


async def current_version(db: AsyncSession, owner_id: uuid.UUID) -> ProfileVersion | None:
    statement = (
        select_owned(ProfileVersion, owner_id)
        .order_by(ProfileVersion.version_number.desc())
        .limit(1)
    )
    return (await db.execute(statement)).scalar_one_or_none()


async def list_versions(
    db: AsyncSession, owner_id: uuid.UUID, *, offset: int, limit: int
) -> tuple[list[ProfileVersion], int]:
    base = select_owned(ProfileVersion, owner_id)
    total = await _count(db, base)
    versions = list(
        (
            await db.execute(
                base.order_by(ProfileVersion.version_number.desc()).offset(offset).limit(limit)
            )
        ).scalars()
    )
    return versions, total


async def get_version(db: AsyncSession, owner_id: uuid.UUID, number: int) -> ProfileVersion:
    statement = select_owned(ProfileVersion, owner_id).where(
        ProfileVersion.version_number == number
    )
    version = (await db.execute(statement)).scalar_one_or_none()
    if version is None:
        raise _not_found("Version")
    return version


async def _count(db: AsyncSession, statement: Select[Any]) -> int:
    return int(await db.scalar(select(func.count()).select_from(statement.subquery())) or 0)


# --- Account export and deletion ---------------------------------------------------------------


async def export_profile(db: AsyncSession, owner_id: uuid.UUID) -> dict[str, Any]:
    """The user's profile data for the account export. CV files themselves are downloadable
    separately; the bundle lists them."""
    documents = list(
        (
            await db.execute(select_owned(CvDocument, owner_id).order_by(CvDocument.created_at))
        ).scalars()
    )
    facts, _ = await list_facts(db, owner_id, status=None, section=None, offset=0, limit=1_000_000)
    versions = list(
        (
            await db.execute(
                select_owned(ProfileVersion, owner_id).order_by(ProfileVersion.version_number)
            )
        ).scalars()
    )
    return {
        "cv_documents": [
            {
                "id": str(d.id),
                "original_filename": d.original_filename,
                "file_type": d.file_type,
                "size_bytes": d.size_bytes,
                "sha256": d.sha256,
                "uploaded_at": d.created_at.isoformat(),
            }
            for d in documents
        ],
        "facts": [
            {
                "id": str(v.fact.id),
                "section": v.fact.section,
                "status": v.fact.status,
                "source": v.fact.source,
                "data": v.fact.data,
                "source_text": v.fact.source_text,
                "cv_document_id": str(v.fact.cv_document_id) if v.fact.cv_document_id else None,
                "linked_fact_ids": [str(i) for i in v.linked_fact_ids],
                "created_at": v.fact.created_at.isoformat(),
                "confirmed_at": v.fact.confirmed_at.isoformat() if v.fact.confirmed_at else None,
            }
            for v in facts
        ],
        "versions": [
            {
                "version_number": v.version_number,
                "change_summary": v.change_summary,
                "created_at": v.created_at.isoformat(),
                "snapshot": v.snapshot,
            }
            for v in versions
        ],
    }


async def delete_owner_files(owner_id: uuid.UUID) -> None:
    """Removes every stored file of a deleted account. Rows go with the account's cascade."""
    await get_storage().delete_owner(owner_id)
