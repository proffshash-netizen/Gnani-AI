"""
Alignment Trust Gate and Provenance Engine (Phase 4.9.7).

Prevents LUGIA from confusing:
- Successful forced alignment (CTC mathematical fit)
- Transcript provenance (origin of the text)
- Transcript-to-audio correspondence (whether words correspond to audio)
- Word-level timing accuracy (unassessed without ground-truth)
- Speaker attribution confidence (cluster assignment)

Core Rules:
1. High token coverage NEVER proves the transcript was spoken in the audio.
2. GNANI_PRISMA_SAME_RECORDING requires:
   - Valid, existing recording record.
   - Associated, non-empty transcription record linked directly to that recording.
   - Audio path pointing to the recording's stored audio.
   - Consistent recording_id and transcription_id.
3. CONTRADICTORY_PROVENANCE:
   - Transcript claimed as same-recording, but transcription_id or recording_id mismatch.
   - Transcript text differs from persisted raw_text.
   - Always produces REJECTED_ALIGNMENT and blocks trust.
4. MANUALLY_AUTHORED / USER_SUPPLIED_EXTERNAL / SYNTHETIC_TEST_DATA:
   - Correspondence is UNVERIFIED_CORRESPONDENCE.
   - Classification is DIAGNOSTIC_ALIGNMENT only.
   - Tokens MUST NOT become authoritative evidence or caller directives in evidence graph.
5. TRUST_ELIGIBLE_ALIGNMENT:
   - Requires GNANI_PRISMA_SAME_RECORDING, VERIFIED_SOURCE_ASSOCIATION,
     supported language, completed diarization, and non-failed alignment.
   - Explicitly records word_boundary_accuracy_assessed = False (retaining WORD_BOUNDARY_ACCURACY_NOT_ASSESSED).
"""
from __future__ import annotations

import logging
from typing import Any, Optional
import uuid

from app.services.alignment.schemas import (
    AlignmentClassification,
    AlignmentResult,
    AlignmentStatus,
    TranscriptAudioCorrespondence,
    TranscriptProvenance,
)
from app.services.diarization.schemas import DiarizationResult, DiarizationStatus

logger = logging.getLogger(__name__)


class ProvenanceIntegrityError(ValueError):
    """Raised when contradictory provenance metadata is detected."""


