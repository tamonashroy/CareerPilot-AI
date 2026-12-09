"""Owner scoping for user-owned tables.

Every user-owned model uses `OwnedMixin`, and every read or write of one goes through these helpers
with the authenticated user's ID. A row owned by someone else looks exactly like a missing row, so
callers answer 404 and never reveal that it exists.
"""

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Select, delete, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column


class OwnedMixin:
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )


def select_owned[OwnedT: OwnedMixin](model: type[OwnedT], owner_id: uuid.UUID) -> Select[OwnedT]:
    return select(model).where(model.owner_id == owner_id)


async def get_owned[OwnedT: OwnedMixin](
    session: AsyncSession, model: type[OwnedT], owner_id: uuid.UUID, row_id: Any
) -> OwnedT | None:
    statement = select_owned(model, owner_id).where(model.id == row_id)  # type: ignore[attr-defined]
    return (await session.execute(statement)).scalar_one_or_none()


async def delete_owned[OwnedT: OwnedMixin](
    session: AsyncSession, model: type[OwnedT], owner_id: uuid.UUID, row_id: Any
) -> bool:
    """Deletes one row if the owner matches. Returns whether a row was deleted."""
    statement = (
        delete(model)
        .where(model.owner_id == owner_id, model.id == row_id)  # type: ignore[attr-defined]
        .returning(model.id)  # type: ignore[attr-defined]
    )
    return (await session.execute(statement)).first() is not None
