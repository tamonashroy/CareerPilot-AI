"""Feature checks. Premium-able actions depend on `require_feature`, so billing can be added later
by changing who has which feature, without touching the endpoints."""

import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, DbSession
from app.auth.models import User
from app.core.errors import AppError
from app.features.models import Feature, UserFeature


async def is_enabled(db: AsyncSession, user_id: uuid.UUID, key: str) -> bool:
    """The user's override if there is one, otherwise the feature's default. Unknown is off."""
    enabled = await db.scalar(
        select(func.coalesce(UserFeature.enabled, Feature.default_enabled))
        .select_from(Feature)
        .outerjoin(
            UserFeature,
            and_(UserFeature.feature_key == Feature.key, UserFeature.owner_id == user_id),
        )
        .where(Feature.key == key)
    )
    return bool(enabled)


async def features_for(db: AsyncSession, user_id: uuid.UUID) -> dict[str, bool]:
    rows = await db.execute(
        select(Feature.key, func.coalesce(UserFeature.enabled, Feature.default_enabled))
        .outerjoin(
            UserFeature,
            and_(UserFeature.feature_key == Feature.key, UserFeature.owner_id == user_id),
        )
        .order_by(Feature.key)
    )
    return {key: bool(enabled) for key, enabled in rows}


def require_feature(key: str) -> Callable[..., Awaitable[User]]:
    """A dependency that allows the request only if the current user has the feature."""

    async def dependency(user: CurrentUser, db: DbSession) -> User:
        if not await is_enabled(db, user.id, key):
            raise AppError(
                403,
                "feature_not_available",
                "This feature isn't available on your account.",
                {"feature": key},
            )
        return user

    return dependency
