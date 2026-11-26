"""
Alignment Quality and Diagnostics Evaluator (Phase 4.9.5).

Evaluates alignment completeness, audio coverage, and anomaly indicators:
- Proportion of tokens aligned vs unaligned vs ambiguous.
- Audio duration boundary checking.
- Detection of non-monotonic or inverted timestamp sequences.
- Conservative status assignment: ALIGNED vs PARTIALLY_ALIGNED vs UNALIGNED.
"""
from __future__ import annotations

from typing import List, Optional, Tuple
from app.services.alignment.schemas import (
    AlignedToken,
    AlignmentQualityMetrics,
    AlignmentStatus,
    SpeakerAssociationStatus,
)


class AlignmentQualityEvaluator:
    """
    Assesses the technical reliability of forced alignment results.
    """

    @classmethod
    def evaluate(
        cls,
        tokens: List[AlignedToken],
        audio_duration_seconds: Optional[float] = None,
    ) -> Tuple[AlignmentStatus, AlignmentQualityMetrics]:
        if not tokens:
            metrics = AlignmentQualityMetrics(
                total_tokens=0,
                aligned_tokens=0,
                unaligned_tokens=0,
                ambiguous_tokens=0,
                overlapping_tokens=0,
                coverage_ratio=0.0,
                speaker_coverage_ratio=0.0,
                status_reason="Empty transcript; no tokens to align.",
            )
            return AlignmentStatus.UNALIGNED, metrics

        total = len(tokens)
        aligned_count = 0
        unaligned_count = 0
        ambiguous_count = 0
        overlap_count = 0
        assigned_speakers = 0

        confidences = []
        prev_end = 0.0
        sequence_anomalies = 0

        for t in tokens:
            if t.alignment_status == AlignmentStatus.ALIGNED and t.start_time_seconds is not None:
                aligned_count += 1
                if t.confidence is not None:
                    confidences.append(t.confidence)

                # Monotonic sequence check
                if t.start_time_seconds < prev_end - 0.50:  # Allow minor phoneme blending but catch large inversions
                    sequence_anomalies += 1
                if t.end_time_seconds is not None:
                    prev_end = t.end_time_seconds

                # Audio bounds check
                if audio_duration_seconds and t.end_time_seconds and t.end_time_seconds > audio_duration_seconds + 0.5:
                    sequence_anomalies += 1
            else:
                unaligned_count += 1

            if t.speaker_association_status == SpeakerAssociationStatus.ASSIGNED:
                assigned_speakers += 1
            elif t.speaker_association_status == SpeakerAssociationStatus.AMBIGUOUS:
                ambiguous_count += 1
            elif t.speaker_association_status == SpeakerAssociationStatus.OVERLAPPING_SPEECH:
                overlap_count += 1

        coverage = round(aligned_count / total, 4) if total > 0 else 0.0
        speaker_coverage = round(assigned_speakers / total, 4) if total > 0 else 0.0
        mean_conf = round(sum(confidences) / len(confidences), 4) if confidences else None
        min_conf = round(min(confidences), 4) if confidences else None

        reason = "Alignment complete."
        if aligned_count == 0:
            final_status = AlignmentStatus.UNALIGNED
            reason = "No transcript tokens could be aligned to the acoustic timeline."
        elif coverage < 0.60 or sequence_anomalies > 2:
            final_status = AlignmentStatus.PARTIALLY_ALIGNED
            reason = f"Partial alignment ({coverage*100:.1f}% coverage) with {sequence_anomalies} sequence anomalies."
        elif coverage < 0.90:
            final_status = AlignmentStatus.PARTIALLY_ALIGNED
            reason = f"Partial alignment ({coverage*100:.1f}% coverage); some transcript tokens unaligned."
        else:
            final_status = AlignmentStatus.ALIGNED
            reason = f"High-confidence alignment ({coverage*100:.1f}% coverage)."

        metrics = AlignmentQualityMetrics(
            total_tokens=total,
            aligned_tokens=aligned_count,
            unaligned_tokens=unaligned_count,
            ambiguous_tokens=ambiguous_count,
            overlapping_tokens=overlap_count,
            coverage_ratio=coverage,
            speaker_coverage_ratio=speaker_coverage,
            mean_confidence=mean_conf,
            min_confidence=min_conf,
            path_validity=(sequence_anomalies == 0),
            status_reason=reason,
        )

        return final_status, metrics
