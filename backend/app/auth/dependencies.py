"""Request dependencies: the database session, the signed-in user, and role checks.

Endpoints get the user only from the session cookie. No endpoint accepts a user ID from the client
for its own data.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import Role, User
from app.auth.sessions import SESSION_COOKIE, CurrentSession, resolve_session
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.db.session import SessionFactory, get_session_factory


async def get_db(
    session_factory: Annotated[SessionFactory, Depends(get_session_factory)],
) -> AsyncIterator[AsyncSession]:
    """A session per request. Writers commit explicitly; anything uncommitted is rolled back."""
    async with session_factory() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _not_authenticated() -> AppError:
    return AppError(401, "not_authenticated", "Please sign in.")


async def get_optional_session(request: Request, db: DbSession) -> CurrentSession | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    return await resolve_session(db, token)


async def get_current_session(
    current: Annotated[CurrentSession | None, Depends(get_optional_session)],
) -> CurrentSession:
    if current is None:
        raise _not_authenticated()
    return current


async def get_current_user(
    current: Annotated[CurrentSession, Depends(get_current_session)],
) -> User:
    return current.user


CurrentSessionDep = Annotated[CurrentSession, Depends(get_current_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(role: Role) -> Callable[..., Awaitable[User]]:
    async def dependency(user: CurrentUser) -> User:
        if user.role != role.value:
            raise AppError(403, "forbidden", "You don't have access to this.")
        return user

    return dependency


def client_ip(request: Request) -> str:
    # The socket address. Behind a proxy this needs trusted forwarded headers (see known issues).
    return request.client.host if request.client else "unknown"
