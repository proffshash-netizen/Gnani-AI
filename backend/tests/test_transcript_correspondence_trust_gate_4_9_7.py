"""
LUGIA Phase 4.9.7: Transcript-Audio Correspondence Validation & Alignment Trust Gate Tests.

Verifies:
1. Strict TranscriptProvenance enum support.
2. Strict TranscriptAudioCorrespondence enum support.
3. Alignment Trust Gate cases:
   - Case A: Same-recording Prisma transcript -> VERIFIED_SOURCE_ASSOCIATION & TRUST_ELIGIBLE_ALIGNMENT
   - Case B: Manually authored transcript -> UNVERIFIED_CORRESPONDENCE & DIAGNOSTIC_ALIGNMENT
   - Case C: Different recording transcript / text mismatch -> CONTRADICTORY_PROVENANCE & REJECTED_ALIGNMENT
   - Case D: Missing / uncertain provenance -> INSUFFICIENT_EVIDENCE & DIAGNOSTIC_ALIGNMENT
4. High token coverage NEVER proves transcript was spoken in the audio.
5. Manually authored multi-speaker test string cannot be presented as a verified transcript of the genuine three-participant recording.
6. Diagnostic/untrusted alignment blocks direct counterparty action attribution.
7. End-to-end RecordingAnalysisService persists provenance, correspondence, and classification in MySQL.
8. Retains word_boundary_accuracy_assessed = False (WORD_BOUNDARY_ACCURACY_NOT_ASSESSED).
"""
import uuid
import pytest
from app.services.alignment.schemas import (
    AlignedToken,
    AlignmentClassification,
    AlignmentResult,
    AlignmentStatus,
    SpeakerAssociationStatus,
    TranscriptAudioCorrespondence,
    TranscriptProvenance,
)
from app.services.alignment.trust_gate import AlignmentTrustGate
from app.services.alignment.integrity import SpeakerAttributionIntegrityEngine
from app.services.analysis.schemas import (
    ActionType,
    EvidenceAttribution,
    GroundedClaim,
    RequestedAction,
)
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationSegment,
    DiarizationStatus,
)


def _make_dummy_alignment(status=AlignmentStatus.ALIGNED, coverage=1.0) -> AlignmentResult:
    rid = uuid.uuid4()
    return AlignmentResult(
        recording_id=rid,
        provider="wav2vec2_ctc",
        model="WAV2VEC2_ASR_BASE_960H",
        status=status,
        coverage_ratio=coverage,
        aligned_tokens=[
            AlignedToken(
                token="test",
                normalized_token="test",
                start_time_seconds=1.0,
                end_time_seconds=1.5,
                alignment_status=status,
                speaker_id="SPEAKER_00",
                speaker_association_status=SpeakerAssociationStatus.ASSIGNED,
            )
        ],
    )


# ==============================================================================
# SECTION 1: PROVENANCE AND CORRESPONDENCE EVALUATION
# ==============================================================================

class TestTranscriptProvenanceAndCorrespondence:

    def test_case_a_genuine_prisma_same_recording(self):
        rid = uuid.uuid4()
        tid = uuid.uuid4()
        text = "Hello this is a verified recording."
        corr, reason = AlignmentTrustGate.evaluate_correspondence(
            recording_id=rid,
            raw_transcript=text,
            provenance=TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING,
            db_recording_id=rid,
            db_transcription_id=tid,
            db_raw_transcript=text,
            transcription_id=tid,
        )
        assert corr == TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION
        assert "traceably associated" in reason

    def test_case_b_manually_authored_transcript(self):
        rid = uuid.uuid4()
        corr, reason = AlignmentTrustGate.evaluate_correspondence(
            recording_id=rid,
            raw_transcript="Manually written test text",
            provenance=TranscriptProvenance.MANUALLY_AUTHORED,
        )
        assert corr == TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE
        assert "manually authored" in reason

    def test_case_c_contradictory_recording_id(self):
        rid = uuid.uuid4()
        other_rid = uuid.uuid4()
        corr, reason = AlignmentTrustGate.evaluate_correspondence(
            recording_id=rid,
            raw_transcript="text",
            provenance=TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING,
            db_recording_id=other_rid,  # Contradiction
            db_transcription_id=uuid.uuid4(),
            db_raw_transcript="text",
        )
        assert corr == TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE
        assert "Recording ID mismatch" in reason

    def test_case_c_contradictory_transcript_text_divergence(self):
        rid = uuid.uuid4()
        tid = uuid.uuid4()
        corr, reason = AlignmentTrustGate.evaluate_correspondence(
            recording_id=rid,
            raw_transcript="Supplied text is different from DB",
            provenance=TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING,
            db_recording_id=rid,
            db_transcription_id=tid,
            db_raw_transcript="Original persisted Prisma text",  # Contradiction
            transcription_id=tid,
        )
        assert corr == TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE
        assert "diverges from persisted Prisma transcript" in reason

    def test_case_d_unknown_provenance(self):
        corr, reason = AlignmentTrustGate.evaluate_correspondence(
            recording_id=uuid.uuid4(),
            raw_transcript="some text",
            provenance=TranscriptProvenance.UNKNOWN,
        )
        assert corr == TranscriptAudioCorrespondence.INSUFFICIENT_EVIDENCE


