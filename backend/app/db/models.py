"""Imports every model, so Base.metadata knows all tables (used by Alembic and tests)."""

from app.auth.models import AuthToken, OAuthIdentity, RateLimitBucket, User, UserSession
from app.features.models import Feature, UserFeature
from app.queue.models import BackgroundJob

__all__ = [
    "AuthToken",
    "BackgroundJob",
    "Feature",
    "OAuthIdentity",
    "RateLimitBucket",
    "User",
    "UserFeature",
    "UserSession",
]
