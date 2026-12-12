"""
Models package initialization.
"""
from app.models.consent import (
    Consent,
    ParticipantConsentStatus,
    PROCESSING_ELIGIBLE_CONSENT_STATUSES,
)
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription
from app.models.analysis_run import AnalysisRun, AnalysisRunStatus
from app.models.diarization_run import DiarizationRun, DiarizationSegmentRecord
from app.models.alignment_run import AlignmentRun
from app.models.evidence import EvidenceNodeRecord, EvidenceEdgeRecord
from app.models.annotation import AnnotationSetRecord, WordAnnotationRecord, AnnotationSetStatus
from app.models.user import User, UserRole, UserSession

__all__ = [
    "Consent",
    "ParticipantConsentStatus",
    "PROCESSING_ELIGIBLE_CONSENT_STATUSES",
    "Recording",
    "RecordingStatus",
    "Transcription",
    "AnalysisRun",
    "AnalysisRunStatus",
    "DiarizationRun",
    "DiarizationSegmentRecord",
    "AlignmentRun",
    "EvidenceNodeRecord",
    "EvidenceEdgeRecord",
    "AnnotationSetRecord",
    "WordAnnotationRecord",
    "AnnotationSetStatus",
    "User",
    "UserRole",
    "UserSession",
]