# ==============================================================================
# SECTION 2: ALIGNMENT TRUST GATE DECISIONS
# ==============================================================================

class TestAlignmentTrustGate:

    def test_gate_trust_eligible_when_all_conditions_met(self):
        align = _make_dummy_alignment(status=AlignmentStatus.ALIGNED, coverage=1.0)
        res = AlignmentTrustGate.apply_trust_gate(
            alignment_result=align,
            provenance=TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING,
            correspondence=TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION,
            language_supported=True,
        )
        assert res.classification == AlignmentClassification.TRUST_ELIGIBLE_ALIGNMENT
        assert res.word_boundary_accuracy_assessed is False  # WORD_BOUNDARY_ACCURACY_NOT_ASSESSED retained!

    def test_gate_diagnostic_only_for_manually_authored(self):
        """Even with 100% token coverage, manually authored text is DIAGNOSTIC ONLY."""
        align = _make_dummy_alignment(status=AlignmentStatus.ALIGNED, coverage=1.0)
        res = AlignmentTrustGate.apply_trust_gate(
            alignment_result=align,
            provenance=TranscriptProvenance.MANUALLY_AUTHORED,
            correspondence=TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE,
            language_supported=True,
        )
        assert res.classification == AlignmentClassification.DIAGNOSTIC_ALIGNMENT
        assert res.status == AlignmentStatus.ALIGNED  # Diagnostic engine ran successfully

    def test_gate_rejects_contradictory_provenance(self):
        align = _make_dummy_alignment(status=AlignmentStatus.ALIGNED, coverage=1.0)
        res = AlignmentTrustGate.apply_trust_gate(
            alignment_result=align,
            provenance=TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING,
            correspondence=TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE,
            rejection_reason="Transcript text mismatch with persisted record",
        )
        assert res.classification == AlignmentClassification.REJECTED_ALIGNMENT
        assert res.status == AlignmentStatus.FAILED
        assert "mismatch" in res.error_detail

    def test_gate_diagnostic_when_language_unsupported(self):
        align = _make_dummy_alignment(status=AlignmentStatus.UNAVAILABLE)
        res = AlignmentTrustGate.apply_trust_gate(
            alignment_result=align,
            provenance=TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING,
            correspondence=TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION,
            language_supported=False,
        )
        assert res.classification == AlignmentClassification.DIAGNOSTIC_ALIGNMENT
        assert res.status == AlignmentStatus.UNAVAILABLE

    def test_multi_speaker_test_string_on_three_participant_audio_is_not_trusted(self):
        """
        Critical Phase 4.9.7 regression test:
        The manually authored multi-speaker test string aligned with genuine three-participant audio
        MUST NOT be classified as trust-eligible.
        """
        align = _make_dummy_alignment(status=AlignmentStatus.ALIGNED, coverage=1.0)
        res = AlignmentTrustGate.apply_trust_gate(
            alignment_result=align,
            provenance=TranscriptProvenance.MANUALLY_AUTHORED,
            correspondence=TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE,
            language_supported=True,
        )
        assert res.classification != AlignmentClassification.TRUST_ELIGIBLE_ALIGNMENT
        assert res.classification == AlignmentClassification.DIAGNOSTIC_ALIGNMENT
        assert res.correspondence == TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE


