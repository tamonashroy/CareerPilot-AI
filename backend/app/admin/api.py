import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.auth.dependencies import DbSession, require_role
from app.auth.models import Role, User

router = APIRouter(
    prefix="/admin", tags=["admin"], dependencies=[Depends(require_role(Role.ADMIN))]
)


class AdminUser(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    email_verified: bool
    created_at: datetime


class AdminUserPage(BaseModel):
    items: list[AdminUser]
    total: int
    limit: int
    offset: int


@router.get("/users")
async def list_users(
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AdminUserPage:
    total = await db.scalar(select(func.count()).select_from(User)) or 0
    users = (
        await db.execute(
            select(User).order_by(User.created_at, User.id).limit(limit).offset(offset)
        )
    ).scalars()
    return AdminUserPage(
        items=[
            AdminUser(
                id=u.id,
                email=u.email,
                role=u.role,
                email_verified=u.email_verified_at is not None,
                created_at=u.created_at,
            )
            for u in users
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
