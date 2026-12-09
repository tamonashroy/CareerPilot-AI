"""Password hashing with argon2id. Hashing is CPU-heavy, so it runs in a thread."""

import asyncio
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MIN_PASSWORD_LENGTH = 12
# Long inputs make hashing slow, so there's an upper limit.
MAX_PASSWORD_LENGTH = 128

_hasher = PasswordHasher()


@lru_cache
def _dummy_hash() -> str:
    return _hasher.hash("dummy password used to equalise timing")


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


def _verify(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


async def verify_password(password_hash: str | None, password: str) -> bool:
    """Checks a password. With no hash, still does the work, so timing doesn't reveal accounts."""
    if password_hash is None:
        await asyncio.to_thread(_verify, _dummy_hash(), password)
        return False
    return await asyncio.to_thread(_verify, password_hash, password)


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)
