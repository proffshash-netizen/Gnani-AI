"""
Word Boundary Evaluation Engine (Phase 4.9.9).

Compares model-predicted word boundaries against verified human reference boundaries.
Enforces:
1. Complete separation of:
   - Alignment coverage (model placed tokens / total transcript tokens).
   - Human annotation coverage (human annotated tokens / total transcript tokens).
   - Word boundary accuracy (measured strictly on eligible human-verified tokens).
2. Per-token and aggregate boundary error calculations (MAE, median, P90, max error).
3. Configurable evaluation tolerances (50ms, 100ms, 200ms, 500ms).
4. Language and script stratification (English Latin, Romanized Tamil, Tamil Unicode, Numeric, etc.).
5. Speaker assignment evaluation without claiming cluster labels identify human identities.
6. Returns WordBoundaryEvaluationStatus.NOT_ASSESSED when human ground-truth is absent.
"""
from __future__ import annotations

import logging
import math
from typing import Dict, List, Optional, Set
import numpy as np

from app.services.alignment.schemas import (
    AlignedToken,
    AlignmentResult,
    AlignmentStatus,
    SpeakerAssociationStatus,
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

logger = logging.getLogger(__name__)


class WordBoundaryEvaluationEngine:
    """
    Evaluates CTC forced alignment accuracy against verified human reference boundaries.
    """

    @classmethod
    def evaluate(
        cls,
        alignment_result: AlignmentResult,
        audio_sha256: str,
        reference_annotations: Optional[HumanRecordingAnnotationSet] = None,
        recording_duration_seconds: Optional[float] = None,
    ) -> WordBoundaryEvaluationReport:
        """
        Executes empirical word-boundary evaluation.
        If reference_annotations is None or contains 0 verified tokens, returns NOT_ASSESSED.
        """
        report = WordBoundaryEvaluationReport(
            recording_id=alignment_result.recording_id,
            alignment_run_id=alignment_result.id,
            audio_sha256=audio_sha256,
        )

        tokens = alignment_result.aligned_tokens or []
        total_tokens = len(tokens)
        report.total_transcript_tokens = total_tokens

        # 1. Alignment coverage
        aligned_count = sum(
            1 for t in tokens
            if t.alignment_status == AlignmentStatus.ALIGNED
            and t.start_time_seconds is not None
            and t.end_time_seconds is not None
        )
        report.aligned_tokens_count = aligned_count
        report.alignment_coverage_ratio = round(aligned_count / total_tokens, 4) if total_tokens > 0 else 0.0

        # Identify unsupported tokens
        unsupported = [
            t.token for t in tokens
            if t.alignment_status in (AlignmentStatus.UNAVAILABLE, AlignmentStatus.UNALIGNED)
            or "unsupported" in (t.notes or "").lower()
        ]
        report.unsupported_tokens = unsupported
        report.unsupported_or_unalignable_tokens_count = len(unsupported)

        # 2. Check presence of human reference annotations
        if not reference_annotations or not reference_annotations.word_annotations:
            report.evaluation_status = WordBoundaryEvaluationStatus.NOT_ASSESSED
            report.status_reason = "Word-boundary accuracy: not assessed — verified reference annotations unavailable."
            return report

        # Verify audio hash matches reference
        if reference_annotations.audio_sha256 and reference_annotations.audio_sha256.lower() != audio_sha256.lower():
            report.evaluation_status = WordBoundaryEvaluationStatus.FAILED
            report.status_reason = (
                f"Audio SHA-256 mismatch! Recording hash ({audio_sha256}) does not match "
                f"reference annotation hash ({reference_annotations.audio_sha256})."
            )
            return report

        ref_map: Dict[int, HumanWordAnnotation] = {
            a.token_index: a for a in reference_annotations.word_annotations
        }

        # 3. Annotation coverage
        annotated_count = sum(
            1 for a in ref_map.values()
            if a.certainty == AnnotationCertainty.VERIFIED
            and a.start_time_seconds is not None
            and a.end_time_seconds is not None
        )
        report.human_annotated_tokens_count = annotated_count
        report.human_annotation_coverage_ratio = round(annotated_count / total_tokens, 4) if total_tokens > 0 else 0.0

        if annotated_count == 0:
            report.evaluation_status = WordBoundaryEvaluationStatus.INSUFFICIENT_REFERENCE_DATA
            report.status_reason = "Reference dataset contains zero tokens with VERIFIED certainty."
            return report

        # 4. Compare predicted boundaries vs reference boundaries
        token_errors: List[TokenBoundaryError] = []
        eligible_errors: List[float] = []
        start_errors: List[float] = []
        end_errors: List[float] = []

        stratified_tokens: Dict[TokenScriptCategory, List[TokenBoundaryError]] = {
            cat: [] for cat in TokenScriptCategory
        }

        for tok in tokens:
            ref = ref_map.get(tok.token_index)
            cat = ref.script_category if ref else TokenScriptCategory.MIXED_OR_OTHER
            certainty = ref.certainty if ref else AnnotationCertainty.NOT_ANNOTATED

            t_err = TokenBoundaryError(
                token_index=tok.token_index,
                word=tok.token,
                script_category=cat,
                certainty=certainty,
                predicted_start=tok.start_time_seconds,
                predicted_end=tok.end_time_seconds,
                reference_start=ref.start_time_seconds if ref else None,
                reference_end=ref.end_time_seconds if ref else None,
            )

            # Check eligibility for boundary accuracy calculation
            # Rule: Must be aligned by model, annotated by human with VERIFIED certainty,
            # and within valid temporal recording bounds.
            if not ref or ref.certainty != AnnotationCertainty.VERIFIED:
                t_err.is_eligible_for_accuracy = False
                t_err.exclusion_reason = f"Reference annotation missing or non-verified ({certainty.value})."
            elif tok.alignment_status != AlignmentStatus.ALIGNED or tok.start_time_seconds is None or tok.end_time_seconds is None:
                t_err.is_eligible_for_accuracy = False
                t_err.exclusion_reason = f"Model alignment status is {tok.alignment_status.value}."
            elif recording_duration_seconds and (
                tok.end_time_seconds > recording_duration_seconds + 0.5
                or ref.end_time_seconds > recording_duration_seconds + 0.5
            ):
                t_err.is_eligible_for_accuracy = False
                t_err.exclusion_reason = "Boundary exceeds recording duration bounds."
            else:
                # Token is eligible!
                t_err.is_eligible_for_accuracy = True
                s_err = abs(tok.start_time_seconds - ref.start_time_seconds)
                e_err = abs(tok.end_time_seconds - ref.end_time_seconds)
                mean_b_err = (s_err + e_err) / 2.0
                max_b_err = max(s_err, e_err)
                dur_diff = abs((tok.end_time_seconds - tok.start_time_seconds) - (ref.end_time_seconds - ref.start_time_seconds))

                t_err.start_error_seconds = round(s_err, 4)
                t_err.end_error_seconds = round(e_err, 4)
                t_err.mean_boundary_error_seconds = round(mean_b_err, 4)
                t_err.max_boundary_error_seconds = round(max_b_err, 4)
                t_err.duration_difference_seconds = round(dur_diff, 4)

                eligible_errors.append(mean_b_err)
                start_errors.append(s_err)
                end_errors.append(e_err)

            token_errors.append(t_err)
            stratified_tokens[cat].append(t_err)

        report.token_errors = token_errors
        report.accuracy_eligible_tokens_count = len(eligible_errors)

        # 5. Calculate Aggregate Accuracy Metrics
        if eligible_errors:
            report.evaluation_status = WordBoundaryEvaluationStatus.EVALUATED
            report.status_reason = f"Successfully evaluated {len(eligible_errors)} verified tokens against human ground truth."

            # Errors in milliseconds
            mean_start_ms = round(float(np.mean(start_errors) * 1000.0), 2)
            mean_end_ms = round(float(np.mean(end_errors) * 1000.0), 2)
            mean_b_ms = round(float(np.mean(eligible_errors) * 1000.0), 2)
            med_b_ms = round(float(np.median(eligible_errors) * 1000.0), 2)
            p90_b_ms = round(float(np.percentile(eligible_errors, 90) * 1000.0), 2)
            max_b_ms = round(float(np.max(eligible_errors) * 1000.0), 2)

            report.mean_absolute_start_error_ms = mean_start_ms
            report.mean_absolute_end_error_ms = mean_end_ms
            report.mean_absolute_boundary_error_ms = mean_b_ms
            report.median_boundary_error_ms = med_b_ms
            report.p90_boundary_error_ms = p90_b_ms
            report.max_boundary_error_ms = max_b_ms

            # Tolerances (50ms, 100ms, 200ms, 500ms)
            n_tot = len(eligible_errors)
            report.percentage_within_50ms = round(sum(1 for e in eligible_errors if e <= 0.050) / n_tot * 100.0, 2)
            report.percentage_within_100ms = round(sum(1 for e in eligible_errors if e <= 0.100) / n_tot * 100.0, 2)
            report.percentage_within_200ms = round(sum(1 for e in eligible_errors if e <= 0.200) / n_tot * 100.0, 2)
            report.percentage_within_500ms = round(sum(1 for e in eligible_errors if e <= 0.500) / n_tot * 100.0, 2)
        else:
            report.evaluation_status = WordBoundaryEvaluationStatus.INSUFFICIENT_REFERENCE_DATA
            report.status_reason = "No tokens met both model alignment and human verification eligibility criteria."

        # 6. Stratified Language / Script Breakdown
        strat_report = {}
        for cat, c_tokens in stratified_tokens.items():
            c_eligible = [t.mean_boundary_error_seconds for t in c_tokens if t.is_eligible_for_accuracy and t.mean_boundary_error_seconds is not None]
            c_annotated = sum(1 for t in c_tokens if t.certainty == AnnotationCertainty.VERIFIED)

            strat = StratifiedAccuracyMetrics(
                category=cat,
                total_tokens=len(c_tokens),
                annotated_tokens=c_annotated,
                eligible_tokens=len(c_eligible),
            )
            if c_eligible:
                strat.status = WordBoundaryEvaluationStatus.EVALUATED
                strat.mean_absolute_boundary_error_ms = round(float(np.mean(c_eligible) * 1000.0), 2)
                strat.median_boundary_error_ms = round(float(np.median(c_eligible) * 1000.0), 2)
                strat.p90_boundary_error_ms = round(float(np.percentile(c_eligible, 90) * 1000.0), 2)
                strat.max_boundary_error_ms = round(float(np.max(c_eligible) * 1000.0), 2)
                strat.percentage_within_50ms = round(sum(1 for e in c_eligible if e <= 0.050) / len(c_eligible) * 100.0, 2)
                strat.percentage_within_100ms = round(sum(1 for e in c_eligible if e <= 0.100) / len(c_eligible) * 100.0, 2)
                strat.percentage_within_200ms = round(sum(1 for e in c_eligible if e <= 0.200) / len(c_eligible) * 100.0, 2)
                strat.percentage_within_500ms = round(sum(1 for e in c_eligible if e <= 0.500) / len(c_eligible) * 100.0, 2)
            else:
                strat.status = WordBoundaryEvaluationStatus.NOT_ASSESSED

            strat_report[cat.value] = strat

        report.stratified_metrics = strat_report

        # 7. Speaker Attribution Evaluation (if speaker reference is present)
        report.speaker_evaluation = cls._evaluate_speaker_attribution(tokens, ref_map)

        return report

    @classmethod
    def _evaluate_speaker_attribution(
        cls,
        tokens: List[AlignedToken],
        ref_map: Dict[int, HumanWordAnnotation],
    ) -> SpeakerAttributionEvaluation:
        """
        Evaluates token-level speaker assignment against human speaker reference annotations.
        """
        correct = 0
        incorrect = 0
        unassigned = 0
        overlapping = 0
        unannotated = 0
        evaluated_count = 0

        for tok in tokens:
            ref = ref_map.get(tok.token_index)
            if not ref or not ref.speaker_label:
                unannotated += 1
                continue

            evaluated_count += 1
            if tok.speaker_association_status == SpeakerAssociationStatus.OVERLAPPING_SPEECH:
                overlapping += 1
            elif tok.speaker_association_status == SpeakerAssociationStatus.UNASSIGNED or not tok.speaker_id:
                unassigned += 1
            elif tok.speaker_id == ref.speaker_label:
                correct += 1
            else:
                incorrect += 1

        acc = round(correct / evaluated_count, 4) if evaluated_count > 0 else None

        return SpeakerAttributionEvaluation(
            total_evaluated_tokens=evaluated_count,
            correct_speaker_assignments=correct,
            incorrect_speaker_assignments=incorrect,
            unassigned_tokens=unassigned,
            overlapping_tokens=overlapping,
            unannotated_speaker_tokens=unannotated,
            speaker_attribution_accuracy=acc,
            notes="Speaker clusters represent recording-local acoustic clusters, not verified human individuals.",
        )
