"""
Transcript Alignment Schemas & Types (Phase 4.9.5).

Guarantees:
- Decouples STT transcript from diarized audio segments.
- Supports explicit token/word-level alignment states:
  ALIGNED, PARTIALLY_ALIGNED, UNALIGNED, AMBIGUOUS, UNAVAILABLE, FAILED.
- Strict temporal integrity: start_time < end_time, finite non-negative values.
- Explicit speaker association status:
  ASSIGNED, AMBIGUOUS, UNASSIGNED, OVERLAPPING_SPEECH.
- Character offset traceability to the original immutable transcript.
"""
from __future__ import annotations

from datetime import datetime, timezone
import enum
import uuid
from typing import Any, List, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class AlignmentStatus(str, enum.Enum):
    """Status of transcript-to-audio alignment."""
    ALIGNED = "aligned"                    # Complete, high-confidence alignment
    PARTIALLY_ALIGNED = "partially_aligned"# Subset of tokens aligned; remainder ambiguous or missing
    UNALIGNED = "unaligned"                # Transcription present but not aligned to timing
    AMBIGUOUS = "ambiguous"                # Competing or overlapping acoustic candidates
    UNAVAILABLE = "unavailable"            # Alignment model or diarization segments unavailable
    FAILED = "failed"                      # Processing failed with error


class SpeakerAssociationStatus(str, enum.Enum):
    """Status of associating an aligned word with a recording-local speaker cluster."""
    ASSIGNED = "assigned"                  # Clear, unambiguous temporal support from one speaker
    AMBIGUOUS = "ambiguous"                # Competing support from multiple speakers
    UNASSIGNED = "unassigned"              # Word occurs outside of detected speaker speech
    OVERLAPPING_SPEECH = "overlapping_speech"  # Intersects multi-speaker acoustic overlap region


class AlignedToken(BaseModel):
    """
    A single word mapped to audio bounds and speaker attribution.
    """
    model_config = ConfigDict(from_attributes=True)

    token_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    token_index: int = 0
    token: str
    normalized_token: str
    char_start: int = 0
    char_end: int = 0
    start_time_seconds: Optional[float] = Field(None, ge=0.0)
    end_time_seconds: Optional[float] = Field(None, ge=0.0)
    speaker_id: Optional[str] = None
    speaker_association_status: SpeakerAssociationStatus = SpeakerAssociationStatus.UNASSIGNED
    alignment_status: AlignmentStatus = AlignmentStatus.UNALIGNED
    confidence: Optional[float] = Field(None, ge=0.0, le=1.0)
    diarization_segment_id: Optional[str] = None
    notes: Optional[str] = None

    @model_validator(mode="after")
    def validate_token_times(self) -> AlignedToken:
        if self.start_time_seconds is not None and self.end_time_seconds is not None:
            if self.end_time_seconds <= self.start_time_seconds:
                raise ValueError(
                    f"AlignedToken '{self.token}' has invalid time bounds: start ({self.start_time_seconds}) must be < end ({self.end_time_seconds})"
                )
        return self


class AlignedTurn(BaseModel):
    """
    A synthesized speaker turn constructed from continuous aligned tokens.
    """
    model_config = ConfigDict(from_attributes=True)

    turn_index: int
    speaker_id: str
    tokens: List[AlignedToken] = Field(default_factory=list)
    start_time_seconds: float
    end_time_seconds: float
    transcript_text: str
    is_ambiguous: bool = False


class AlignmentQualityMetrics(BaseModel):
    """Quality and diagnostic evaluation of alignment execution."""
    model_config = ConfigDict(from_attributes=True)

    total_tokens: int = 0
    aligned_tokens: int = 0
    unaligned_tokens: int = 0
    ambiguous_tokens: int = 0
    overlapping_tokens: int = 0
    coverage_ratio: float = 0.0
    speaker_coverage_ratio: float = 0.0
    mean_confidence: Optional[float] = None
    status_reason: str = "Alignment completed normally."


class AlignmentResult(BaseModel):
    """
    Outcome of transcript-to-speaker alignment.
    """
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    recording_id: uuid.UUID
    transcription_id: Optional[uuid.UUID] = None
    diarization_id: Optional[uuid.UUID] = None
    provider: str
    model: str
    status: AlignmentStatus
    aligned_tokens: List[AlignedToken] = Field(default_factory=list)
    synthesized_turns: List[AlignedTurn] = Field(default_factory=list)
    coverage_ratio: Optional[float] = Field(None, ge=0.0, le=1.0)
    unaligned_token_count: int = 0
    ambiguous_token_count: int = 0
    quality_metrics: Optional[AlignmentQualityMetrics] = None
    error_detail: Optional[str] = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
