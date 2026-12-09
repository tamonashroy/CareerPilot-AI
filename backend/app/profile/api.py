import uuid
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Path, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.auth.dependencies import AppSettings, CurrentUser, DbSession
from app.auth.models import User
from app.core.errors import AppError
from app.features.service import require_feature
from app.profile import service
from app.profile.models import ProfileVersion
from app.profile.schemas import FactSource, FactStatus, Section

router = APIRouter(prefix="/profile", tags=["profile"])

MAX_PAGE_SIZE = 200
MAX_BULK_IDS = 500
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]


# --- Response models ---------------------------------------------------------------------------


class RunOut(BaseModel):
    id: uuid.UUID
    status: str
    facts_created: int | None
    facts_dropped: int | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None


class DocumentOut(BaseModel):
    id: uuid.UUID
    original_filename: str
    file_type: str
    size_bytes: int
    char_count: int | None
    created_at: datetime
    latest_run: RunOut | None


class DocumentList(BaseModel):
    items: list[DocumentOut]
    total: int
    offset: int
    limit: int


class FactOut(BaseModel):
    id: uuid.UUID
    section: Section
    data: dict[str, Any]
    source: FactSource
    status: FactStatus
    source_text: str | None
    cv_document_id: uuid.UUID | None
    linked_fact_ids: list[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    confirmed_at: datetime | None


class FactList(BaseModel):
    items: list[FactOut]
    total: int
    offset: int
    limit: int


class VersionSummary(BaseModel):
    version_number: int
    change_summary: str
    created_at: datetime


class VersionOut(VersionSummary):
    snapshot: dict[str, Any]


class VersionList(BaseModel):
    items: list[VersionSummary]
    total: int
    offset: int
    limit: int


class ProfileOut(BaseModel):
    version: VersionSummary | None
    facts: list[FactOut]
    pending_review: int


# --- Request models ----------------------------------------------------------------------------


class FactCreate(BaseModel):
    section: Section
    data: dict[str, Any]


class FactUpdate(BaseModel):
    data: dict[str, Any]


class ConfirmRequest(BaseModel):
    ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_BULK_IDS)]


class LinksRequest(BaseModel):
    supporting_fact_ids: Annotated[list[uuid.UUID], Field(max_length=100)]


# --- Conversions -------------------------------------------------------------------------------


def _document_out(view: service.DocumentView) -> DocumentOut:
    d, run = view.document, view.latest_run
    return DocumentOut(
        id=d.id,
        original_filename=d.original_filename,
        file_type=d.file_type,
        size_bytes=d.size_bytes,
        char_count=d.char_count,
        created_at=d.created_at,
        latest_run=RunOut.model_validate(run, from_attributes=True) if run else None,
    )


def _fact_out(view: service.FactView) -> FactOut:
    f = view.fact
    return FactOut(
        id=f.id,
        section=Section(f.section),
        data=f.data,
        source=FactSource(f.source),
        status=FactStatus(f.status),
        source_text=f.source_text,
        cv_document_id=f.cv_document_id,
        linked_fact_ids=view.linked_fact_ids,
        created_at=f.created_at,
        updated_at=f.updated_at,
        confirmed_at=f.confirmed_at,
    )


def _version_summary(v: ProfileVersion) -> VersionSummary:
    return VersionSummary(
        version_number=v.version_number, change_summary=v.change_summary, created_at=v.created_at
    )


# --- CVs ---------------------------------------------------------------------------------------


@router.post("/cv", status_code=202)
async def upload_cv(
    file: UploadFile,
    user: Annotated[User, Depends(require_feature("cv_import"))],
    db: DbSession,
    settings: AppSettings,
    response: Response,
) -> DocumentOut:
    data = await file.read(settings.cv_max_bytes + 1)
    if len(data) > settings.cv_max_bytes:
        limit_mb = settings.cv_max_bytes // (1024 * 1024)
        raise AppError(413, "file_too_large", f"The file is larger than {limit_mb} MB.")
    view, created = await service.upload_cv(db, user.id, file.filename, data)
    if not created:
        response.status_code = 200
    return _document_out(view)


@router.get("/cv")
async def list_cvs(
    user: CurrentUser, db: DbSession, offset: Offset = 0, limit: Limit = 50
) -> DocumentList:
    views, total = await service.list_documents(db, user.id, offset=offset, limit=limit)
    return DocumentList(
        items=[_document_out(v) for v in views], total=total, offset=offset, limit=limit
    )


