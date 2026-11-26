"""
Inter-Annotator Agreement Engine (Phase 4.9.10).

Quantifies boundary agreement and categorical consensus between independent
human ground-truth annotation sets on genuine speech recordings.

IMPORTANT SCIENTIFIC DISTINCTION:
Inter-annotator agreement measures consensus/concordance between independent
human observers. It MUST NEVER be reported as speech recognition or alignment
model accuracy.
"""
from __future__ import annotations

import enum
from typing import Any, Dict, List, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field

from app.services.alignment.evaluation_schemas import AnnotationCertainty, TokenScriptCategory


class InterAnnotatorAgreementStatus(str, enum.Enum):
    """Status of inter-annotator agreement evaluation."""
    NOT_ASSESSED = "not_assessed"          # Fewer than 2 independent annotation sets available
    COMPUTED = "computed"                  # Concordance calculated across 2 or more independent sets
    MISMATCHED_RECORDING = "mismatched_recording"  # Annotations belong to different audio or transcripts
    INSUFFICIENT_COMMON_TOKENS = "insufficient_common_tokens"


class TokenAgreementComparison(BaseModel):
    """Pairwise token-level agreement metrics between two annotators."""
    model_config = ConfigDict(from_attributes=True)

    token_index: int
    word: str
    annotator_a_id: str
    annotator_b_id: str
    annotator_a_bounds: Optional[tuple[Optional[float], Optional[float]]] = None
    annotator_b_bounds: Optional[tuple[Optional[float], Optional[float]]] = None
    annotator_a_certainty: AnnotationCertainty
    annotator_b_certainty: AnnotationCertainty
    annotator_a_script: TokenScriptCategory
    annotator_b_script: TokenScriptCategory
    annotator_a_overlap: bool
    annotator_b_overlap: bool

    # Metric differences (None if either annotator left boundary unplaced)
    start_diff_ms: Optional[float] = None
    end_diff_ms: Optional[float] = None
    duration_delta_ms: Optional[float] = None
    within_50ms: Optional[bool] = None
    within_100ms: Optional[bool] = None
    within_200ms: Optional[bool] = None

    # Categorical agreement
    script_matches: bool
    certainty_matches: bool
    overlap_matches: bool


class InterAnnotatorComparisonReport(BaseModel):
    """
    Complete concordance and agreement report comparing independent human annotator sets.
    """
    model_config = ConfigDict(from_attributes=True)

    recording_id: uuid.UUID
    audio_sha256: str
    annotator_ids: List[str]
    status: InterAnnotatorAgreementStatus
    status_reason: str

    total_common_tokens: int = 0
    both_placed_tokens: int = 0
    one_placed_tokens: int = 0
    neither_placed_tokens: int = 0

    mean_absolute_start_diff_ms: Optional[float] = None
    mean_absolute_end_diff_ms: Optional[float] = None
    mean_duration_delta_ms: Optional[float] = None
    percentage_within_50ms: Optional[float] = None
    percentage_within_100ms: Optional[float] = None
    percentage_within_200ms: Optional[float] = None

    script_category_disagreements: int = 0
    certainty_disagreements: int = 0
    overlap_flag_disagreements: int = 0

    token_comparisons: List[TokenAgreementComparison] = Field(default_factory=list)