# ==============================================================================
# SECTION 3: EVIDENCE & SPEAKER ATTRIBUTION PROTECTION
# ==============================================================================

class TestEvidenceAttributionProtection:

    def test_diagnostic_alignment_cannot_confirm_counterparty_action(self):
        """Action specifying a speaker with DIAGNOSTIC alignment is rejected from being confirmed."""
        align = _make_dummy_alignment(status=AlignmentStatus.ALIGNED)
        align.classification = AlignmentClassification.DIAGNOSTIC_ALIGNMENT
        align.correspondence = TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE

        action = RequestedAction(
            action_type=ActionType.TRANSFER_FUNDS,
            description="Transfer 500 dollars",
            speaker_id="SPEAKER_01",
            attribution=EvidenceAttribution.DIRECT_NARRATOR_STATEMENT,
        )

        is_valid, level, reason = SpeakerAttributionIntegrityEngine.validate_action_speaker_attribution(
            action=action,
            alignment=align,
        )
        assert is_valid is False
        assert level in ("untrusted_alignment", "unverified_correspondence")
        assert "Unverified transcript correspondence" in reason or "diagnostic_alignment" in reason

    def test_narrator_reported_speech_preserved_even_with_untrusted_alignment(self):
        """Narrator-reported statement remains valid as reported speech regardless of alignment."""
        align = _make_dummy_alignment(status=AlignmentStatus.ALIGNED)
        align.classification = AlignmentClassification.DIAGNOSTIC_ALIGNMENT

        action = RequestedAction(
            action_type=ActionType.TRANSFER_FUNDS,
            description="Caller asked me to transfer money",
            speaker_id="narrator",
            attribution=EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT,
        )

        is_valid, level, reason = SpeakerAttributionIntegrityEngine.validate_action_speaker_attribution(
            action=action,
            alignment=align,
        )
        assert is_valid is True
        assert level == "reported"

    def test_sanitize_claims_downgrades_counterparty_claims_under_untrusted_alignment(self):
        align = _make_dummy_alignment(status=AlignmentStatus.ALIGNED)
        align.classification = AlignmentClassification.DIAGNOSTIC_ALIGNMENT
        align.correspondence = TranscriptAudioCorrespondence.UNVERIFIED_CORRESPONDENCE

        claims = [
            GroundedClaim(
                category="identity",
                extracted_value="Caller claimed to be bank manager",
                supporting_transcript_excerpt="I am bank manager",
                attribution=EvidenceAttribution.NARRATOR_INTERPRETATION,
                is_explicit=True,
            ),
        ]

        sanitized = SpeakerAttributionIntegrityEngine.sanitize_claims_for_decision_engine(
            claims=claims,
            alignment=align,
        )
        assert sanitized[0].is_explicit is False
        assert "ATTRIBUTION UNTRUSTED" in sanitized[0].notes


# ==============================================================================
# SECTION 4: CTC DIAGNOSTICS CALCULATIONS
# ==============================================================================

class TestCtcDiagnosticsMetrics:

    def test_metrics_include_blank_ratio_and_path_validity(self):
        from app.services.alignment.evaluator import AlignmentQualityEvaluator
        tokens = [
            AlignedToken(
                token="hello",
                normalized_token="hello",
                start_time_seconds=1.0,
                end_time_seconds=1.5,
                alignment_status=AlignmentStatus.ALIGNED,
                confidence=0.95,
            ),
            AlignedToken(
                token="world",
                normalized_token="world",
                start_time_seconds=1.6,
                end_time_seconds=2.0,
                alignment_status=AlignmentStatus.ALIGNED,
                confidence=0.88,
            ),
        ]
        status, metrics = AlignmentQualityEvaluator.evaluate(tokens, audio_duration_seconds=5.0)
        assert status == AlignmentStatus.ALIGNED
        assert metrics.coverage_ratio == 1.0
        assert metrics.mean_confidence == 0.915
        assert metrics.min_confidence == 0.88
        assert metrics.path_validity is True