@router.get("/cv/{document_id}")
async def get_cv(document_id: uuid.UUID, user: CurrentUser, db: DbSession) -> DocumentOut:
    return _document_out(await service.get_document(db, user.id, document_id))


@router.get("/cv/{document_id}/file")
async def download_cv(document_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    document, data = await service.read_original(db, user.id, document_id)
    filename = quote(document.original_filename)
    return Response(
        data,
        media_type=CONTENT_TYPES[document.file_type],
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.post("/cv/{document_id}/extract", status_code=202)
async def extract_cv(
    document_id: uuid.UUID,
    user: Annotated[User, Depends(require_feature("cv_import"))],
    db: DbSession,
) -> DocumentOut:
    return _document_out(await service.start_extraction(db, user.id, document_id))


@router.delete("/cv/{document_id}", status_code=204)
async def delete_cv(document_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    await service.delete_document(db, user.id, document_id)


# --- Facts -------------------------------------------------------------------------------------


@router.get("/facts")
async def list_facts(
    user: CurrentUser,
    db: DbSession,
    status: FactStatus | None = None,
    section: Section | None = None,
    offset: Offset = 0,
    limit: Limit = 200,
) -> FactList:
    views, total = await service.list_facts(
        db, user.id, status=status, section=section, offset=offset, limit=limit
    )
    return FactList(items=[_fact_out(v) for v in views], total=total, offset=offset, limit=limit)


@router.post("/facts", status_code=201)
async def create_fact(body: FactCreate, user: CurrentUser, db: DbSession) -> FactOut:
    return _fact_out(await service.create_fact(db, user.id, body.section, body.data))


@router.post("/facts/confirm")
async def confirm_facts(body: ConfirmRequest, user: CurrentUser, db: DbSession) -> FactList:
    views = await service.confirm_facts(db, user.id, body.ids)
    return FactList(
        items=[_fact_out(v) for v in views], total=len(views), offset=0, limit=len(views)
    )


@router.patch("/facts/{fact_id}")
async def update_fact(
    fact_id: uuid.UUID, body: FactUpdate, user: CurrentUser, db: DbSession
) -> FactOut:
    return _fact_out(await service.update_fact(db, user.id, fact_id, body.data))


@router.post("/facts/{fact_id}/confirm")
async def confirm_fact(fact_id: uuid.UUID, user: CurrentUser, db: DbSession) -> FactOut:
    return _fact_out((await service.confirm_facts(db, user.id, [fact_id]))[0])


@router.delete("/facts/{fact_id}", status_code=204)
async def delete_fact(fact_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    await service.delete_fact(db, user.id, fact_id)


@router.put("/facts/{fact_id}/links")
async def set_links(
    fact_id: uuid.UUID, body: LinksRequest, user: CurrentUser, db: DbSession
) -> FactOut:
    return _fact_out(await service.set_links(db, user.id, fact_id, body.supporting_fact_ids))


# --- Profile and versions ----------------------------------------------------------------------


@router.get("")
async def get_profile(user: CurrentUser, db: DbSession) -> ProfileOut:
    facts, _ = await service.list_facts(
        db, user.id, status=FactStatus.CONFIRMED, section=None, offset=0, limit=10_000
    )
    _, pending = await service.list_facts(
        db, user.id, status=FactStatus.EXTRACTED, section=None, offset=0, limit=1
    )
    version = await service.current_version(db, user.id)
    return ProfileOut(
        version=_version_summary(version) if version else None,
        facts=[_fact_out(v) for v in facts],
        pending_review=pending,
    )


@router.get("/versions")
async def list_versions(
    user: CurrentUser, db: DbSession, offset: Offset = 0, limit: Limit = 50
) -> VersionList:
    versions, total = await service.list_versions(db, user.id, offset=offset, limit=limit)
    return VersionList(
        items=[_version_summary(v) for v in versions], total=total, offset=offset, limit=limit
    )


@router.get("/versions/{number}")
async def get_version(
    number: Annotated[int, Path(ge=1)], user: CurrentUser, db: DbSession
) -> VersionOut:
    version = await service.get_version(db, user.id, number)
    return VersionOut(
        version_number=version.version_number,
        change_summary=version.change_summary,
        created_at=version.created_at,
        snapshot=version.snapshot,
    )
