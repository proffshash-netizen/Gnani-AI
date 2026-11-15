"""create_consents_table

Revision ID: 002_create_consents
Revises: 001_recordings_transcriptions
Create Date: 2026-11-14 18:44:00.000000

Adapted for MySQL 8.0 compatibility:
- Uses CHAR(36) for UUID columns.
- Uses native JSON type for additional_metadata.
- Uses standard sa.Enum for participant_consent_status without PostgreSQL-specific ENUM DDL.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "002_create_consents"
down_revision: Union[str, None] = "001_recordings_transcriptions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "consents",
        sa.Column("id", sa.CHAR(36), primary_key=True),
        sa.Column(
            "recording_id",
            sa.CHAR(36),
            sa.ForeignKey("recordings.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("uploader_confirmed", sa.Boolean, nullable=False, server_default=sa.text("1")),
        sa.Column(
            "participant_consent_status",
            sa.Enum(
                "sole_speaker",
                "participant_attested",
                "independently_verified",
                "pending",
                "other",
                name="participant_consent_status",
            ),
            nullable=False,
            server_default="participant_attested",
        ),
        sa.Column(
            "consent_timestamp",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "purpose",
            sa.String(255),
            nullable=False,
            server_default="Personal Voice-to-Action Safety Analysis",
        ),
        sa.Column(
            "consent_statement",
            sa.Text,
            nullable=False,
        ),
        sa.Column("consenting_party", sa.String(255), nullable=True),
        sa.Column("additional_metadata", sa.JSON, nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_consents_recording_id",
        "consents",
        ["recording_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_consents_recording_id", table_name="consents")
    op.drop_table("consents")
