"""Add accounts: users, sessions, emailed tokens, Google identities, features, rate limits.

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _owner(table: str) -> sa.Column[object]:
    return sa.Column(
        "owner_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE", name=f"fk_{table}_owner_id_users"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text()),
        sa.Column("email_verified_at", sa.DateTime(timezone=True)),
        sa.Column("role", sa.Text(), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
        sa.CheckConstraint("role IN ('user', 'admin')", name="ck_users_role_valid"),
    )

    op.create_table(
        "user_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _owner("user_sessions"),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("user_agent", sa.Text()),
        sa.Column("ip_address", sa.Text()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("token_hash", name="uq_user_sessions_token_hash"),
    )
    op.create_index("ix_user_sessions_owner_id", "user_sessions", ["owner_id"])

    op.create_table(
        "auth_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _owner("auth_tokens"),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        *_timestamps(),
        sa.UniqueConstraint("token_hash", name="uq_auth_tokens_token_hash"),
        sa.CheckConstraint(
            "purpose IN ('verify_email', 'reset_password')", name="ck_auth_tokens_purpose_valid"
        ),
    )
    op.create_index("ix_auth_tokens_owner_id", "auth_tokens", ["owner_id"])

    op.create_table(
        "oauth_identities",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _owner("oauth_identities"),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("provider", "subject", name="uq_oauth_identities_provider_subject"),
        sa.UniqueConstraint("owner_id", "provider", name="uq_oauth_identities_owner_id_provider"),
    )
    op.create_index("ix_oauth_identities_owner_id", "oauth_identities", ["owner_id"])

    features = op.create_table(
        "features",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("default_enabled", sa.Boolean(), nullable=False),
        *_timestamps(),
    )
    op.bulk_insert(
        features,
        [
            {
                "key": "data_export",
                "description": "Download all of your account data as JSON.",
                "default_enabled": True,
            }
        ],
    )

    op.create_table(
        "user_features",
        _owner("user_features"),
        sa.Column(
            "feature_key",
            sa.Text(),
            sa.ForeignKey(
                "features.key", ondelete="CASCADE", name="fk_user_features_feature_key_features"
            ),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("owner_id", "feature_key", name="pk_user_features"),
    )
    op.create_index("ix_user_features_owner_id", "user_features", ["owner_id"])

    op.create_table(
        "rate_limit_buckets",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("key", "window_start", name="pk_rate_limit_buckets"),
    )


def downgrade() -> None:
    op.drop_table("rate_limit_buckets")
    op.drop_index("ix_user_features_owner_id", table_name="user_features")
    op.drop_table("user_features")
    op.drop_table("features")
    op.drop_index("ix_oauth_identities_owner_id", table_name="oauth_identities")
    op.drop_table("oauth_identities")
    op.drop_index("ix_auth_tokens_owner_id", table_name="auth_tokens")
    op.drop_table("auth_tokens")
    op.drop_index("ix_user_sessions_owner_id", table_name="user_sessions")
    op.drop_table("user_sessions")
    op.drop_table("users")
