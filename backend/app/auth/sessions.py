"""Server-side sessions, and the cookies that carry them."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Response
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User, UserSession
from app.auth.tokens import hash_token, new_token, sign_value
from app.core.config import Settings

SESSION_COOKIE = "cp_session"
CSRF_COOKIE = "cp_csrf"
IDLE_TIMEOUT = timedelta(days=14)
ABSOLUTE_TIMEOUT = timedelta(days=30)
# last_seen_at is only written this often, so most requests don't write to the database.
TOUCH_INTERVAL = timedelta(minutes=5)
MAX_USER_AGENT_LENGTH = 256
CSRF_PURPOSE = "csrf"
ANONYMOUS_BINDING = "anonymous"


@dataclass(frozen=True)
class CurrentSession:
    session: UserSession
    user: User


def now() -> datetime:
    return datetime.now(UTC)


async def create_session(
    db: AsyncSession, user: User, *, user_agent: str | None, ip_address: str | None
) -> str:
    """Creates a session in the caller's transaction and returns the cookie token."""
    token = new_token()
    moment = now()
    db.add(
        UserSession(
            owner_id=user.id,
            token_hash=hash_token(token),
            user_agent=(user_agent or "")[:MAX_USER_AGENT_LENGTH] or None,
            ip_address=ip_address,
            last_seen_at=moment,
            expires_at=moment + ABSOLUTE_TIMEOUT,
        )
    )
    await db.flush()
    return token


async def resolve_session(db: AsyncSession, token: str) -> CurrentSession | None:
    """Finds the live session for a cookie token, refreshing its idle timer now and then."""
    row = (
        await db.execute(
            select(UserSession, User)
            .join(User, User.id == UserSession.owner_id)
            .where(UserSession.token_hash == hash_token(token))
        )
    ).first()
    if row is None:
        return None
    session, user = row
    moment = now()
    if session.expires_at <= moment or session.last_seen_at + IDLE_TIMEOUT <= moment:
        await db.delete(session)
        await db.commit()
        return None
    if moment - session.last_seen_at >= TOUCH_INTERVAL:
        await db.execute(
            update(UserSession).where(UserSession.id == session.id).values(last_seen_at=moment)
        )
        await db.commit()
    return CurrentSession(session, user)


async def delete_session_by_token(db: AsyncSession, token: str) -> None:
    await db.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))


async def delete_all_sessions(
    db: AsyncSession, user_id: uuid.UUID, *, keep: uuid.UUID | None = None
) -> None:
    statement = delete(UserSession).where(UserSession.owner_id == user_id)
    if keep is not None:
        statement = statement.where(UserSession.id != keep)
    await db.execute(statement)


def csrf_binding(session_token: str | None) -> str:
    """What a CSRF token is tied to: the session cookie's hash, or 'anonymous' without one."""
    return hash_token(session_token) if session_token else ANONYMOUS_BINDING


def new_csrf_token(settings: Settings, session_token: str | None) -> str:
    nonce = new_token()
    signature = sign_value(
        settings.secret_key.get_secret_value(),
        CSRF_PURPOSE,
        f"{csrf_binding(session_token)}.{nonce}",
    )
    return f"{nonce}.{signature}"


def set_csrf_cookie(response: Response, settings: Settings, session_token: str | None) -> str:
    token = new_csrf_token(settings, session_token)
    # Readable by the page's JavaScript on purpose: it echoes the value in a header.
    response.set_cookie(
        CSRF_COOKIE,
        token,
        secure=settings.cookies_secure,
        httponly=False,
        samesite="lax",
        path="/",
    )
    return token


def set_session_cookies(response: Response, settings: Settings, session_token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=int(ABSOLUTE_TIMEOUT.total_seconds()),
        secure=settings.cookies_secure,
        httponly=True,
        # Lax, so the cookie is sent when Google redirects back to the app.
        samesite="lax",
        path="/",
    )
    set_csrf_cookie(response, settings, session_token)


def clear_session_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        SESSION_COOKIE, path="/", secure=settings.cookies_secure, httponly=True, samesite="lax"
    )
    set_csrf_cookie(response, settings, None)
