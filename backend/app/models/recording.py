"""
Recording ORM model.

Represents a single audio file submitted by a user for safety analysis.
No audio content is stored in the database — only file metadata and status.
Compatible with MySQL 8.0 (CHAR(36) UUIDs, standard Enum/String, UTC DateTime).
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Enum, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import CHAR, TypeDecorator

from app.database import Base

if TYPE_CHECKING:
    from app.models.consent import Consent
    from app.models.transcription import Transcription
    from app.models.analysis_run import AnalysisRun
    from app.models.annotation import AnnotationSetRecord


class MySQLUUID(TypeDecorator):
    """
    Platform-independent UUID type compatible with MySQL (stores as CHAR(36)).
    Converts Python uuid.UUID <-> database string.
    """
    impl = CHAR(36)
    cache_ok = True

    def process_bind_param(self, value: object, dialect: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, uuid.UUID):
            return str(value)
        return str(uuid.UUID(str(value)))

    def process_result_value(self, value: object, dialect: object) -> uuid.UUID | None:
        if value is None:
            return None
        if isinstance(value, uuid.UUID):
            return value
        return uuid.UUID(str(value))


class RecordingStatus(str, enum.Enum):
    """Lifecycle state of a submitted recording."""
    PENDING = "pending"               # File received, not yet processed
    TRANSCRIBING = "transcribing"     # Sent to transcription API; awaiting result
    TRANSCRIBED = "transcribed"       # Transcription received successfully
    ANALYSING = "analysing"           # Safety analysis in progress
    COMPLETE = "complete"             # Analysis finished
    FAILED = "failed"                 # Processing failed; see error_detail


class Recording(Base):
    __tablename__ = "recordings"

    id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(), primary_key=True, default=uuid.uuid4
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    # Consent summary flag on recording
    consent_given: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    status: Mapped[RecordingStatus] = mapped_column(
        Enum(
            RecordingStatus,
            name="recording_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=RecordingStatus.PENDING,
    )
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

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

    # Relationship to detailed Consent entity.
    # passive_deletes=True lets the DB-level ON DELETE CASCADE handle child rows
    # without SQLAlchemy nulling out FKs first (which would violate NOT NULL).
    consent: Mapped["Consent | None"] = relationship(
        "Consent",
        back_populates="recording",
        uselist=False,
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    # Relationship — populated once transcription is complete.
    # passive_deletes=True required for the same reason as consent above.
    transcription: Mapped["Transcription | None"] = relationship(
        "Transcription",
        back_populates="recording",
        uselist=False,
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    # Relationships to persistent analysis runs
    analysis_runs: Mapped[list["AnalysisRun"]] = relationship(
        "AnalysisRun",
        back_populates="recording",
        order_by="desc(AnalysisRun.created_at)",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    # Relationships to persistent ground-truth annotation sets (Phase 4.9.10)
    annotation_sets: Mapped[list["AnnotationSetRecord"]] = relationship(
        "AnnotationSetRecord",
        back_populates="recording",
        order_by="desc(AnnotationSetRecord.created_at)",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<Recording id={self.id} status={self.status}>"
