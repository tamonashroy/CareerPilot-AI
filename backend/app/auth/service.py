"""Account rules: registration, verification, sign-in, password reset, Google linking, deletion.

Functions take an AsyncSession and commit their own changes, so a failure leaves nothing half-done.
"""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.emails import AuthEmail, enqueue_auth_email
from app.auth.models import AuthToken, OAuthIdentity, Role, TokenPurpose, User
from app.auth.passwords import hash_password, needs_rehash, verify_password
from app.auth.sessions import delete_all_sessions, now
from app.auth.tokens import hash_token
from app.core.errors import AppError
from app.profile import service as profile_service

logger = logging.getLogger(__name__)

GOOGLE_PROVIDER = "google"


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _invalid_token() -> AppError:
    return AppError(400, "invalid_token", "This link is invalid or has expired.")


async def find_user_by_email(db: AsyncSession, email: str) -> User | None:
    return (
        await db.execute(select(User).where(User.email == normalize_email(email)))
    ).scalar_one_or_none()


async def register(db: AsyncSession, email: str, password: str) -> None:
    """Creates an unverified account and queues the verification email.

    If the address already has an account, that address gets a "you already have an account"
    email instead. The caller sees the same result either way, so it can't probe for accounts.
    """
    email = normalize_email(email)
    # Hashed in both cases, so the response time doesn't reveal which one happened.
    password_hash = await hash_password(password)
    created_id = (
        await db.execute(
            insert(User)
            .values(id=uuid.uuid4(), email=email, password_hash=password_hash, role=Role.USER.value)
            .on_conflict_do_nothing(index_elements=[User.email])
            .returning(User.id)
        )
    ).scalar_one_or_none()

    if created_id is not None:
        await enqueue_auth_email(db, AuthEmail.VERIFY_EMAIL, created_id)
        logger.info("user_registered", extra={"user_id": str(created_id)})
    else:
        existing = await find_user_by_email(db, email)
        assert existing is not None  # noqa: S101
        # At most one of these per account per hour, so the form can't be used to spam someone.
        hour = datetime.now(UTC).strftime("%Y%m%d%H")
        await enqueue_auth_email(
            db,
            AuthEmail.ACCOUNT_EXISTS,
            existing.id,
            idempotency_key=f"auth-email:account_exists:{existing.id}:{hour}",
        )
    await db.commit()


async def _consume_token(db: AsyncSession, token: str, purpose: TokenPurpose) -> AuthToken:
    row = (
        await db.execute(
            select(AuthToken)
            .where(
                AuthToken.token_hash == hash_token(token),
                AuthToken.purpose == purpose.value,
                AuthToken.used_at.is_(None),
                AuthToken.expires_at > now(),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise _invalid_token()
    row.used_at = now()
    return row


async def verify_email(db: AsyncSession, token: str) -> None:
    row = await _consume_token(db, token, TokenPurpose.VERIFY_EMAIL)
    await db.execute(
        update(User)
        .where(User.id == row.owner_id, User.email_verified_at.is_(None))
        .values(email_verified_at=now())
    )
    await db.commit()
    logger.info("email_verified", extra={"user_id": str(row.owner_id)})


async def resend_verification(db: AsyncSession, email: str) -> None:
    user = await find_user_by_email(db, email)
    if user is not None and user.email_verified_at is None:
        await enqueue_auth_email(db, AuthEmail.VERIFY_EMAIL, user.id)
        await db.commit()


async def authenticate(db: AsyncSession, email: str, password: str) -> User:
    """Returns the user for a correct email and password, or raises."""
    user = await find_user_by_email(db, email)
    password_hash = user.password_hash if user is not None else None
    if not await verify_password(password_hash, password) or user is None:
        logger.info("login_failed", extra={"reason": "invalid_credentials"})
        raise AppError(401, "invalid_credentials", "The email or password is incorrect.")

    if user.email_verified_at is None:
        # Only reported after the password is correct, so it doesn't reveal accounts.
        raise AppError(
            403,
            "email_not_verified",
            "Please confirm your email address first. We can send you a new link.",
        )

    assert password_hash is not None  # noqa: S101
    if needs_rehash(password_hash):
        user.password_hash = await hash_password(password)
        await db.commit()
    return user


async def forgot_password(db: AsyncSession, email: str) -> None:
    user = await find_user_by_email(db, email)
    if user is not None:
        await enqueue_auth_email(db, AuthEmail.RESET_PASSWORD, user.id)
        await db.commit()


async def reset_password(db: AsyncSession, token: str, new_password: str) -> None:
    """Sets a new password and signs the user out everywhere."""
    row = await _consume_token(db, token, TokenPurpose.RESET_PASSWORD)
    user = await db.get(User, row.owner_id)
    if user is None:
        raise _invalid_token()
    user.password_hash = await hash_password(new_password)
    # Receiving the email proves the address is theirs.
    if user.email_verified_at is None:
        user.email_verified_at = now()
    await delete_all_sessions(db, user.id)
    await db.commit()
    logger.info("password_reset", extra={"user_id": str(user.id)})


async def sign_in_with_google(db: AsyncSession, subject: str, email: str) -> User:
    """Finds or creates the account for a Google identity whose email Google has verified.

    A matching email links the identity to the existing account. If that account was never
    verified, whoever created it didn't prove they own the address, so its password and sessions
    are removed: otherwise someone could register a victim's email first and keep access.
    """
    identity = (
        await db.execute(
            select(OAuthIdentity).where(
                OAuthIdentity.provider == GOOGLE_PROVIDER, OAuthIdentity.subject == subject
            )
        )
    ).scalar_one_or_none()
    if identity is not None:
        user = await db.get(User, identity.owner_id)
        assert user is not None  # noqa: S101  # the foreign key cascades
        return user

    email = normalize_email(email)
    user = await find_user_by_email(db, email)
    if user is None:
        user = User(email=email, email_verified_at=now(), role=Role.USER.value)
        db.add(user)
        await db.flush()
        logger.info("user_registered", extra={"user_id": str(user.id), "method": "google"})
    elif user.email_verified_at is None:
        user.password_hash = None
        user.email_verified_at = now()
        await delete_all_sessions(db, user.id)
        await db.execute(delete(AuthToken).where(AuthToken.owner_id == user.id))
        logger.info("unverified_account_claimed_by_google", extra={"user_id": str(user.id)})

    # An account has at most one Google identity. A different Google account with the same
    # email (rare, but possible after an address changes hands) replaces the old link.
    await db.execute(
        delete(OAuthIdentity).where(
            OAuthIdentity.owner_id == user.id, OAuthIdentity.provider == GOOGLE_PROVIDER
        )
    )
    db.add(OAuthIdentity(owner_id=user.id, provider=GOOGLE_PROVIDER, subject=subject, email=email))
    await db.flush()
    return user


async def delete_account(
    db: AsyncSession, user: User, *, password: str | None, confirm_email: str | None
) -> None:
    """Deletes the account and, through foreign keys, everything it owns."""
    if user.password_hash is not None:
        if not password or not await verify_password(user.password_hash, password):
            raise AppError(403, "confirmation_failed", "The password is incorrect.")
    elif normalize_email(confirm_email or "") != user.email:
        raise AppError(403, "confirmation_failed", "Type your email address to confirm.")

    await db.execute(delete(User).where(User.id == user.id))
    await db.commit()
    await profile_service.delete_owner_files(user.id)
    logger.info("account_deleted", extra={"user_id": str(user.id)})