class InterAnnotatorAgreementEngine:
    """
    Calculates inter-annotator agreement metrics between independent annotation sets.
    Strictly measures human-to-human concordance, never model accuracy.
    """

    @classmethod
    def compare_sets(
        cls,
        recording_id: uuid.UUID,
        audio_sha256: str,
        set_a: Any,
        set_b: Any,
    ) -> InterAnnotatorComparisonReport:
        """
        Compare two independent annotation sets for the same recording.
        `set_a` and `set_b` can be AnnotationSetRecord OR HumanRecordingAnnotationSet.
        """
        if not set_a or not set_b:
            return InterAnnotatorComparisonReport(
                recording_id=recording_id,
                audio_sha256=audio_sha256,
                annotator_ids=[set_a.annotator_id] if set_a else ([set_b.annotator_id] if set_b else []),
                status=InterAnnotatorAgreementStatus.NOT_ASSESSED,
                status_reason="Requires at least 2 independent annotation sets to evaluate agreement. Only 1 or 0 sets provided.",
            )

        if str(set_a.recording_id) != str(recording_id) or str(set_b.recording_id) != str(recording_id):
            return InterAnnotatorComparisonReport(
                recording_id=recording_id,
                audio_sha256=audio_sha256,
                annotator_ids=[set_a.annotator_id, set_b.annotator_id],
                status=InterAnnotatorAgreementStatus.MISMATCHED_RECORDING,
                status_reason=f"Annotation sets belong to different recording IDs (set_a={set_a.recording_id}, set_b={set_b.recording_id}, target={recording_id})",
            )

        if set_a.audio_sha256 != audio_sha256 or set_b.audio_sha256 != audio_sha256:
            return InterAnnotatorComparisonReport(
                recording_id=recording_id,
                audio_sha256=audio_sha256,
                annotator_ids=[set_a.annotator_id, set_b.annotator_id],
                status=InterAnnotatorAgreementStatus.MISMATCHED_RECORDING,
                status_reason="Annotation sets audio_sha256 does not match verified audio recording SHA-256.",
            )

        # Index word annotations by token_index
        words_a = {w.token_index: w for w in set_a.word_annotations}
        words_b = {w.token_index: w for w in set_b.word_annotations}

        all_token_indices = sorted(set(words_a.keys()).union(set(words_b.keys())))
        if not all_token_indices:
            return InterAnnotatorComparisonReport(
                recording_id=recording_id,
                audio_sha256=audio_sha256,
                annotator_ids=[set_a.annotator_id, set_b.annotator_id],
                status=InterAnnotatorAgreementStatus.INSUFFICIENT_COMMON_TOKENS,
                status_reason="No tokens annotated in either set.",
            )

        comparisons: List[TokenAgreementComparison] = []
        both_placed = 0
        one_placed = 0
        neither_placed = 0

        start_diffs: List[float] = []
        end_diffs: List[float] = []
        duration_deltas: List[float] = []
        w50_count = 0
        w100_count = 0
        w200_count = 0

        script_disagreements = 0
        certainty_disagreements = 0
        overlap_disagreements = 0

        for idx in all_token_indices:
            wa = words_a.get(idx)
            wb = words_b.get(idx)

            word_text = wa.word if wa else (wb.word if wb else "")
            cert_a = wa.certainty if wa else AnnotationCertainty.NOT_ANNOTATED
            cert_b = wb.certainty if wb else AnnotationCertainty.NOT_ANNOTATED
            script_a = wa.script_category if wa else TokenScriptCategory.MIXED_OR_OTHER
            script_b = wb.script_category if wb else TokenScriptCategory.MIXED_OR_OTHER
            overlap_a = bool(wa.is_overlapping) if wa else False
            overlap_b = bool(wb.is_overlapping) if wb else False

            bounds_a = (wa.start_time_seconds, wa.end_time_seconds) if wa else None
            bounds_b = (wb.start_time_seconds, wb.end_time_seconds) if wb else None

            has_a_bounds = wa is not None and wa.start_time_seconds is not None and wa.end_time_seconds is not None
            has_b_bounds = wb is not None and wb.start_time_seconds is not None and wb.end_time_seconds is not None

            start_diff_ms = None
            end_diff_ms = None
            dur_delta_ms = None
            w50 = None
            w100 = None
            w200 = None

            if has_a_bounds and has_b_bounds:
                both_placed += 1
                sd_ms = abs(wa.start_time_seconds - wb.start_time_seconds) * 1000.0
                ed_ms = abs(wa.end_time_seconds - wb.end_time_seconds) * 1000.0
                dur_a_ms = (wa.end_time_seconds - wa.start_time_seconds) * 1000.0
                dur_b_ms = (wb.end_time_seconds - wb.start_time_seconds) * 1000.0
                d_delta_ms = abs(dur_a_ms - dur_b_ms)

                start_diff_ms = round(sd_ms, 2)
                end_diff_ms = round(ed_ms, 2)
                dur_delta_ms = round(d_delta_ms, 2)

                start_diffs.append(sd_ms)
                end_diffs.append(ed_ms)
                duration_deltas.append(d_delta_ms)

                # Both boundaries within threshold
                w50 = (sd_ms <= 50.0) and (ed_ms <= 50.0)
                w100 = (sd_ms <= 100.0) and (ed_ms <= 100.0)
                w200 = (sd_ms <= 200.0) and (ed_ms <= 200.0)

                if w50:
                    w50_count += 1
                if w100:
                    w100_count += 1
                if w200:
                    w200_count += 1
            elif has_a_bounds or has_b_bounds:
                one_placed += 1
            else:
                neither_placed += 1

            script_match = (script_a == script_b)
            cert_match = (cert_a == cert_b)
            overlap_match = (overlap_a == overlap_b)

            if not script_match:
                script_disagreements += 1
            if not cert_match:
                certainty_disagreements += 1
            if not overlap_match:
                overlap_disagreements += 1

            comparisons.append(
                TokenAgreementComparison(
                    token_index=idx,
                    word=word_text,
                    annotator_a_id=set_a.annotator_id,
                    annotator_b_id=set_b.annotator_id,
                    annotator_a_bounds=bounds_a,
                    annotator_b_bounds=bounds_b,
                    annotator_a_certainty=cert_a,
                    annotator_b_certainty=cert_b,
                    annotator_a_script=script_a,
                    annotator_b_script=script_b,
                    annotator_a_overlap=overlap_a,
                    annotator_b_overlap=overlap_b,
                    start_diff_ms=start_diff_ms,
                    end_diff_ms=end_diff_ms,
                    duration_delta_ms=dur_delta_ms,
                    within_50ms=w50,
                    within_100ms=w100,
                    within_200ms=w200,
                    script_matches=script_match,
                    certainty_matches=cert_match,
                    overlap_matches=overlap_match,
                )
            )

        mean_start = round(sum(start_diffs) / len(start_diffs), 2) if start_diffs else None
        mean_end = round(sum(end_diffs) / len(end_diffs), 2) if end_diffs else None
        mean_dur = round(sum(duration_deltas) / len(duration_deltas), 2) if duration_deltas else None
        pct_50 = round(w50_count / both_placed, 4) if both_placed > 0 else None
        pct_100 = round(w100_count / both_placed, 4) if both_placed > 0 else None
        pct_200 = round(w200_count / both_placed, 4) if both_placed > 0 else None

        return InterAnnotatorComparisonReport(
            recording_id=recording_id,
            audio_sha256=audio_sha256,
            annotator_ids=[set_a.annotator_id, set_b.annotator_id],
            status=InterAnnotatorAgreementStatus.COMPUTED,
            status_reason=(
                f"Computed inter-annotator concordance between '{set_a.annotator_id}' and '{set_b.annotator_id}' "
                f"across {both_placed} commonly placed tokens out of {len(all_token_indices)} tokens. "
                "Notice: Inter-annotator agreement measures human consensus, not speech alignment accuracy."
            ),
            total_common_tokens=len(all_token_indices),
            both_placed_tokens=both_placed,
            one_placed_tokens=one_placed,
            neither_placed_tokens=neither_placed,
            mean_absolute_start_diff_ms=mean_start,
            mean_absolute_end_diff_ms=mean_end,
            mean_duration_delta_ms=mean_dur,
            percentage_within_50ms=pct_50,
            percentage_within_100ms=pct_100,
            percentage_within_200ms=pct_200,
            script_category_disagreements=script_disagreements,
            certainty_disagreements=certainty_disagreements,
            overlap_flag_disagreements=overlap_disagreements,
            token_comparisons=comparisons,
        )
