import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.db.owned import OwnedMixin


class CvDocument(OwnedMixin, TimestampMixin, Base):
    """An uploaded CV. The original file is kept untouched in storage."""

    __tablename__ = "cv_documents"
    __table_args__ = (
        UniqueConstraint("owner_id", "sha256"),
        CheckConstraint("file_type IN ('pdf', 'docx')", name="file_type_valid"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    file_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    # Set once the text has been extracted; retries and re-runs reuse it.
    text_storage_key: Mapped[str | None] = mapped_column(Text)
    char_count: Mapped[int | None] = mapped_column(Integer)


class ExtractionStatus:
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    ACTIVE = (QUEUED, RUNNING)


class ExtractionRun(OwnedMixin, TimestampMixin, Base):
    """One attempt to turn a CV into extracted facts."""

    __tablename__ = "extraction_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="status_valid"
        ),
        Index("ix_extraction_runs_cv_document_id_created_at", "cv_document_id", "created_at"),
        # At most one unfinished run per document, so two runs never race to replace facts.
        Index(
            "uq_extraction_runs_active_per_document",
            "cv_document_id",
            unique=True,
            postgresql_where="status IN ('queued', 'running')",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cv_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cv_documents.id", ondelete="CASCADE"), nullable=False
    )
    background_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(Text, nullable=False, default=ExtractionStatus.QUEUED)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    facts_created: Mapped[int | None] = mapped_column(Integer)
    facts_dropped: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProfileFact(OwnedMixin, TimestampMixin, Base):
    """One fact about the user. Only `confirmed` facts may appear in generated documents."""

    __tablename__ = "profile_facts"
    __table_args__ = (
        CheckConstraint(
            "section IN ('summary', 'experience', 'skill', 'project', 'education', "
            "'certification')",
            name="section_valid",
        ),
        CheckConstraint("source IN ('cv', 'manual', 'voice')", name="source_valid"),
        CheckConstraint("status IN ('extracted', 'confirmed')", name="status_valid"),
        CheckConstraint(
            "(status = 'confirmed') = (confirmed_at IS NOT NULL)", name="confirmed_at_matches"
        ),
        Index("ix_profile_facts_owner_id_status_section", "owner_id", "status", "section"),
        Index("ix_profile_facts_cv_document_id", "cv_document_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    section: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    # The passage of the CV the fact came from, shown on the review screen.
    source_text: Mapped[str | None] = mapped_column(Text)
    cv_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cv_documents.id", ondelete="SET NULL")
    )
    extraction_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("extraction_runs.id", ondelete="SET NULL")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProfileFactLink(OwnedMixin, TimestampMixin, Base):
    """Links a skill to a fact that supports it: an experience, project, education or
    certification."""

    __tablename__ = "profile_fact_links"
    __table_args__ = (
        UniqueConstraint("skill_fact_id", "supporting_fact_id"),
        CheckConstraint("skill_fact_id <> supporting_fact_id", name="not_self"),
        Index("ix_profile_fact_links_supporting_fact_id", "supporting_fact_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    skill_fact_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("profile_facts.id", ondelete="CASCADE"), nullable=False
    )
    supporting_fact_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("profile_facts.id", ondelete="CASCADE"), nullable=False
    )


class ProfileVersion(OwnedMixin, TimestampMixin, Base):
    """A snapshot of every confirmed fact and link, written on each change to them."""

    __tablename__ = "profile_versions"
    __table_args__ = (
        UniqueConstraint("owner_id", "version_number"),
        CheckConstraint("version_number >= 1", name="version_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    change_summary: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
