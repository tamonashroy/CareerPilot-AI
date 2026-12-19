"""The `cv.extract` job: CV file → text (in a child process) → AI draft → `extracted` facts.

Safety rules:
- Only this document's unreviewed (`extracted`) facts are replaced, in one transaction, at the
  very end. Confirmed facts, links and versions are never touched, so a failure anywhere leaves
  the profile as it was.
- A fact is kept only if its `source_text` really appears in the CV text. That drops anything the
  AI made up instead of copying.
- A CV too long for one AI call is read in parts, and a role split between two parts is rejoined.
- The handler is idempotent: a run that already finished is skipped.
"""

import logging
import re
import unicodedata
import uuid
from datetime import UTC, datetime
from typing import Any, NoReturn

from pydantic import ValidationError
from sqlalchemy import delete, select

from app.ai import service as ai
from app.ai.provider import LLMError
from app.core.config import get_settings
from app.db.owned import get_owned
from app.db.session import SessionFactory, get_session_factory
from app.profile.models import CvDocument, ExtractionRun, ExtractionStatus, ProfileFact
from app.profile.parse import ParseError, extract_text
from app.profile.schemas import CvExtraction, ExtractedExperience, FactSource, FactStatus, Section
from app.queue.errors import PermanentJobError
from app.storage import get_storage, new_key

logger = logging.getLogger(__name__)

PROMPT_NAME = "cv_extract"
PROMPT_VERSION = "v2"
# Each part can mean a minute's wait on a rate-limited plan, and the job must end in time.
MAX_PARTS = 8
# A part this short isn't split again when the AI's reply is cut off.
MIN_SPLIT_CHARS = 1500

