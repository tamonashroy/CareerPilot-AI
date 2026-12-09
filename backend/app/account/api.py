import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.account import service
from app.auth import service as auth_service
from app.auth.dependencies import AppSettings, CurrentSessionDep, DbSession
from app.auth.models import User
from app.auth.passwords import MAX_PASSWORD_LENGTH
from app.auth.sessions import clear_session_cookies
from app.core.errors import AppError
from app.features.service import require_feature

router = APIRouter(prefix="/account", tags=["account"])


class SessionItem(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    user_agent: str | None
    ip_address: str | None
    current: bool


class SessionList(BaseModel):
    items: list[SessionItem]


class DeleteAccountRequest(BaseModel):
    password: Annotated[str | None, Field(max_length=MAX_PASSWORD_LENGTH)] = None
    confirm_email: Annotated[str | None, Field(max_length=254)] = None


@router.get("/sessions")
async def list_sessions(current: CurrentSessionDep, db: DbSession) -> SessionList:
    sessions = await service.list_sessions(db, current.user.id)
    return SessionList(
        items=[
            SessionItem(
                id=s.id,
                created_at=s.created_at,
                last_seen_at=s.last_seen_at,
                user_agent=s.user_agent,
                ip_address=s.ip_address,
                current=s.id == current.session.id,
            )
            for s in sessions
        ]
    )


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(
    session_id: uuid.UUID,
    current: CurrentSessionDep,
    db: DbSession,
    response: Response,
    settings: AppSettings,
) -> None:
    if not await service.revoke_session(db, current.user.id, session_id):
        raise AppError(404, "not_found", "Session not found.")
    if session_id == current.session.id:
        clear_session_cookies(response, settings)


@router.get("/export")
async def export(
    user: Annotated[User, Depends(require_feature("data_export"))], db: DbSession
) -> JSONResponse:
    bundle = await service.export_bundle(db, user)
    return JSONResponse(
        bundle,
        headers={"Content-Disposition": 'attachment; filename="careerpilot-export.json"'},
    )


@router.delete("", status_code=204)
async def delete_account(
    body: DeleteAccountRequest,
    current: CurrentSessionDep,
    db: DbSession,
    response: Response,
    settings: AppSettings,
) -> None:
    await auth_service.delete_account(
        db, current.user, password=body.password, confirm_email=body.confirm_email
    )
    clear_session_cookies(response, settings)
