"""
Human Ground-Truth Word Boundary Annotation & Evaluation Schemas (Phase 4.9.9).

Defines:
- Strict versioned human ground-truth annotation format for genuine recordings.
- Token script classifications (ENGLISH_LATIN, TAMIL_ROMANIZED, TAMIL_UNICODE, NUMERIC, MIXED_OR_OTHER, UNINTELLIGIBLE).
- Human annotation certainty states (VERIFIED, UNCERTAIN, UNINTELLIGIBLE, NOT_ANNOTATED).
- Evaluation result models separating Alignment Coverage, Annotation Coverage, and Word Boundary Accuracy.
- Tolerance-based boundary error calculations (50ms, 100ms, 200ms, 500ms).
- Stratification across language/script categories.
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field, model_validator


class TokenScriptCategory(str, enum.Enum):
    """Linguistic and orthographic category of a transcript token."""
    ENGLISH_LATIN = "english_latin"
    TAMIL_ROMANIZED = "tamil_romanized"
    TAMIL_UNICODE = "tamil_unicode"
    NUMERIC = "numeric"
    MIXED_OR_OTHER = "mixed_or_other"
    UNINTELLIGIBLE = "unintelligible"


class AnnotationCertainty(str, enum.Enum):
    """Annotator certainty regarding boundary precision and speech clarity."""
    VERIFIED = "verified"                    # High certainty; clean acoustic onset/offset
    UNCERTAIN = "uncertain"                  # Boundaries ambiguous due to noise/coarticulation
    UNINTELLIGIBLE = "unintelligible"        # Speech unclear or undecipherable
    NOT_ANNOTATED = "not_annotated"          # Token has no human reference annotation


class WordBoundaryEvaluationStatus(str, enum.Enum):
    """Status of empirical word boundary accuracy assessment."""
    NOT_ASSESSED = "not_assessed"            # Verified reference annotations unavailable
    READY_FOR_EVALUATION = "ready_for_evaluation"
    EVALUATED = "evaluated"                  # Evaluated against verified human reference annotations
    INSUFFICIENT_REFERENCE_DATA = "insufficient_reference_data"
    FAILED = "failed"


class HumanWordAnnotation(BaseModel):
    """
    A single human-annotated word boundary in genuine speech.
    """
    model_config = ConfigDict(from_attributes=True)

    token_index: int = Field(..., ge=0)
    word: str
    start_time_seconds: Optional[float] = Field(None, ge=0.0)
    end_time_seconds: Optional[float] = Field(None, ge=0.0)
    script_category: TokenScriptCategory = TokenScriptCategory.MIXED_OR_OTHER
    certainty: AnnotationCertainty = AnnotationCertainty.NOT_ANNOTATED
    is_overlapping: bool = False
    speaker_label: Optional[str] = None
    notes: Optional[str] = None

    @model_validator(mode="after")
    def validate_bounds(self) -> HumanWordAnnotation:
        if self.start_time_seconds is not None and self.end_time_seconds is not None:
            if self.end_time_seconds <= self.start_time_seconds:
                raise ValueError(
                    f"Annotation for '{self.word}' has invalid bounds: start ({self.start_time_seconds}) must be < end ({self.end_time_seconds})"
                )
        return self


class HumanRecordingAnnotationSet(BaseModel):
    """
    Complete ground-truth annotation dataset for a genuine recording.
    """
    model_config = ConfigDict(from_attributes=True)

    annotation_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    recording_id: uuid.UUID
    audio_sha256: str
    reference_transcript_id: Optional[uuid.UUID] = None
    annotator_id: str
    annotation_version: str = "1.0.0"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    word_annotations: List[HumanWordAnnotation] = Field(default_factory=list)
    methodology_notes: Optional[str] = None


class TokenBoundaryError(BaseModel):
    """Per-token boundary accuracy comparison between CTC prediction and human reference."""
    model_config = ConfigDict(from_attributes=True)

    token_index: int
    word: str
    script_category: TokenScriptCategory
    certainty: AnnotationCertainty
    predicted_start: Optional[float] = None
    predicted_end: Optional[float] = None
    reference_start: Optional[float] = None
    reference_end: Optional[float] = None
    start_error_seconds: Optional[float] = None
    end_error_seconds: Optional[float] = None
    mean_boundary_error_seconds: Optional[float] = None
    max_boundary_error_seconds: Optional[float] = None
    duration_difference_seconds: Optional[float] = None
    is_eligible_for_accuracy: bool = False
    exclusion_reason: Optional[str] = None


class StratifiedAccuracyMetrics(BaseModel):
    """Aggregate accuracy metrics for a specific script/language category."""
    model_config = ConfigDict(from_attributes=True)

    category: TokenScriptCategory
    total_tokens: int = 0
    annotated_tokens: int = 0
    eligible_tokens: int = 0
    mean_absolute_start_error_ms: Optional[float] = None
    mean_absolute_end_error_ms: Optional[float] = None
    mean_absolute_boundary_error_ms: Optional[float] = None
    median_boundary_error_ms: Optional[float] = None
    p90_boundary_error_ms: Optional[float] = None
    max_boundary_error_ms: Optional[float] = None
    percentage_within_50ms: Optional[float] = None
    percentage_within_100ms: Optional[float] = None
    percentage_within_200ms: Optional[float] = None
    percentage_within_500ms: Optional[float] = None
    status: WordBoundaryEvaluationStatus = WordBoundaryEvaluationStatus.NOT_ASSESSED


class SpeakerAttributionEvaluation(BaseModel):
    """Evaluation of token-to-speaker assignment against human speaker reference."""
    model_config = ConfigDict(from_attributes=True)

    total_evaluated_tokens: int = 0
    correct_speaker_assignments: int = 0
    incorrect_speaker_assignments: int = 0
    unassigned_tokens: int = 0
    overlapping_tokens: int = 0
    unannotated_speaker_tokens: int = 0
    speaker_attribution_accuracy: Optional[float] = None
    notes: Optional[str] = None


class WordBoundaryEvaluationReport(BaseModel):
    """
    Comprehensive evaluation report comparing CTC model alignment against human ground truth.
    Separates alignment coverage, human annotation coverage, and boundary accuracy.
    """
    model_config = ConfigDict(from_attributes=True)

    evaluation_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    recording_id: uuid.UUID
    alignment_run_id: Optional[uuid.UUID] = None
    audio_sha256: str
    evaluation_status: WordBoundaryEvaluationStatus = WordBoundaryEvaluationStatus.NOT_ASSESSED
    status_reason: str = "Word-boundary accuracy: not assessed — verified reference annotations unavailable."
    evaluation_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    # Core separate metrics
    total_transcript_tokens: int = 0
    aligned_tokens_count: int = 0
    alignment_coverage_ratio: float = 0.0

    human_annotated_tokens_count: int = 0
    human_annotation_coverage_ratio: float = 0.0

    accuracy_eligible_tokens_count: int = 0
    unsupported_or_unalignable_tokens_count: int = 0

    # Aggregate boundary error metrics (milliseconds)
    mean_absolute_start_error_ms: Optional[float] = None
    mean_absolute_end_error_ms: Optional[float] = None
    mean_absolute_boundary_error_ms: Optional[float] = None
    median_boundary_error_ms: Optional[float] = None
    p90_boundary_error_ms: Optional[float] = None
    max_boundary_error_ms: Optional[float] = None

    # Tolerances
    percentage_within_50ms: Optional[float] = None
    percentage_within_100ms: Optional[float] = None
    percentage_within_200ms: Optional[float] = None
    percentage_within_500ms: Optional[float] = None

    # Stratified results by script/language
    stratified_metrics: Dict[str, StratifiedAccuracyMetrics] = Field(default_factory=dict)

    # Speaker evaluation
    speaker_evaluation: Optional[SpeakerAttributionEvaluation] = None

    # Per-token error breakdown
    token_errors: List[TokenBoundaryError] = Field(default_factory=list)
    unsupported_tokens: List[str] = Field(default_factory=list)
