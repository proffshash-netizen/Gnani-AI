"""
Speaker Attribution Integrity Engine (Phase 4.8).

Validates the chain of evidence supporting any speaker-attributed statement:
1. Recording presence and consent status.
2. Transcription provenance.
3. Diarization segment validity.
4. Alignment status.
5. Epistemic attribution preservation (direct statement vs reported speech).
6. Prevents treating ambiguous speaker assignments as confirmed directives.
"""
from __future__ import annotations

from typing import List, Optional
import uuid

from app.services.alignment.schemas import (
    AlignmentClassification,
    AlignmentResult,
    AlignmentStatus,
    TranscriptAudioCorrespondence,
)
from app.services.analysis.schemas import (
    ActionType,
    DecisionCategory,
    EvidenceAttribution,
    GroundedClaim,
    RequestedAction,
)
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationStatus,
    SpeakerAttributionStatus,
)


class AttributionIntegrityError(Exception):
    """Raised when attribution constraints are breached."""


class SpeakerAttributionIntegrityEngine:
    """
    Enforces provenance and attribution constraints across diarization and alignment (Phase 4.9.7).
    """

    @classmethod
    def validate_action_speaker_attribution(
        cls,
        action: RequestedAction,
        alignment: Optional[AlignmentResult] = None,
        diarization: Optional[DiarizationResult] = None,
    ) -> tuple[bool, str, Optional[str]]:
        """
        Validates whether an action's speaker attribution is epistemically sound.

        Returns:
            is_valid (bool): True if attribution is legitimate.
            integrity_level (str): e.g., 'confirmed', 'reported', 'ambiguous', 'unaligned', 'untrusted_alignment'.
            rejection_reason (Optional[str]): Explanation if invalid.
        """
        # Rule 1: Narrator-reported third party statements must not be claimed as direct speaker instructions
        if action.attribution == EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT:
            return True, "reported", None

        # Rule 2: If alignment is ambiguous, action CANNOT be treated as a confirmed direct speaker directive
        if alignment and alignment.status == AlignmentStatus.AMBIGUOUS:
            return (
                False,
                "ambiguous",
                "Action attribution is ambiguous because multiple acoustic speakers overlap without forced-alignment resolution.",
            )

        # Rule 1b (Phase 4.9.7 Trust Gate): If alignment is DIAGNOSTIC or REJECTED, or correspondence unverified,
        # it CANNOT confirm direct speaker directives or action requests!
        if alignment:
            if alignment.classification in (AlignmentClassification.DIAGNOSTIC_ALIGNMENT, AlignmentClassification.REJECTED_ALIGNMENT):
                if action.speaker_id and action.speaker_id != "narrator":
                    return (
                        False,
                        "untrusted_alignment",
                        f"Action specifies speaker '{action.speaker_id}', but transcript alignment is classified as {alignment.classification.value}. Unverified transcript correspondence cannot establish speaker actions.",
                    )
            if alignment.correspondence != TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION:
                if action.speaker_id and action.speaker_id != "narrator":
                    return (
                        False,
                        "unverified_correspondence",
                        f"Action specifies speaker '{action.speaker_id}', but transcript-to-audio correspondence is {alignment.correspondence.value}. Spoken directives cannot be confirmed from unverified transcripts.",
                    )

        # Rule 3: If alignment is unaligned or unavailable, direct speaker instructions cannot be confirmed
        if alignment and alignment.status in (AlignmentStatus.UNALIGNED, AlignmentStatus.UNAVAILABLE):
            if action.speaker_id and action.speaker_id != "narrator":
                return (
                    False,
                    "unaligned",
                    f"Action specifies speaker '{action.speaker_id}', but transcript is completely unaligned with diarization timing.",
                )

        # Rule 4: If diarization failed, provider-local speaker clusters cannot be authenticated
        if diarization and diarization.status == DiarizationStatus.FAILED:
            return (
                False,
                "failed_diarization",
                "Acoustic speaker diarization failed; speaker turn boundaries cannot be verified.",
            )

        return True, "confirmed", None

    @classmethod
    def sanitize_claims_for_decision_engine(
        cls,
        claims: List[GroundedClaim],
        alignment: Optional[AlignmentResult] = None,
        diarization: Optional[DiarizationResult] = None,
    ) -> List[GroundedClaim]:
        """
        Ensures claims do not overstate speaker certainty when alignment is ambiguous or unaligned.
        """
        sanitized = []
        for c in claims:
            # If alignment is ambiguous or unverified/diagnostic, claim cannot be marked an explicit counterparty direct directive
            if alignment and (
                alignment.status == AlignmentStatus.AMBIGUOUS
                or alignment.classification in (AlignmentClassification.DIAGNOSTIC_ALIGNMENT, AlignmentClassification.REJECTED_ALIGNMENT)
                or alignment.correspondence != TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION
            ):
                if c.attribution == EvidenceAttribution.DIRECT_NARRATOR_STATEMENT:
                    # Narrator speaking directly is preserved
                    sanitized.append(c)
                else:
                    # Downgrade or annotate unverified/ambiguous speaker claim
                    c_copy = c.model_copy()
                    reason = "Unverified transcript correspondence" if alignment.correspondence != TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION else "Unaligned/ambiguous multi-speaker audio"
                    c_copy.notes = (c_copy.notes or "") + f" [ATTRIBUTION UNTRUSTED: {reason}]"
                    c_copy.is_explicit = False
                    sanitized.append(c_copy)
            else:
                sanitized.append(c)
        return sanitized
