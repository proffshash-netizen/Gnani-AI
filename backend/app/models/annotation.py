"""
ORM models for Human Ground-Truth Word Boundary Annotations (Phase 4.9.10).

Provides durable persistence for human word annotations, multi-annotator sets,
review status workflows, and cascade deletion tied to Recordings.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.recording import MySQLUUID
from app.services.alignment.evaluation_schemas import AnnotationCertainty, TokenScriptCategory

if TYPE_CHECKING:
    from app.models.recording import Recording
    from app.models.transcription import Transcription


class AnnotationSetStatus(str, enum.Enum):
    """Workflow state of a human ground-truth annotation set."""
    DRAFT = "draft"                          # Work in progress by annotator
    SUBMITTED = "submitted"                  # Completed by annotator; submitted for peer/expert review
    UNDER_REVIEW = "under_review"            # Currently being reviewed
    APPROVED = "approved"                    # Approved as gold standard reference for alignment evaluation
    REJECTED = "rejected"                    # Rejected due to protocol violation or quality issues
    REVISION_REQUIRED = "revision_required"  # Needs revisions from annotator


class AnnotationSetRecord(Base):
    """
    ORM record representing a human ground-truth annotation dataset for a recording.
    Linked to recordings table with ON DELETE CASCADE.
    """
    __tablename__ = "annotation_sets"

    id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(), primary_key=True, default=uuid.uuid4
    )
    recording_id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(),
        ForeignKey("recordings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    transcription_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        MySQLUUID(),
        ForeignKey("transcriptions.id", ondelete="SET NULL"),
        nullable=True,
    )
    annotator_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(50), nullable=False, default="1.0.0")
    status: Mapped[AnnotationSetStatus] = mapped_column(
        Enum(
            AnnotationSetStatus,
            name="annotation_set_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=AnnotationSetStatus.DRAFT,
        index=True,
    )
    audio_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reviewer_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    reviewer_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    methodology_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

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

    # Relationships
    recording: Mapped["Recording"] = relationship(
        "Recording",
        back_populates="annotation_sets",
        lazy="selectin",
    )
    transcription: Mapped[Optional["Transcription"]] = relationship(
        "Transcription",
        lazy="selectin",
    )
    word_annotations: Mapped[List["WordAnnotationRecord"]] = relationship(
        "WordAnnotationRecord",
        back_populates="annotation_set",
        order_by="WordAnnotationRecord.token_index",
        lazy="selectin",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"<AnnotationSetRecord id={self.id} recording_id={self.recording_id} annotator={self.annotator_id} status={self.status}>"


class WordAnnotationRecord(Base):
    """
    ORM record for a single word's human-verified boundary and metadata.
    """
    __tablename__ = "word_annotations"

    id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(), primary_key=True, default=uuid.uuid4
    )
    annotation_set_id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(),
        ForeignKey("annotation_sets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_index: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    word: Mapped[str] = mapped_column(String(255), nullable=False)
    start_time_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    end_time_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    script_category: Mapped[TokenScriptCategory] = mapped_column(
        Enum(
            TokenScriptCategory,
            name="token_script_category",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=TokenScriptCategory.MIXED_OR_OTHER,
    )
    certainty: Mapped[AnnotationCertainty] = mapped_column(
        Enum(
            AnnotationCertainty,
            name="annotation_certainty",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=AnnotationCertainty.NOT_ANNOTATED,
    )
    is_overlapping: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    speaker_label: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Relationship back to parent set
    annotation_set: Mapped["AnnotationSetRecord"] = relationship(
        "AnnotationSetRecord",
        back_populates="word_annotations",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<WordAnnotationRecord id={self.id} token={self.token_index} word='{self.word}' bounds=({self.start_time_seconds}, {self.end_time_seconds})>"
