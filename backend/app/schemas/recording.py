"""
Pydantic schemas for Consent, Recording, Transcription, and Analysis API payloads.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.consent import ParticipantConsentStatus
from app.models.recording import RecordingStatus
from app.services.analysis.schemas import (
    AnalysisResult,
    DecisionCategory,
    PolicyViolation,
    RequestedAction,
)


class ConsentRead(BaseModel):
    """Detailed consent information associated with a recording."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recording_id: uuid.UUID
    uploader_confirmed: bool
    participant_consent_status: ParticipantConsentStatus
    is_eligible_for_analysis: bool
    consent_timestamp: datetime
    purpose: str
    consent_statement: str
    consenting_party: str | None = None
    additional_metadata: dict[str, Any] | None = None


class TranscriptionRead(BaseModel):
    """Transcription details returned in API responses."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    raw_text: str | None
    created_at: datetime
    updated_at: datetime


class AnalysisRead(BaseModel):
    """Summary of contextual safety analysis."""
    model_config = ConfigDict(from_attributes=True)

    decision: DecisionCategory
    primary_reason: str
    detailed_justifications: List[str] = Field(default_factory=list)
    policy_violations: List[PolicyViolation] = Field(default_factory=list)
    missing_evidence_items: List[str] = Field(default_factory=list)
    contradictions: List[str] = Field(default_factory=list)
    action_summaries: List[RequestedAction] = Field(default_factory=list)
    model_provider_used: str
    evaluated_at: datetime


class RecordingRead(BaseModel):
    """Full recording metadata returned in API responses."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    original_filename: str
    mime_type: str
    file_size_bytes: int
    consent_given: bool
    status: RecordingStatus
    error_detail: str | None
    created_at: datetime
    updated_at: datetime
    consent: ConsentRead | None = None
    transcription: TranscriptionRead | None = None
    analysis: Optional[AnalysisRead] = None


class RecordingUploadResponse(BaseModel):
    """Response returned immediately after a successful consented upload."""
    id: uuid.UUID
    status: RecordingStatus
    consent_id: uuid.UUID
    participant_consent_status: ParticipantConsentStatus
    is_eligible_for_analysis: bool
    message: str = Field(
        default="Consented recording validated and stored securely."
    )


class IntegratedAnalysisResponse(BaseModel):
    """
    Unified analysis result returned by the central analysis workflow (Phase 4.9.3).
    Includes safety decision, transcription, speaker diarization, and alignment.
    Inherits all core fields from AnalysisResult for backwards compatibility.
    """
    model_config = ConfigDict(from_attributes=True)

    recording_id: uuid.UUID
    decision: DecisionCategory
    primary_reason: str
    detailed_justifications: List[str] = Field(default_factory=list)
    policy_violations: List[PolicyViolation] = Field(default_factory=list)
    missing_evidence_items: List[str] = Field(default_factory=list)
    contradictions: List[str] = Field(default_factory=list)
    action_summaries: List[RequestedAction] = Field(default_factory=list)
    evidence_nodes: List[Any] = Field(default_factory=list)
    evidence_edges: List[Any] = Field(default_factory=list)
    evaluated_at: datetime
    model_provider_used: str

    # Integrated Subsystem Outputs
    analysis_run_id: Optional[uuid.UUID] = None
    transcription: Optional[dict[str, Any]] = None
    diarization: Optional[dict[str, Any]] = None
    alignment: Optional[dict[str, Any]] = None


class AnalysisRunSummaryRead(BaseModel):
    """Compact summary of a historical analysis run."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recording_id: uuid.UUID
    status: str
    idempotency_key: Optional[str] = None
    decision: Optional[DecisionCategory] = None
    explanation: Optional[str] = None
    duration_ms: Optional[int] = None
    created_at: datetime
    completed_at: Optional[datetime] = None


class DiarizationSegmentRead(BaseModel):
    """Speaker activity segment read schema."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    segment_index: int
    speaker_id: str
    start_time: float
    end_time: float
    confidence: Optional[float] = None
    is_overlapping: bool
    attribution_status: str


class DiarizationRunDetailRead(BaseModel):
    """Detailed diarization run response with segments."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    analysis_run_id: uuid.UUID
    provider: str
    status: str
    speaker_count: int
    has_overlap: bool
    execution_time_ms: Optional[int] = None
    model_version: Optional[str] = None
    error_detail: Optional[str] = None
    created_at: datetime
    segments: List[DiarizationSegmentRead] = Field(default_factory=list)


class AlignmentRunDetailRead(BaseModel):
    """Detailed alignment run response with trust gate metadata (Phase 4.9.7)."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    analysis_run_id: uuid.UUID
    status: str
    transcript_provenance: str
    correspondence: str
    classification: str
    word_boundary_accuracy_assessed: bool
    aligned_token_count: int
    unaligned_token_count: int
    overlap_token_count: int
    alignment_method: str
    error_detail: Optional[str] = None
    created_at: datetime


class WordBoundaryEvaluationDetailRead(BaseModel):
    """Read-only schema for empirical word-boundary evaluation report (Phase 4.9.9)."""
    model_config = ConfigDict(from_attributes=True)

    recording_id: uuid.UUID
    analysis_run_id: uuid.UUID
    audio_sha256: str
    evaluation_status: str
    status_reason: str
    alignment_coverage_ratio: float
    human_annotation_coverage_ratio: float
    total_transcript_tokens: int
    aligned_tokens_count: int
    human_annotated_tokens_count: int
    accuracy_eligible_tokens_count: int
    unsupported_or_unalignable_tokens_count: int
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
    unsupported_tokens: List[str] = Field(default_factory=list)
    stratified_metrics: dict[str, Any] = Field(default_factory=dict)
    speaker_evaluation: Optional[dict[str, Any]] = None


class EvidenceNodeRead(BaseModel):
    """Evidence node schema."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    node_key: str
    node_type: str
    label: str
    description: Optional[str] = None
    attribution: str
    confidence: float
    extra_properties: Optional[dict[str, Any]] = None


class EvidenceEdgeRead(BaseModel):
    """Evidence edge schema."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_key: str
    target_key: str
    relation_type: str
    weight: float
    rationale: Optional[str] = None


class EvidenceGraphDetailRead(BaseModel):
    """Evidence graph response containing provenance nodes and edges."""
    analysis_run_id: uuid.UUID
    nodes: List[EvidenceNodeRead] = Field(default_factory=list)
    edges: List[EvidenceEdgeRead] = Field(default_factory=list)


