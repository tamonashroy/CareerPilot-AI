"""Fixed-window rate limiting, counted in PostgreSQL so it needs no other infrastructure.

Each hit commits in its own transaction, so it counts even when the request itself then fails,
which is exactly the case that matters for failed logins.
"""

import hashlib
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert

from app.auth.models import RateLimitBucket
from app.core.errors import AppError
from app.db.session import SessionFactory


@dataclass(frozen=True)
class Rule:
    name: str
    limit: int
    window_seconds: int


LOGIN_PER_ACCOUNT = Rule("login_account", 5, 60)
LOGIN_PER_IP = Rule("login_ip", 30, 3600)
REGISTER_PER_IP = Rule("register_ip", 5, 3600)
EMAIL_PER_ADDRESS = Rule("email_address", 3, 3600)
EMAIL_PER_IP = Rule("email_ip", 10, 3600)


def subject_key(*parts: str) -> str:
    """Hashes the parts, so emails and IP addresses aren't stored in the table."""
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def _window_start(moment: datetime, window_seconds: int) -> datetime:
    start = math.floor(moment.timestamp() / window_seconds) * window_seconds
    return datetime.fromtimestamp(start, UTC)


async def hit(session_factory: SessionFactory, rule: Rule, subject: str) -> None:
    """Counts one attempt. Raises a 429 once the rule's limit is passed."""
    moment = datetime.now(UTC)
    window_start = _window_start(moment, rule.window_seconds)
    key = f"{rule.name}:{subject}"
    statement = (
        insert(RateLimitBucket)
        .values(key=key, window_start=window_start, count=1)
        .on_conflict_do_update(
            index_elements=[RateLimitBucket.key, RateLimitBucket.window_start],
            set_={"count": RateLimitBucket.count + 1},
        )
        .returning(RateLimitBucket.count)
    )
    async with session_factory.begin() as session:
        count = (await session.execute(statement)).scalar_one()

    if count > rule.limit:
        window_end = window_start + timedelta(seconds=rule.window_seconds)
        retry_after = max(1, math.ceil((window_end - moment).total_seconds()))
        raise AppError(
            429,
            "rate_limited",
            "Too many attempts. Please wait and try again.",
            {"retry_after_seconds": retry_after},
            headers={"Retry-After": str(retry_after)},
        )


async def prune(session_factory: SessionFactory, *, older_than: timedelta) -> int:
    """Deletes old windows. Returns how many rows were removed."""
    cutoff = datetime.now(UTC) - older_than
    async with session_factory.begin() as session:
        result = await session.execute(
            delete(RateLimitBucket)
            .where(RateLimitBucket.window_start < cutoff)
            .returning(RateLimitBucket.key)
        )
        return len(result.all())
