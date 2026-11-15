"""create_consents_table

Revision ID: 002_create_consents
Revises: 001_recordings_transcriptions
Create Date: 2026-11-14 18:44:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "002_create_consents"
down_revision: Union[str, None] = "001_recordings_transcriptions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    participant_status = postgresql.ENUM(
        "sole_speaker",
        "participant_attested",
        "independently_verified",
        "pending",
        "other",
        name="participant_consent_status",
    )
    participant_status.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "consents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "recording_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("recordings.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("uploader_confirmed", sa.Boolean, nullable=False, server_default="true"),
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
            server_default=sa.text("now()"),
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
            server_default="The uploader declares that all recorded participants have consented to recording and analysis.",
        ),
        sa.Column("consenting_party", sa.String(255), nullable=True),
        sa.Column("additional_metadata", postgresql.JSON, nullable=True),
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
    op.create_index("ix_consents_recording_id", "consents", ["recording_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_consents_recording_id", table_name="consents")
    op.drop_table("consents")

    bind = op.get_bind()
    postgresql.ENUM(name="participant_consent_status").drop(bind, checkfirst=True)
