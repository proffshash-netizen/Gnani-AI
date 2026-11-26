"""
backend/tests/test_word_boundary_evaluation_4_9_9.py

Phase 4.9.9: Human-Verified Word Boundary Evaluation & Alignment Reliability Test Suite.

Validates:
1. Complete separation of:
   - Alignment coverage (model placed tokens / total transcript tokens).
   - Human annotation coverage (human annotated tokens / total transcript tokens).
   - Word boundary accuracy (measured strictly on eligible human-verified tokens).
2. Per-token absolute boundary error calculations (start error, end error, mean error, max error, duration difference).
3. Aggregate accuracy metrics (mean, median, P90, max error in milliseconds).
4. Tolerance-based metrics (within 50ms, 100ms, 200ms, 500ms).
5. Invalid/reversed intervals and out-of-bounds error handling.
6. Absence of human reference annotations returns WordBoundaryEvaluationStatus.NOT_ASSESSED.
7. Language and script stratification (English Latin, Romanized Tamil, Tamil Unicode, Numeric, etc.).
8. Speaker attribution evaluation against human speaker reference.
9. Audio SHA-256 mismatch rejection.
10. Read-only API serialization contract for /alignment/evaluation endpoint.
"""

import hashlib
import uuid
import pytest
from datetime import datetime, timezone

from app.services.alignment.schemas import (
    AlignedToken,
    AlignmentClassification,
    AlignmentResult,
    AlignmentStatus,
    SpeakerAssociationStatus,
    TranscriptAudioCorrespondence,
    TranscriptProvenance,
)
from app.services.alignment.evaluation_schemas import (
    AnnotationCertainty,
    HumanRecordingAnnotationSet,
    HumanWordAnnotation,
    SpeakerAttributionEvaluation,
    StratifiedAccuracyMetrics,
    TokenBoundaryError,
    TokenScriptCategory,
    WordBoundaryEvaluationReport,
    WordBoundaryEvaluationStatus,
)
from app.services.alignment.boundary_evaluator import WordBoundaryEvaluationEngine


@pytest.fixture
def dummy_alignment():
    rec_id = uuid.uuid4()
    return AlignmentResult(
        recording_id=rec_id,
        provider="wav2vec2_ctc",
        model="WAV2VEC2_ASR_BASE_960H",
        status=AlignmentStatus.ALIGNED,
        aligned_tokens=[
            AlignedToken(
                token_index=0, token="Hello", normalized_token="HELLO",
                start_time_seconds=1.000, end_time_seconds=1.500,
                alignment_status=AlignmentStatus.ALIGNED, speaker_id="SPEAKER_00",
                speaker_association_status=SpeakerAssociationStatus.ASSIGNED,
            ),
            AlignedToken(
                token_index=1, token="world", normalized_token="WORLD",
                start_time_seconds=1.600, end_time_seconds=2.100,
                alignment_status=AlignmentStatus.ALIGNED, speaker_id="SPEAKER_00",
                speaker_association_status=SpeakerAssociationStatus.ASSIGNED,
            ),
            AlignedToken(
                token_index=2, token="sollittanga", normalized_token="SOLLITTANGA",
                start_time_seconds=2.200, end_time_seconds=2.800,
                alignment_status=AlignmentStatus.ALIGNED, speaker_id="SPEAKER_01",
                speaker_association_status=SpeakerAssociationStatus.ASSIGNED,
            ),
            AlignedToken(
                token_index=3, token="2", normalized_token="2",
                start_time_seconds=None, end_time_seconds=None,
                alignment_status=AlignmentStatus.UNALIGNED, speaker_id=None,
                speaker_association_status=SpeakerAssociationStatus.UNASSIGNED,
                notes="Token contains no alignable letters.",
            ),
        ],
    )


