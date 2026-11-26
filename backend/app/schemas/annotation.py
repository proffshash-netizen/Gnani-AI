"""
Pydantic schemas for Human Annotation Workbench (Phase 4.9.10).
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field

from app.models.annotation import AnnotationSetStatus
from app.services.alignment.evaluation_schemas import AnnotationCertainty, TokenScriptCategory


class WordAnnotationCreate(BaseModel):
    token_index: int = Field(..., ge=0)
    word: str
    start_time_seconds: Optional[float] = Field(None, ge=0.0)
    end_time_seconds: Optional[float] = Field(None, ge=0.0)
    script_category: TokenScriptCategory = TokenScriptCategory.MIXED_OR_OTHER
    certainty: AnnotationCertainty = AnnotationCertainty.NOT_ANNOTATED
    is_overlapping: bool = False
    speaker_label: Optional[str] = None
    notes: Optional[str] = None


class WordAnnotationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    annotation_set_id: uuid.UUID
    token_index: int
    word: str
    start_time_seconds: Optional[float] = None
    end_time_seconds: Optional[float] = None
    script_category: TokenScriptCategory
    certainty: AnnotationCertainty
    is_overlapping: bool
    speaker_label: Optional[str] = None
    notes: Optional[str] = None


class AnnotationSetCreate(BaseModel):
    annotator_id: str = Field(..., min_length=1, max_length=100)
    version: str = "1.0.0"
    methodology_notes: Optional[str] = None
    word_annotations: List[WordAnnotationCreate] = Field(default_factory=list)


class AnnotationSetUpdate(BaseModel):
    version: Optional[str] = None
    methodology_notes: Optional[str] = None
    word_annotations: Optional[List[WordAnnotationCreate]] = None


class AnnotationReviewAction(BaseModel):
    reviewer_id: str = Field(..., min_length=1, max_length=100)
    action: AnnotationSetStatus = Field(
        ...,
        description="Target status: approved, rejected, or revision_required"
    )
    reviewer_notes: Optional[str] = None


class AnnotationSetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recording_id: uuid.UUID
    transcription_id: Optional[uuid.UUID] = None
    annotator_id: str
    version: str
    status: AnnotationSetStatus
    audio_sha256: str
    reviewer_id: Optional[str] = None
    reviewer_notes: Optional[str] = None
    methodology_notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    word_annotations: List[WordAnnotationRead] = Field(default_factory=list)
