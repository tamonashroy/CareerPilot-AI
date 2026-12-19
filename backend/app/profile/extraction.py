"""The `cv.extract` job: CV file → text (in a child process) → AI draft → `extracted` facts.

Safety rules:
- Only this document's unreviewed (`extracted`) facts are replaced, in one transaction, at the
  very end. Confirmed facts, links and versions are never touched, so a failure anywhere leaves
  the profile as it was.
- A fact is kept only if its `source_text` really appears in the CV text, and values beside it that
  aren't in the CV are cleared. That removes what the AI made up instead of copying.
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
from app.ai.provider import LLMError, LLMProvider
from app.core.config import get_settings
from app.db.owned import get_owned
from app.db.session import SessionFactory, get_session_factory
from app.profile.models import CvDocument, ExtractionRun, ExtractionStatus, ProfileFact
from app.profile.parse import ParseError, extract_text
from app.profile.schemas import (
    CompactCvExtraction,
    CompactCvExtractionWithoutRoles,
    CvExtraction,
    ExtractedExperience,
    FactSource,
    FactStatus,
    Section,
)
from app.queue.errors import PermanentJobError
from app.storage import get_storage, new_key

logger = logging.getLogger(__name__)

PROMPT_NAME = "cv_extract"
PROMPT_VERSION = "v3"
COMPACT_PROMPT_NAME = "cv_extract_compact"
COMPACT_PROMPT_VERSION = "v1"
# Each part can mean a minute's wait on a rate-limited plan, or three minutes on a local model,
# and the job must end in time.
MAX_PARTS = 16
# A part this short isn't split again when the AI's reply is cut off.
MIN_SPLIT_CHARS = 800

_DASHES = dict.fromkeys([0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212], "-")
_QUOTES = {0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'}
# "2018 - 2023", "Sep 2018 to Dec 2023", "03/2019 - Present"
_DATE_RANGE = re.compile(
    r"\b(?:19|20)\d{2}\b\s*(?:[-\u2010-\u2015]|to|until)\s*"
    r"(?:[a-z0-9./]{0,10}\s?(?:19|20)\d{2}\b|present|current|now|today|ongoing)",
    re.IGNORECASE,
)
_BULLETS = re.compile("[\u2022\u25aa\u25cf\u25e6\u2023\u2043\u00b7]")


def comparable(value: str) -> str:
    """Normalises text so a faithful copy matches despite PDF spacing, quote and dash styles."""
    value = unicodedata.normalize("NFKC", value).translate(_DASHES).translate(_QUOTES)
    value = _BULLETS.sub(" ", value)
    return " ".join(value.casefold().split())


def _quote_key(value: str) -> str:
    """For finding a quote in the CV: also ignores all spacing, because PDFs break lines inside
    hyphenated words ("real-" / "time"). The words and their order must still match exactly."""
    return comparable(value).replace(" ", "")


def is_quoted(quote: str, cv_text: str) -> bool:
    # The AI may end a partial sentence with its own full stop.
    key = _quote_key(quote).rstrip(".,;:")
    return bool(key) and key in _quote_key(cv_text)


def _role_line(role: dict[str, Any], cv_text: str) -> str | None:
    """The CV line that names a role's employer, if the job title is on it or next to it."""
    title, employer = _quote_key(role["title"]), _quote_key(role["employer"])
    lines = [line.strip() for line in cv_text.split("\n") if line.strip()]
    keys = [_quote_key(line) for line in lines]
    for index, key in enumerate(keys):
        if employer in key and any(title in near for near in keys[max(index - 1, 0) : index + 2]):
            return lines[index][:2000]
    return None


_LEVEL_WORDS = {
    "beginner": ("beginner", "basic", "novice", "elementary"),
    "intermediate": ("intermediate", "working knowledge", "proficient", "conversational"),
    "advanced": ("advanced", "fluent", "strong", "proficient"),
    "expert": ("expert", "native", "mother tongue"),
}
# Headings that small models return as if they were skills.
_SKILL_HEADINGS = {
    "skills", "technical skills", "soft skills", "key skills", "core skills", "core competencies",
    "competencies", "languages", "tools", "technologies",
}  # fmt: skip
_YEAR = re.compile(r"(?:19|20)\d{2}")
# Fields that must be in the CV for the fact to be kept at all, and optional ones to clear if not.
_REQUIRED_FIELDS = {
    Section.EXPERIENCE: ("title", "employer"),
    Section.EDUCATION: ("institution",),
}
_OPTIONAL_FIELDS = (
    "location", "role", "url", "qualification", "field_of_study", "grade", "issuer", "credential_id"
)  # fmt: skip
_DATE_FIELDS = ("start_date", "end_date", "issued_date", "expiry_date")


def _quoted_sentences(text: str, cv_text: str) -> str | None:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(s for s in sentences if is_quoted(s, cv_text)) or None