_DASHES = dict.fromkeys([0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212], "-")
_QUOTES = {0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'}
_BULLETS = re.compile("[\u2022\u25aa\u25cf\u25e6\u2023\u2043\u00b7]")


def comparable(value: str) -> str:
    """Normalises text so a faithful copy matches despite PDF spacing, quote and dash styles."""
    value = unicodedata.normalize("NFKC", value).translate(_DASHES).translate(_QUOTES)
    value = _BULLETS.sub(" ", value)
    return " ".join(value.casefold().split())


def supported_facts(
    extraction: CvExtraction, cv_text: str
) -> tuple[list[tuple[Section, dict[str, Any], str]], int]:
    """Keeps facts whose source passage appears in the CV, without duplicates. Returns the kept
    facts and how many were dropped."""
    haystack = comparable(cv_text)
    kept: list[tuple[Section, dict[str, Any], str]] = []
    seen: set[tuple[Section, str]] = set()
    dropped = 0
    for section, data, source_text in extraction.facts():
        if comparable(source_text) not in haystack:
            dropped += 1
            continue
        key = (section, comparable(repr(sorted(data.items()))))
        if key in seen:
            continue
        seen.add(key)
        kept.append((section, data, source_text))
    return kept, dropped


def split_text(text: str, limit: int) -> list[str]:
    """Cuts text into parts of at most `limit` characters, at a blank line if one is near the end
    of the part, or else at a line break or space."""
    parts: list[str] = []
    while len(text) > limit:
        cut = limit
        for separator in ("\n\n", "\n", " "):
            found = text.rfind(separator, limit // 2, limit)
            if found > 0:
                cut = found
                break
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return [part for part in [*parts, text] if part]


def _continued(first: ExtractedExperience, more: ExtractedExperience) -> ExtractedExperience | None:
    """The two halves of a role that was split between parts, or None if they're separate roles."""
    same_job = comparable(first.title) == comparable(more.title) and comparable(
        first.employer
    ) == comparable(more.employer)
    starts = {first.start_date, more.start_date} - {None}
    if not same_job or len(starts) > 1:
        return None
    merged = {
        key: value if value is not None else getattr(more, key)
        for key, value in first.model_dump().items()
    }
    merged["is_current"] = first.is_current or (more.is_current and not first.end_date)
    if merged["is_current"]:
        merged["end_date"] = None
    merged["highlights"] = list(dict.fromkeys([*first.highlights, *more.highlights]))
    try:
        return ExtractedExperience.model_validate(merged)
    except ValidationError:
        return None  # for example too many highlights: keep both rather than lose any


def merge_parts(parts: list[CvExtraction]) -> CvExtraction:
    """Joins the results from each part. Repeated facts are removed later, by supported_facts."""
    experience: list[ExtractedExperience] = []
    for part in parts:
        for role in part.experience:
            for index, earlier in enumerate(experience):
                if merged := _continued(earlier, role):
                    experience[index] = merged
                    break
            else:
                experience.append(role)
    return CvExtraction(
        summary=next((part.summary for part in parts if part.summary), None),
        experience=experience,
        skills=[item for part in parts for item in part.skills],
        projects=[item for part in parts for item in part.projects],
        education=[item for part in parts for item in part.education],
        certifications=[item for part in parts for item in part.certifications],
    )


async def _extract(
    session_factory: SessionFactory, owner_id: uuid.UUID, cv_text: str
) -> CvExtraction:
    pending = split_text(cv_text, ai.get_provider().max_part_chars)
    if len(pending) > MAX_PARTS:
        raise LLMError(
            "ai_request_too_large",
            "This CV is too long for the AI provider's current plan.",
            transient=False,
        )
    done: list[CvExtraction] = []
    previous_role: ExtractedExperience | None = None
    while pending:
        part = pending.pop(0)
        message = "Extract the profile from this CV.\n\n" + ai.data_block("cv_document", part)
        if previous_role:
            context = previous_role.model_dump_json(exclude={"highlights", "description"})
            message += "\n\n" + ai.data_block("previous_role", context)
        try:
            result = await ai.run_structured(
                session_factory,
                owner_id=owner_id,
                purpose="cv_extract",
                prompt=ai.load_prompt(PROMPT_NAME, PROMPT_VERSION),
                user_message=message,
                output_model=CvExtraction,
            )
        except LLMError as exc:
            # A dense part can need a longer reply than fits, so try it in halves.
            halves = split_text(part, len(part) * 6 // 10)
            too_many = len(done) + len(halves) + len(pending) > MAX_PARTS
            if exc.code != "ai_output_truncated" or len(part) < MIN_SPLIT_CHARS or too_many:
                raise
            pending = [*halves, *pending]
            continue
        done.append(result)
        if result.experience:
            previous_role = result.experience[-1]
    return merge_parts(done)


async def run_cv_extraction(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        run_id = uuid.UUID(payload["run_id"])
        owner_id = uuid.UUID(payload["owner_id"])
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("invalid cv.extract payload") from exc

    session_factory = get_session_factory()
    async with session_factory.begin() as db:
        run = await get_owned(db, ExtractionRun, owner_id, run_id)
        if run is None:
            return {"skipped": "run_deleted"}
        if run.status not in ExtractionStatus.ACTIVE:
            return {"skipped": f"run_{run.status}"}
        document = await get_owned(db, CvDocument, owner_id, run.cv_document_id)
        if document is None:
            return {"skipped": "document_deleted"}
        run.status = ExtractionStatus.RUNNING
        run.prompt_version = f"{PROMPT_NAME}_{PROMPT_VERSION}"

    try:
        cv_text = await _document_text(session_factory, owner_id, document.id)
        extraction = await _extract(session_factory, owner_id, cv_text)
    except ParseError as exc:
        await _fail(session_factory, owner_id, run_id, exc.code, exc.message)
    except ai.AINotConfiguredError:
        await _fail(
            session_factory,
            owner_id,
            run_id,
            "ai_not_configured",
            "AI extraction isn't set up yet (no API key). You can add your profile by hand.",
        )
    except ai.AIOutputInvalidError:
        await _fail(
            session_factory,
            owner_id,
            run_id,
            "ai_output_invalid",
            "The AI's answer didn't pass our checks twice. Try again, or add facts by hand.",
        )
    except LLMError as exc:
        if exc.transient:
            raise  # the queue retries with backoff
        await _fail(session_factory, owner_id, run_id, exc.code, str(exc))

    facts, dropped = supported_facts(extraction, cv_text)
    async with session_factory.begin() as db:
        # Lock the run so a duplicate job can't apply the same result twice.
        run = (
            await db.execute(
                select(ExtractionRun)
                .where(ExtractionRun.id == run_id, ExtractionRun.owner_id == owner_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if run is None or run.status not in ExtractionStatus.ACTIVE:
            return {"skipped": "run_finished_elsewhere"}
        await db.execute(
            delete(ProfileFact).where(
                ProfileFact.owner_id == owner_id,
                ProfileFact.cv_document_id == run.cv_document_id,
                ProfileFact.status == FactStatus.EXTRACTED.value,
            )
        )
        for section, data, source_text in facts:
            db.add(
                ProfileFact(
                    owner_id=owner_id,
                    section=section.value,
                    data=data,
                    source=FactSource.CV.value,
                    status=FactStatus.EXTRACTED.value,
                    source_text=source_text,
                    cv_document_id=run.cv_document_id,
                    extraction_run_id=run.id,
                )
            )
        run.status = ExtractionStatus.SUCCEEDED
        run.facts_created = len(facts)
        run.facts_dropped = dropped
        run.finished_at = datetime.now(UTC)

    logger.info(
        "cv_extracted",
        extra={"run_id": str(run_id), "facts_created": len(facts), "facts_dropped": dropped},
    )
    return {"facts_created": len(facts), "facts_dropped": dropped}


async def _document_text(
    session_factory: SessionFactory, owner_id: uuid.UUID, document_id: uuid.UUID
) -> str:
    """The CV's text, parsed once and kept in storage for retries and re-runs."""
    storage = get_storage()
    async with session_factory() as db:
        document = await get_owned(db, CvDocument, owner_id, document_id)
        if document is None:
            raise ParseError("document_deleted", "The CV was deleted.")
        if document.text_storage_key:
            return (await storage.get(document.text_storage_key)).decode("utf-8")
        storage_key, file_type = document.storage_key, document.file_type

    result = await extract_text(
        file_type, storage.local_path(storage_key), get_settings().cv_parse_timeout_seconds
    )
    text_key = new_key(owner_id, ".txt")
    await storage.put(text_key, result.text.encode("utf-8"))
    async with session_factory.begin() as db:
        document = await get_owned(db, CvDocument, owner_id, document_id)
        if document is None:
            await storage.delete(text_key)
            raise ParseError("document_deleted", "The CV was deleted.")
        if document.text_storage_key:  # another attempt got there first
            await storage.delete(text_key)
            return (await storage.get(document.text_storage_key)).decode("utf-8")
        document.text_storage_key = text_key
        document.char_count = len(result.text)
    return result.text


async def _fail(
    session_factory: SessionFactory, owner_id: uuid.UUID, run_id: uuid.UUID, code: str, message: str
) -> NoReturn:
    """Records the failure on the run only, then ends the job as failed. Never returns."""
    async with session_factory.begin() as db:
        run = await get_owned(db, ExtractionRun, owner_id, run_id)
        if run is not None and run.status in ExtractionStatus.ACTIVE:
            run.status = ExtractionStatus.FAILED
            run.error_code = code
            run.error_message = message
            run.finished_at = datetime.now(UTC)
    logger.info("cv_extraction_failed", extra={"run_id": str(run_id), "error_code": code})
    raise PermanentJobError(f"cv extraction failed: {code}")
