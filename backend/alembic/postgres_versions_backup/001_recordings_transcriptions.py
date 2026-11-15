"""create_recordings_and_transcriptions

Revision ID: 001_recordings_transcriptions
Revises: 
Create Date: 2026-11-14 10:10:53.000000

"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "001_recordings_transcriptions"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── recording_status enum ─────────────────────────────────────────────────
    recording_status = postgresql.ENUM(
        "pending",
        "transcribing",
        "transcribed",
        "analysing",
        "complete",
        "failed",
        name="recording_status",
    )
    recording_status.create(op.get_bind(), checkfirst=True)

    # ── recordings table ──────────────────────────────────────────────────────
    op.create_table(
        "recordings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("original_filename", sa.String(255), nullable=False),
        sa.Column("stored_path", sa.Text, nullable=False),
        sa.Column("mime_type", sa.String(100), nullable=False),
        sa.Column("file_size_bytes", sa.Integer, nullable=False),
        sa.Column("consent_given", sa.Boolean, nullable=False, server_default="false"),
        sa.Column(
            "status",
            sa.Enum(
                "pending", "transcribing", "transcribed",
                "analysing", "complete", "failed",
                name="recording_status",
            ),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("error_detail", sa.Text, nullable=True),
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
    )

    # ── transcriptions table ──────────────────────────────────────────────────
    op.create_table(
        "transcriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "recording_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("recordings.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("raw_text", sa.Text, nullable=True),
        sa.Column("gnani_response", postgresql.JSON, nullable=True),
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
    )
    op.create_index(
        "ix_transcriptions_recording_id", "transcriptions", ["recording_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_transcriptions_recording_id", table_name="transcriptions")
    op.drop_table("transcriptions")
    op.drop_table("recordings")

    bind = op.get_bind()
    postgresql.ENUM(name="recording_status").drop(bind, checkfirst=True)

