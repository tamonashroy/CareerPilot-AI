"""Imports every model, so Base.metadata knows all tables (used by Alembic and tests)."""

from app.ai.models import AICall
from app.auth.models import AuthToken, OAuthIdentity, RateLimitBucket, User, UserSession
from app.features.models import Feature, UserFeature
from app.profile.models import (
    CvDocument,
    ExtractionRun,
    ProfileFact,
    ProfileFactLink,
    ProfileVersion,
)
from app.queue.models import BackgroundJob

__all__ = [
    "AICall",
    "AuthToken",
    "BackgroundJob",
    "CvDocument",
    "ExtractionRun",
    "Feature",
    "OAuthIdentity",
    "ProfileFact",
    "ProfileFactLink",
    "ProfileVersion",
    "RateLimitBucket",
    "User",
    "UserFeature",
    "UserSession",
]
