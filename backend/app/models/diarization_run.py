"""
DiarizationRun and DiarizationSegmentRecord ORM models (Phase 4.9.4).

Persists pyannote sidecar or fallback diarization execution metadata
and individual speaker segments with full temporal and attribution honesty.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.mysql import JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.recording import MySQLUUID
from app.services.diarization.schemas import DiarizationStatus, SpeakerAttributionStatus

if TYPE_CHECKING:
    from app.models.analysis_run import AnalysisRun


class DiarizationRun(Base):
    """
    Durable record of a diarization inference execution.
    """
    __tablename__ = "diarization_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(), primary_key=True, default=uuid.uuid4
    )
    analysis_run_id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(),
        ForeignKey("analysis_runs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[DiarizationStatus] = mapped_column(
        Enum(
            DiarizationStatus,
            name="diarization_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    speaker_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    has_overlap: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    execution_time_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    execution_device: Mapped[str | None] = mapped_column(String(50), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )

    # Relationships
    analysis_run: Mapped["AnalysisRun"] = relationship(
        "AnalysisRun",
        back_populates="diarization_run",
        lazy="selectin",
    )
    segments: Mapped[List["DiarizationSegmentRecord"]] = relationship(
        "DiarizationSegmentRecord",
        back_populates="diarization_run",
        order_by="DiarizationSegmentRecord.segment_index",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<DiarizationRun id={self.id} status={self.status} speakers={self.speaker_count}>"


class DiarizationSegmentRecord(Base):
    """
    A discrete speaker activity interval within a diarization run.
    Preserves exact acoustic timestamps, cluster labels, and overlap flags without flattening.
    """
    __tablename__ = "diarization_segments"

    id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(), primary_key=True, default=uuid.uuid4
    )
    diarization_run_id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(),
        ForeignKey("diarization_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_id: Mapped[str] = mapped_column(String(100), nullable=False)
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_overlapping: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attribution_status: Mapped[SpeakerAttributionStatus] = mapped_column(
        Enum(
            SpeakerAttributionStatus,
            name="speaker_attribution_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER,
    )

    # Relationship
    diarization_run: Mapped["DiarizationRun"] = relationship(
        "DiarizationRun",
        back_populates="segments",
        lazy="selectin",
    )

    __table_args__ = (
        UniqueConstraint("diarization_run_id", "segment_index", name="uq_run_segment_index"),
        CheckConstraint("start_time >= 0", name="chk_segment_start_positive"),
        CheckConstraint("end_time > start_time", name="chk_segment_end_greater_than_start"),
    )

    def __repr__(self) -> str:
        return f"<DiarizationSegment {self.speaker_id} [{self.start_time:.2f}-{self.end_time:.2f}]>"
