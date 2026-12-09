from sqlalchemy import Boolean, ForeignKey, PrimaryKeyConstraint, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.db.owned import OwnedMixin


class Feature(TimestampMixin, Base):
    """A premium-able capability. In the MVP every feature is on for everyone."""

    __tablename__ = "features"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    default_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)


class UserFeature(OwnedMixin, TimestampMixin, Base):
    """A per-user override of a feature's default."""

    __tablename__ = "user_features"
    __table_args__ = (PrimaryKeyConstraint("owner_id", "feature_key"),)

    feature_key: Mapped[str] = mapped_column(
        Text, ForeignKey("features.key", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
