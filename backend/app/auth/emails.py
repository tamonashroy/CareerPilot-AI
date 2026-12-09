"""Account emails, sent by the worker.

A job's payload holds only the kind of email and the user's ID, never a token. The handler creates
the single-use token itself, so no secret sits in the queue table, and a retried job simply sends a
fresh link that replaces the previous one.
"""

import uuid
from datetime import timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthToken, TokenPurpose, User
from app.auth.sessions import now
from app.auth.tokens import hash_token, new_token
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.email.sender import EmailMessage, get_email_sender
from app.queue import service as queue
from app.queue.errors import PermanentJobError

AUTH_EMAIL_JOB_TYPE = "auth.email"
TOKEN_LIFETIMES = {
    TokenPurpose.VERIFY_EMAIL: timedelta(hours=24),
    TokenPurpose.RESET_PASSWORD: timedelta(hours=1),
}


class AuthEmail(StrEnum):
    VERIFY_EMAIL = "verify_email"
    RESET_PASSWORD = "reset_password"  # noqa: S105  # an email kind, not a password
    ACCOUNT_EXISTS = "account_exists"


async def enqueue_auth_email(
    db: AsyncSession, kind: AuthEmail, user_id: uuid.UUID, idempotency_key: str | None = None
) -> None:
    """Queues an email in the caller's transaction."""
    await queue.enqueue(
        db,
        job_type=AUTH_EMAIL_JOB_TYPE,
        payload={"kind": kind.value, "user_id": str(user_id)},
        idempotency_key=idempotency_key or f"auth-email:{kind.value}:{user_id}:{uuid.uuid4()}",
        timeout_seconds=60,
    )


async def _issue_token(db: AsyncSession, user: User, purpose: TokenPurpose) -> str:
    # Only the newest link works: older unused ones for the same purpose are removed.
    await db.execute(
        delete(AuthToken).where(
            AuthToken.owner_id == user.id,
            AuthToken.purpose == purpose.value,
            AuthToken.used_at.is_(None),
        )
    )
    token = new_token()
    db.add(
        AuthToken(
            owner_id=user.id,
            purpose=purpose.value,
            token_hash=hash_token(token),
            expires_at=now() + TOKEN_LIFETIMES[purpose],
        )
    )
    return token


def _link(path: str, token: str) -> str:
    # The token goes in the fragment, which browsers never send to servers or in Referer headers.
    return f"{get_settings().app_base_url.rstrip('/')}{path}#token={token}"


def _message(kind: AuthEmail, user: User, token: str | None) -> EmailMessage:
    if kind is AuthEmail.VERIFY_EMAIL:
        assert token is not None  # noqa: S101
        return EmailMessage(
            to=user.email,
            subject="Confirm your CareerPilot AI email address",
            body=(
                "Confirm your email address to finish creating your account:\n\n"
                f"{_link('/verify-email', token)}\n\n"
                "The link works once and expires in 24 hours. "
                "If you didn't sign up, you can ignore this email."
            ),
        )
    if kind is AuthEmail.RESET_PASSWORD:
        assert token is not None  # noqa: S101
        return EmailMessage(
            to=user.email,
            subject="Reset your CareerPilot AI password",
            body=(
                "Use this link to choose a new password:\n\n"
                f"{_link('/reset-password', token)}\n\n"
                "The link works once and expires in 1 hour. Resetting signs you out everywhere. "
                "If you didn't ask for this, you can ignore this email."
            ),
        )
    return EmailMessage(
        to=user.email,
        subject="You already have a CareerPilot AI account",
        body=(
            "Someone tried to create a CareerPilot AI account with this email address, "
            "but you already have one.\n\n"
            f"Sign in: {get_settings().app_base_url.rstrip('/')}/login\n"
            f"Forgot your password? {get_settings().app_base_url.rstrip('/')}/forgot-password\n\n"
            "If this wasn't you, you can ignore this email."
        ),
    )


async def send_auth_email(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        kind = AuthEmail(payload["kind"])
        user_id = uuid.UUID(payload["user_id"])
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("invalid auth email payload") from exc

    async with get_session_factory()() as db:
        user = await db.get(User, user_id)
        if user is None:
            return {"sent": False, "reason": "user_deleted"}
        if kind is AuthEmail.VERIFY_EMAIL and user.email_verified_at is not None:
            return {"sent": False, "reason": "already_verified"}

        token: str | None = None
        if kind is AuthEmail.VERIFY_EMAIL:
            token = await _issue_token(db, user, TokenPurpose.VERIFY_EMAIL)
        elif kind is AuthEmail.RESET_PASSWORD:
            token = await _issue_token(db, user, TokenPurpose.RESET_PASSWORD)
        message = _message(kind, user, token)
        await db.commit()

    await get_email_sender().send(message)
    return {"sent": True, "kind": kind.value}