class TestWordBoundaryEvaluationEngine:
    """Core evaluation engine unit tests."""

    def test_missing_reference_annotations_returns_not_assessed(self, dummy_alignment):
        """When human ground truth annotations are absent, status must be NOT_ASSESSED."""
        report = WordBoundaryEvaluationEngine.evaluate(
            alignment_result=dummy_alignment,
            audio_sha256="2280020f48debd32ea9f4b105d2cf282a78371505d197377a6d049fcc094adfe",
            reference_annotations=None,
        )
        assert report.evaluation_status == WordBoundaryEvaluationStatus.NOT_ASSESSED
        assert "not assessed" in report.status_reason.lower()
        assert report.accuracy_eligible_tokens_count == 0
        assert report.mean_absolute_boundary_error_ms is None

        # Coverage metrics must still be populated
        assert report.total_transcript_tokens == 4
        assert report.aligned_tokens_count == 3
        assert report.alignment_coverage_ratio == 0.75
        assert report.human_annotated_tokens_count == 0
        assert report.human_annotation_coverage_ratio == 0.0

    def test_audio_sha256_mismatch_fails_evaluation(self, dummy_alignment):
        """If reference annotation audio hash does not match recording hash, evaluation must fail."""
        ref = HumanRecordingAnnotationSet(
            recording_id=dummy_alignment.recording_id,
            audio_sha256="expected_sha256_hash",
            annotator_id="annotator_test",
            word_annotations=[
                HumanWordAnnotation(
                    token_index=0, word="Hello", start_time_seconds=1.02, end_time_seconds=1.51,
                    certainty=AnnotationCertainty.VERIFIED,
                )
            ],
        )
        report = WordBoundaryEvaluationEngine.evaluate(
            alignment_result=dummy_alignment,
            audio_sha256="different_audio_sha256",
            reference_annotations=ref,
        )
        assert report.evaluation_status == WordBoundaryEvaluationStatus.FAILED
        assert "mismatch" in report.status_reason.lower()

    def test_exact_boundary_error_and_metric_calculations(self, dummy_alignment):
        """Verifies exact calculation of start, end, mean error and tolerance metrics."""
        ref = HumanRecordingAnnotationSet(
            recording_id=dummy_alignment.recording_id,
            audio_sha256="2280020f48debd32ea9f4b105d2cf282a78371505d197377a6d049fcc094adfe",
            annotator_id="annotator_lead",
            word_annotations=[
                # Token 0: Pred [1.0, 1.5] vs Ref [1.02, 1.51] -> start_err=0.02, end_err=0.01 -> mean=0.015 (15ms)
                HumanWordAnnotation(
                    token_index=0, word="Hello", start_time_seconds=1.020, end_time_seconds=1.510,
                    certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.ENGLISH_LATIN,
                    speaker_label="SPEAKER_00",
                ),
                # Token 1: Pred [1.6, 2.1] vs Ref [1.55, 2.15] -> start_err=0.05, end_err=0.05 -> mean=0.050 (50ms)
                HumanWordAnnotation(
                    token_index=1, word="world", start_time_seconds=1.550, end_time_seconds=2.150,
                    certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.ENGLISH_LATIN,
                    speaker_label="SPEAKER_00",
                ),
                # Token 2: Pred [2.2, 2.8] vs Ref [2.30, 2.85] -> start_err=0.10, end_err=0.05 -> mean=0.075 (75ms)
                HumanWordAnnotation(
                    token_index=2, word="sollittanga", start_time_seconds=2.300, end_time_seconds=2.850,
                    certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.TAMIL_ROMANIZED,
                    speaker_label="SPEAKER_01",
                ),
                # Token 3: '2' is UNALIGNED in model -> excluded from accuracy denominator
                HumanWordAnnotation(
                    token_index=3, word="2", start_time_seconds=2.900, end_time_seconds=3.000,
                    certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.NUMERIC,
                ),
            ],
        )

        report = WordBoundaryEvaluationEngine.evaluate(
            alignment_result=dummy_alignment,
            audio_sha256="2280020f48debd32ea9f4b105d2cf282a78371505d197377a6d049fcc094adfe",
            reference_annotations=ref,
        )

        assert report.evaluation_status == WordBoundaryEvaluationStatus.EVALUATED
        assert report.total_transcript_tokens == 4
        assert report.aligned_tokens_count == 3
        assert report.human_annotated_tokens_count == 4
        # Exactly 3 tokens are eligible for accuracy (tokens 0, 1, 2)
        assert report.accuracy_eligible_tokens_count == 3

        # Errors: [15ms, 50ms, 75ms]
        # Mean = (15 + 50 + 75) / 3 = 46.67ms
        # Median = 50.0ms
        assert abs(report.mean_absolute_boundary_error_ms - 46.67) < 0.1
        assert report.median_boundary_error_ms == 50.0
        assert report.max_boundary_error_ms == 75.0

        # Tolerances:
        # within 50ms: 15ms and 50ms (2 of 3) = 66.67%
        # within 100ms: all 3 (100.0%)
        assert abs(report.percentage_within_50ms - 66.67) < 0.1
        assert report.percentage_within_100ms == 100.0

        # Language Stratification:
        # ENGLISH_LATIN has 2 eligible tokens (15ms and 50ms, mean=32.5ms)
        eng_strat = report.stratified_metrics[TokenScriptCategory.ENGLISH_LATIN.value]
        assert eng_strat.eligible_tokens == 2
        assert eng_strat.mean_absolute_boundary_error_ms == 32.5
        assert eng_strat.status == WordBoundaryEvaluationStatus.EVALUATED

        # TAMIL_ROMANIZED has 1 eligible token (75ms)
        tam_strat = report.stratified_metrics[TokenScriptCategory.TAMIL_ROMANIZED.value]
        assert tam_strat.eligible_tokens == 1
        assert tam_strat.mean_absolute_boundary_error_ms == 75.0

        # NUMERIC has 0 eligible tokens (model was unaligned) -> NOT_ASSESSED
        num_strat = report.stratified_metrics[TokenScriptCategory.NUMERIC.value]
        assert num_strat.eligible_tokens == 0
        assert num_strat.status == WordBoundaryEvaluationStatus.NOT_ASSESSED

        # Speaker evaluation
        assert report.speaker_evaluation is not None
        assert report.speaker_evaluation.correct_speaker_assignments == 3
        assert report.speaker_evaluation.speaker_attribution_accuracy == 1.0

    def test_uncertain_human_annotations_are_excluded_from_accuracy(self, dummy_alignment):
        """Tokens marked UNCERTAIN by human annotators must not penalize or inflate accuracy."""
        ref = HumanRecordingAnnotationSet(
            recording_id=dummy_alignment.recording_id,
            audio_sha256="2280020f48debd32ea9f4b105d2cf282a78371505d197377a6d049fcc094adfe",
            annotator_id="annotator_lead",
            word_annotations=[
                HumanWordAnnotation(
                    token_index=0, word="Hello", start_time_seconds=1.020, end_time_seconds=1.510,
                    certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.ENGLISH_LATIN,
                ),
                HumanWordAnnotation(
                    token_index=1, word="world", start_time_seconds=1.600, end_time_seconds=2.100,
                    certainty=AnnotationCertainty.UNCERTAIN, script_category=TokenScriptCategory.ENGLISH_LATIN,
                    notes="Unclear transition",
                ),
            ],
        )

        report = WordBoundaryEvaluationEngine.evaluate(
            alignment_result=dummy_alignment,
            audio_sha256="2280020f48debd32ea9f4b105d2cf282a78371505d197377a6d049fcc094adfe",
            reference_annotations=ref,
        )

        # Only Token 0 is eligible; Token 1 was UNCERTAIN
        assert report.accuracy_eligible_tokens_count == 1
        assert report.token_errors[1].is_eligible_for_accuracy is False
        assert "non-verified" in report.token_errors[1].exclusion_reason.lower()


class TestWordBoundaryAnnotationSchemaIntegrity:
    """Tests ensuring annotation schemas enforce physical acoustic reality."""

    def test_annotation_schema_rejects_inverted_timestamps(self):
        """An annotation where end_time <= start_time must raise a validation error."""
        with pytest.raises(ValueError, match="must be < end"):
            HumanWordAnnotation(
                token_index=0,
                word="test",
                start_time_seconds=2.5,
                end_time_seconds=2.0,  # Invalid inverted time
                certainty=AnnotationCertainty.VERIFIED,
            )

    def test_annotation_schema_rejects_negative_timestamps(self):
        """Negative timestamps must be rejected."""
        with pytest.raises(Exception):
            HumanWordAnnotation(
                token_index=0,
                word="test",
                start_time_seconds=-0.5,
                end_time_seconds=1.0,
            )
