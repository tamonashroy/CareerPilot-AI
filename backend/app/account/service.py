"""The signed-in user's own account data: sessions and the export bundle."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import OAuthIdentity, User, UserSession
from app.db.owned import delete_owned, select_owned
from app.features.service import features_for
from app.profile import service as profile_service

EXPORT_FORMAT_VERSION = 2


async def list_sessions(db: AsyncSession, owner_id: uuid.UUID) -> list[UserSession]:
    statement = select_owned(UserSession, owner_id).order_by(UserSession.last_seen_at.desc())
    return list((await db.execute(statement)).scalars().all())


async def revoke_session(db: AsyncSession, owner_id: uuid.UUID, session_id: uuid.UUID) -> bool:
    deleted = await delete_owned(db, UserSession, owner_id, session_id)
    await db.commit()
    return deleted


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


async def export_bundle(db: AsyncSession, user: User) -> dict[str, Any]:
    """Everything stored about the user, without secrets: no hashes, tokens or session IDs."""
    identities = (await db.execute(select_owned(OAuthIdentity, user.id))).scalars().all()
    sessions = await list_sessions(db, user.id)
    return {
        "format_version": EXPORT_FORMAT_VERSION,
        "exported_at": datetime.now(UTC).isoformat(),
        "account": {
            "id": str(user.id),
            "email": user.email,
            "role": user.role,
            "email_verified_at": _iso(user.email_verified_at),
            "has_password": user.password_hash is not None,
            "created_at": _iso(user.created_at),
            "updated_at": _iso(user.updated_at),
        },
        "linked_identities": [
            {"provider": i.provider, "email": i.email, "linked_at": _iso(i.created_at)}
            for i in identities
        ],
        "sessions": [
            {
                "created_at": _iso(s.created_at),
                "last_seen_at": _iso(s.last_seen_at),
                "expires_at": _iso(s.expires_at),
                "user_agent": s.user_agent,
                "ip_address": s.ip_address,
            }
            for s in sessions
        ],
        "features": await features_for(db, user.id),
        "profile": await profile_service.export_profile(db, user.id),
    }