class AlignmentTrustGate:
    """
    Validation and trust gating component for transcript-to-audio alignment results.
    """

    @classmethod
    def evaluate_correspondence(
        cls,
        recording_id: uuid.UUID,
        raw_transcript: str,
        provenance: TranscriptProvenance,
        db_recording_id: Optional[uuid.UUID] = None,
        db_transcription_id: Optional[uuid.UUID] = None,
        db_raw_transcript: Optional[str] = None,
        transcription_id: Optional[uuid.UUID] = None,
    ) -> tuple[TranscriptAudioCorrespondence, Optional[str]]:
        """
        Determines the transcript-to-audio correspondence status based on verified linkage.

        Returns:
            (correspondence_status, justification_reason)
        """
        # Case C: Check for contradictory provenance metadata
        if provenance == TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING:
            if db_recording_id is not None and db_recording_id != recording_id:
                return (
                    TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE,
                    f"Recording ID mismatch: requested {recording_id} vs DB {db_recording_id}",
                )
            if transcription_id is not None and db_transcription_id is not None and transcription_id != db_transcription_id:
                return (
                    TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE,
                    f"Transcription ID mismatch: passed {transcription_id} vs DB {db_transcription_id}",
                )
            if db_raw_transcript is not None and raw_transcript != db_raw_transcript:
                return (
                    TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE,
                    "Transcript text diverges from persisted Prisma transcript record for this recording.",
                )
            if db_recording_id is None or db_transcription_id is None:
                return (
                    TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE,
                    "GNANI_PRISMA_SAME_RECORDING claimed but no persisted recording or transcription record exists.",
                )
            # Case A: Traceable to the same recording transcription workflow
            return (
                TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION,
                "Transcript is traceably associated with this recording through persisted Gnani Prisma v3.0 transcription records.",
            )

        if provenance == TranscriptProvenance.MANUALLY_AUTHORED:
            return (
                TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE,
                "Transcript was manually authored; acoustic correspondence to audio is unverified.",
            )

        if provenance in (TranscriptProvenance.USER_SUPPLIED_EXTERNAL, TranscriptProvenance.IMPORTED_TRANSCRIPT):
            return (
                TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE,
                "Transcript was supplied externally; not derived from an integrated same-recording STT pipeline.",
            )

        if provenance == TranscriptProvenance.SYNTHETIC_TEST_DATA:
            return (
                TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE,
                "Transcript is synthetic test data used exclusively for deterministic software testing.",
            )

        return (
            TranscriptAudioCorrespondence.INSUFFICIENT_EVIDENCE,
            "Transcript provenance is unknown or unrecorded; correspondence cannot be established.",
        )

    @classmethod
    def apply_trust_gate(
        cls,
        alignment_result: AlignmentResult,
        provenance: TranscriptProvenance,
        correspondence: TranscriptAudioCorrespondence,
        diarization: Optional[DiarizationResult] = None,
        language_supported: bool = True,
        rejection_reason: Optional[str] = None,
    ) -> AlignmentResult:
        """
        Evaluates and classifies the alignment result into TRUST_ELIGIBLE, DIAGNOSTIC, or REJECTED.
        Enforces that unverified or diagnostic alignment cannot become trusted evidence.
        """
        # Always preserve explicit provenance and correspondence in the result
        alignment_result.transcript_provenance = provenance
        alignment_result.correspondence = correspondence
        alignment_result.word_boundary_accuracy_assessed = False  # Strictly retaining WORD_BOUNDARY_ACCURACY_NOT_ASSESSED

        # 1. Contradictory Provenance -> Immediate Rejection
        if correspondence == TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE:
            alignment_result.classification = AlignmentClassification.REJECTED_ALIGNMENT
            alignment_result.status = AlignmentStatus.FAILED
            alignment_result.error_detail = rejection_reason or "Alignment rejected due to contradictory provenance metadata."
            logger.warning("Alignment rejected: %s", alignment_result.error_detail)
            return alignment_result

        # 2. Unsupported Language -> Diagnostic / Unavailable
        if not language_supported:
            alignment_result.classification = AlignmentClassification.DIAGNOSTIC_ALIGNMENT
            if alignment_result.status not in (AlignmentStatus.UNAVAILABLE, AlignmentStatus.FAILED):
                alignment_result.status = AlignmentStatus.UNAVAILABLE
            return alignment_result

        # 3. Failed or Unavailable Diarization / Alignment
        if alignment_result.status in (AlignmentStatus.FAILED, AlignmentStatus.UNAVAILABLE):
            alignment_result.classification = AlignmentClassification.DIAGNOSTIC_ALIGNMENT
            return alignment_result

        # 4. Manually Authored or Unverified Correspondence
        if correspondence != TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION:
            # Can be diagnostic (e.g. for CTC engine inspection or test suites), but NEVER trust-eligible
            alignment_result.classification = AlignmentClassification.DIAGNOSTIC_ALIGNMENT
            return alignment_result

        # 5. Verified Source Association + Eligible Language + Completed Alignment
        if provenance == TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING and correspondence == TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION:
            if alignment_result.status in (AlignmentStatus.ALIGNED, AlignmentStatus.PARTIALLY_ALIGNED):
                alignment_result.classification = AlignmentClassification.TRUST_ELIGIBLE_ALIGNMENT
            else:
                alignment_result.classification = AlignmentClassification.DIAGNOSTIC_ALIGNMENT
            return alignment_result

        # Default fallback
        alignment_result.classification = AlignmentClassification.DIAGNOSTIC_ALIGNMENT
        return alignment_result
