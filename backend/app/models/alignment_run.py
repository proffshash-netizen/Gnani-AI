"""
AlignmentRun ORM model (Phase 4.9.4).

Persists the execution status and diagnostic metadata of transcript-to-diarization alignment.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.mysql import JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.recording import MySQLUUID
from app.services.alignment.schemas import AlignmentStatus

if TYPE_CHECKING:
    from app.models.analysis_run import AnalysisRun


class AlignmentRun(Base):
    """
    Durable record of transcript-to-speaker alignment state.
    Captures whether token/turn-level alignment was available, ambiguous, or failed.
    """
    __tablename__ = "alignment_runs"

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
    status: Mapped[AlignmentStatus] = mapped_column(
        Enum(
            AlignmentStatus,
            name="alignment_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    aligned_token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unaligned_token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    overlap_token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    alignment_method: Mapped[str] = mapped_column(String(50), nullable=False, default="word_timestamp_overlap")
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
        back_populates="alignment_run",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<AlignmentRun id={self.id} status={self.status} aligned_tokens={self.aligned_token_count}>"