def _grounded(
    section: Section, data: dict[str, Any], quote: str, cv_text: str
) -> dict[str, Any] | None:
    """The fact with every value the CV doesn't contain removed, or None if what's left says
    nothing. A real quote doesn't prove the fields filled in beside it."""
    data = dict(data)
    if not all(is_quoted(data[name], cv_text) for name in _REQUIRED_FIELDS.get(section, ())):
        return None
    for name in _OPTIONAL_FIELDS:
        if data.get(name) and not is_quoted(data[name], cv_text):
            data[name] = None
    years = set(_YEAR.findall(cv_text))
    for name in _DATE_FIELDS:
        if data.get(name) and data[name][:4] not in years:
            data[name] = None
    if data.get("description"):
        data["description"] = _quoted_sentences(data["description"], cv_text)
    for name in ("highlights", "technologies"):
        if name in data:
            data[name] = [item for item in data[name] if is_quoted(item, cv_text)]
    if section is Section.SUMMARY:
        text = _quoted_sentences(data["text"], cv_text)
        return {"text": text} if text else None
    if section is Section.SKILL:
        if comparable(data["name"]).rstrip(" :") in _SKILL_HEADINGS:
            return None
        # A level or date has to be stated with the skill, not just somewhere in the CV.
        near = comparable(quote)
        if not any(word in near for word in _LEVEL_WORDS.get(data["proficiency"] or "", ())):
            data["proficiency"] = None
        if data["last_used"] and data["last_used"][:4] not in near:
            data["last_used"] = None
    return data


def supported_facts(
    extraction: CvExtraction, cv_text: str
) -> tuple[list[tuple[Section, dict[str, Any], str]], int]:
    """Keeps facts whose source passage appears in the CV, without duplicates. Returns the kept
    facts and how many were dropped."""
    kept: list[tuple[Section, dict[str, Any], str]] = []
    seen: set[tuple[Section, str]] = set()
    dropped = 0
    for section, data, source_text in extraction.facts():
        if not is_quoted(source_text, cv_text):
            # A real role with a badly copied quote is too much to lose, so look it up.
            found = _role_line(data, cv_text) if section is Section.EXPERIENCE else None
            if found is None:
                dropped += 1
                continue
            source_text = found
        grounded = _grounded(section, data, source_text, cv_text)
        if grounded is None:
            dropped += 1
            continue
        data = grounded
        key = (section, comparable(repr(sorted(data.items()))))
        if key in seen:
            continue
        seen.add(key)
        kept.append((section, data, source_text))
    return kept, dropped


def _best_cut(text: str, limit: int) -> int:
    """Where to end a part, in the second half of `limit`. The best place is just before a role
    starts. The worst is inside a role's heading, which would part it from its bullets."""
    lines = text.split("\n")
    before_role: int | None = None
    blank_line: int | None = None
    line_break: int | None = None
    position = 0
    for index, line in enumerate(lines[:-1]):
        position += len(line) + 1  # the start of the next line
        if position > limit:
            break
        if position <= limit // 2:
            continue
        # A heading is usually a title line and then a line with the dates. Blank lines between
        # them, which PDFs often have, don't count.
        before = next((x for x in reversed(lines[: index + 1]) if x.strip()), "")
        after = [x for x in lines[index + 1 : index + 6] if x.strip()][:2]
        if _DATE_RANGE.search(before) or (after and _DATE_RANGE.search(after[0])):
            continue
        if len(after) == 2 and _DATE_RANGE.search(after[1]):
            before_role = position
        elif not line.strip():
            blank_line = position
        line_break = position
    space = text.rfind(" ", limit // 2, limit)
    return before_role or blank_line or line_break or (space if space > 0 else limit)


def split_text(text: str, limit: int) -> list[str]:
    """Cuts text into parts of at most `limit` characters, without losing any words."""
    parts: list[str] = []
    while len(text) > limit:
        cut = _best_cut(text, limit)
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


def _prompt(provider: LLMProvider) -> ai.Prompt:
    if provider.compact_prompts:
        return ai.load_prompt(COMPACT_PROMPT_NAME, COMPACT_PROMPT_VERSION)
    return ai.load_prompt(PROMPT_NAME, PROMPT_VERSION)


def _output_model(provider: LLMProvider, part: str) -> type[CvExtraction]:
    if not provider.compact_prompts:
        return CvExtraction
    return CompactCvExtraction if _DATE_RANGE.search(part) else CompactCvExtractionWithoutRoles


async def _extract(
    session_factory: SessionFactory, owner_id: uuid.UUID, cv_text: str
) -> CvExtraction:
    provider = ai.get_provider()
    prompt = _prompt(provider)
    pending = split_text(cv_text, provider.max_part_chars)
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
        # Small models copy from this context instead of the CV, so they don't get it.
        if previous_role and not provider.compact_prompts:
            context = previous_role.model_dump_json(exclude={"highlights", "description"})
            message += "\n\n" + ai.data_block("previous_role", context)
            message += (
                "\n\nThis part follows straight on from the part that ended in <previous_role>. "
                "Any duties or achievements before the first new role heading belong to that role: "
                "return them as its highlights, in the first `experience` item."
            )
        try:
            result = await ai.run_structured(
                session_factory,
                owner_id=owner_id,
                purpose="cv_extract",
                prompt=prompt,
                user_message=message,
                output_model=_output_model(provider, part),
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

    try:
        prompt_id = _prompt(ai.get_provider()).id
    except ai.AINotConfiguredError:
        prompt_id = None  # reported below, after the CV itself has been checked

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
        run.prompt_version = prompt_id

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
