"""
AnalysisRun ORM model (Phase 4.9.4).

Represents a durable record of an automated or requested recording-analysis execution.
Survives application restarts, links to diarization/alignment/evidence records,
and enforces database-backed idempotency.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.mysql import JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.recording import MySQLUUID
from app.services.analysis.schemas import DecisionCategory

if TYPE_CHECKING:
    from app.models.recording import Recording
    from app.models.diarization_run import DiarizationRun
    from app.models.alignment_run import AlignmentRun
    from app.models.evidence import EvidenceNodeRecord, EvidenceEdgeRecord


class AnalysisRunStatus(str, enum.Enum):
    """Lifecycle status of an analysis run."""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class AnalysisRun(Base):
    """
    Durable execution run of the LUGIA conversation analysis engine.
    """
    __tablename__ = "analysis_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(), primary_key=True, default=uuid.uuid4
    )
    recording_id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(),
        ForeignKey("recordings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[AnalysisRunStatus] = mapped_column(
        Enum(
            AnalysisRunStatus,
            name="analysis_run_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=AnalysisRunStatus.PENDING,
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        unique=True,
        index=True,
    )
    decision: Mapped[DecisionCategory | None] = mapped_column(
        Enum(
            DecisionCategory,
            name="decision_category",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=True,
    )
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    # Execution metadata & timings
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    # Store complete analysis result JSON snapshot for instant exact reconstruction
    result_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationships
    recording: Mapped["Recording"] = relationship(
        "Recording",
        back_populates="analysis_runs",
        lazy="selectin",
    )
    diarization_run: Mapped["DiarizationRun | None"] = relationship(
        "DiarizationRun",
        back_populates="analysis_run",
        uselist=False,
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    alignment_run: Mapped["AlignmentRun | None"] = relationship(
        "AlignmentRun",
        back_populates="analysis_run",
        uselist=False,
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    evidence_nodes: Mapped[List["EvidenceNodeRecord"]] = relationship(
        "EvidenceNodeRecord",
        back_populates="analysis_run",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    evidence_edges: Mapped[List["EvidenceEdgeRecord"]] = relationship(
        "EvidenceEdgeRecord",
        back_populates="analysis_run",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<AnalysisRun id={self.id} recording_id={self.recording_id} status={self.status} decision={self.decision}>"
