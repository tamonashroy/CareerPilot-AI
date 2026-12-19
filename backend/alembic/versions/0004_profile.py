"""Add the profile: CV documents, extraction runs, facts, skill links, versions and AI call logs.

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_calls",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=True),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('succeeded', 'invalid_output', 'error')",
            name=op.f("ck_ai_calls_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_ai_calls_owner_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_calls")),
    )
    op.create_index("ix_ai_calls_created_at", "ai_calls", ["created_at"], unique=False)
    op.create_index(op.f("ix_ai_calls_owner_id"), "ai_calls", ["owner_id"], unique=False)
    op.create_table(
        "cv_documents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("original_filename", sa.Text(), nullable=False),
        sa.Column("file_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("text_storage_key", sa.Text(), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=True),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "file_type IN ('pdf', 'docx')", name=op.f("ck_cv_documents_file_type_valid")
        ),
        sa.CheckConstraint("size_bytes > 0", name=op.f("ck_cv_documents_size_positive")),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_cv_documents_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cv_documents")),
        sa.UniqueConstraint("owner_id", "sha256", name=op.f("uq_cv_documents_owner_id_sha256")),
    )
    op.create_index(op.f("ix_cv_documents_owner_id"), "cv_documents", ["owner_id"], unique=False)
    op.create_table(
        "profile_versions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("change_summary", sa.Text(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "version_number >= 1", name=op.f("ck_profile_versions_version_positive")
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_profile_versions_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_versions")),
        sa.UniqueConstraint(
            "owner_id", "version_number", name=op.f("uq_profile_versions_owner_id_version_number")
        ),
    )
    op.create_index(
        op.f("ix_profile_versions_owner_id"), "profile_versions", ["owner_id"], unique=False
    )
    op.create_table(
        "extraction_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("cv_document_id", sa.UUID(), nullable=False),
        sa.Column("background_job_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("facts_created", sa.Integer(), nullable=True),
        sa.Column("facts_dropped", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_extraction_runs_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["cv_document_id"],
            ["cv_documents.id"],
            name=op.f("fk_extraction_runs_cv_document_id_cv_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_extraction_runs_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_extraction_runs")),
    )
    op.create_index(
        "ix_extraction_runs_cv_document_id_created_at",
        "extraction_runs",
        ["cv_document_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_extraction_runs_owner_id"), "extraction_runs", ["owner_id"], unique=False
    )
    op.create_index(
        "uq_extraction_runs_active_per_document",
        "extraction_runs",
        ["cv_document_id"],
        unique=True,
        postgresql_where="status IN ('queued', 'running')",
    )
    op.create_table(
        "profile_facts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=True),
        sa.Column("cv_document_id", sa.UUID(), nullable=True),
        sa.Column("extraction_run_id", sa.UUID(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'confirmed') = (confirmed_at IS NOT NULL)",
            name=op.f("ck_profile_facts_confirmed_at_matches"),
        ),
        sa.CheckConstraint(
            "section IN ('summary', 'experience', 'skill', 'project', 'education', "
            "'certification')",
            name=op.f("ck_profile_facts_section_valid"),
        ),
        sa.CheckConstraint(
            "source IN ('cv', 'manual', 'voice')", name=op.f("ck_profile_facts_source_valid")
        ),
        sa.CheckConstraint(
            "status IN ('extracted', 'confirmed')", name=op.f("ck_profile_facts_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["cv_document_id"],
            ["cv_documents.id"],
            name=op.f("fk_profile_facts_cv_document_id_cv_documents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["extraction_run_id"],
            ["extraction_runs.id"],
            name=op.f("fk_profile_facts_extraction_run_id_extraction_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_profile_facts_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_facts")),
    )
    op.create_index(
        "ix_profile_facts_cv_document_id", "profile_facts", ["cv_document_id"], unique=False
    )
    op.create_index(op.f("ix_profile_facts_owner_id"), "profile_facts", ["owner_id"], unique=False)
    op.create_index(
        "ix_profile_facts_owner_id_status_section",
        "profile_facts",
        ["owner_id", "status", "section"],
        unique=False,
    )
    op.create_table(
        "profile_fact_links",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("skill_fact_id", sa.UUID(), nullable=False),
        sa.Column("supporting_fact_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "skill_fact_id <> supporting_fact_id", name=op.f("ck_profile_fact_links_not_self")
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_profile_fact_links_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["skill_fact_id"],
            ["profile_facts.id"],
            name=op.f("fk_profile_fact_links_skill_fact_id_profile_facts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["supporting_fact_id"],
            ["profile_facts.id"],
            name=op.f("fk_profile_fact_links_supporting_fact_id_profile_facts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_fact_links")),
        sa.UniqueConstraint(
            "skill_fact_id",
            "supporting_fact_id",
            name=op.f("uq_profile_fact_links_skill_fact_id_supporting_fact_id"),
        ),
    )
    op.create_index(
        op.f("ix_profile_fact_links_owner_id"), "profile_fact_links", ["owner_id"], unique=False
    )
    op.create_index(
        "ix_profile_fact_links_supporting_fact_id",
        "profile_fact_links",
        ["supporting_fact_id"],
        unique=False,
    )
    op.execute(
        "INSERT INTO features (key, description, default_enabled) VALUES "
        "('cv_import', 'Upload a CV and extract a draft profile with AI.', true)"
    )


def downgrade() -> None:
    op.execute("DELETE FROM features WHERE key = 'cv_import'")
    op.drop_index("ix_profile_fact_links_supporting_fact_id", table_name="profile_fact_links")
    op.drop_index(op.f("ix_profile_fact_links_owner_id"), table_name="profile_fact_links")
    op.drop_table("profile_fact_links")
    op.drop_index("ix_profile_facts_owner_id_status_section", table_name="profile_facts")
    op.drop_index(op.f("ix_profile_facts_owner_id"), table_name="profile_facts")
    op.drop_index("ix_profile_facts_cv_document_id", table_name="profile_facts")
    op.drop_table("profile_facts")
    op.drop_index(
        "uq_extraction_runs_active_per_document",
        table_name="extraction_runs",
        postgresql_where="status IN ('queued', 'running')",
    )
    op.drop_index(op.f("ix_extraction_runs_owner_id"), table_name="extraction_runs")
    op.drop_index("ix_extraction_runs_cv_document_id_created_at", table_name="extraction_runs")
    op.drop_table("extraction_runs")
    op.drop_index(op.f("ix_profile_versions_owner_id"), table_name="profile_versions")
    op.drop_table("profile_versions")
    op.drop_index(op.f("ix_cv_documents_owner_id"), table_name="cv_documents")
    op.drop_table("cv_documents")
    op.drop_index(op.f("ix_ai_calls_owner_id"), table_name="ai_calls")
    op.drop_index("ix_ai_calls_created_at", table_name="ai_calls")
    op.drop_table("ai_calls")
