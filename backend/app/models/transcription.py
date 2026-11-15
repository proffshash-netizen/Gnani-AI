"""
Transcription ORM model.

Stores the raw output received from the Gnani Prisma API for a Recording.
No transcription text is fabricated here — this model is only populated
when a real API response is received.
Compatible with MySQL 8.0 (CHAR(36) UUIDs, native JSON, UTC DateTime).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.database import Base
from app.models.recording import MySQLUUID


class Transcription(Base):
    __tablename__ = "transcriptions"

    id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(), primary_key=True, default=uuid.uuid4
    )
    recording_id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(),
        ForeignKey("recordings.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )

    # Raw transcript text as returned by the Gnani Prisma API.
    # Null until the API call succeeds.
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Full JSON payload from Gnani (speaker segments, confidence scores, etc.)
    # Stored verbatim — no interpretation at this stage.
    gnani_response: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Back-reference to the Recording
    recording: Mapped["Recording"] = relationship(  # noqa: F821
        "Recording", back_populates="transcription"
    )

    def __repr__(self) -> str:
        return f"<Transcription recording_id={self.recording_id}>"
