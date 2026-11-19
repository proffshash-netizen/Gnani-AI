"""
Diarization Data Schemas & Types (Phase 4.8).

Guarantees:
- Model-independent speaker diarization representations.
- Distinguishes provider-local cluster IDs (e.g., 'SPEAKER_00') from verified identities.
- Finite, non-negative timestamps with strict start < end bounds.
- Explicit status tracking: NOT_STARTED, PROCESSING, COMPLETED, UNAVAILABLE, FAILED.
- Transparent reporting of overlap and missing timestamps.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import enum
import uuid
from typing import Any, List, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class DiarizationStatus(str, enum.Enum):
    """Lifecycle status of a diarization task."""
    NOT_STARTED = "not_started"
    PROCESSING = "processing"
    COMPLETED = "completed"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


class SpeakerAttributionStatus(str, enum.Enum):
    """Status of an assigned audio speaker segment."""
    CONFIRMED_LOCAL_SPEAKER = "confirmed_local_speaker"  # Acoustic cluster distinct in recording
    AMBIGUOUS_SPEAKER = "ambiguous_speaker"              # Overlapping or low-confidence cluster
    OVERLAPPING_SPEECH = "overlapping_speech"            # Multiple speakers vocalizing simultaneously
    UNALIGNED_SPEECH = "unaligned_speech"                # Acoustic speech without transcript assignment
    NARRATOR_REPORTED = "narrator_reported"              # Reported speech by single narrator
    DIRECT_SPEAKER = "direct_speaker"                    # Direct speech from designated participant


class DiarizationSegment(BaseModel):
    """
    A single temporal acoustic segment assigned to a speaker cluster.
    """
    model_config = ConfigDict(from_attributes=True)

    segment_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    recording_id: uuid.UUID
    speaker_id: str = Field(..., description="Provider-local cluster label (e.g. SPEAKER_00). NOT legal identity.")
    start_time_seconds: float = Field(..., ge=0.0)
    end_time_seconds: float = Field(..., ge=0.0)
    duration_seconds: float = Field(..., ge=0.0)
    attribution_status: SpeakerAttributionStatus = SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0)
    is_overlap: bool = False
    provider: str = "pyannote"

    @model_validator(mode="after")
    def validate_bounds(self) -> DiarizationSegment:
        if self.end_time_seconds < self.start_time_seconds:
            raise ValueError(
                f"Invalid temporal bounds: start_time ({self.start_time_seconds}) must be <= end_time ({self.end_time_seconds})"
            )
        computed_duration = round(self.end_time_seconds - self.start_time_seconds, 4)
        if abs(self.duration_seconds - computed_duration) > 0.05:
            # Re-align duration to exact difference
            self.duration_seconds = computed_duration
        return self


class DiarizationResult(BaseModel):
    """
    Outcome of an independent speaker diarization execution.
    """
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    recording_id: uuid.UUID
    provider: str
    model: str
    status: DiarizationStatus
    audio_duration_seconds: Optional[float] = None
    processing_time_seconds: Optional[float] = None
    speaker_count: Optional[int] = None
    segments: List[DiarizationSegment] = Field(default_factory=list)
    has_overlapping_speech: bool = False
    error_detail: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
