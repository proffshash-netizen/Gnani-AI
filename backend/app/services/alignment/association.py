"""
Speaker-to-Word Association Engine (Phase 4.9.5).

Associates reliably aligned word intervals with pyannote diarization speaker segments.
Guarantees:
- Temporal intersection calculation for each aligned token against all active speaker segments.
- Overlapping speech regions are explicitly tagged with OVERLAPPING_SPEECH without forced assignment.
- Competing speaker intersections within ambiguous thresholds are marked AMBIGUOUS.
- Words outside detected speech segments are marked UNASSIGNED.
- Recording-local cluster IDs (SPEAKER_00, etc.) are never converted to verified identities.
"""
from __future__ import annotations

from typing import List, Optional, Tuple
from app.services.alignment.schemas import AlignedToken, SpeakerAssociationStatus
from app.services.diarization.schemas import DiarizationResult, DiarizationSegment


class SpeakerAssociationConfig:
    """Configurable thresholds for speaker-to-word association."""
    def __init__(
        self,
        min_overlap_ratio: float = 0.30,  # Minimum token duration overlap to consider a speaker
        dominance_threshold: float = 0.70, # Ratio of overlap needed to establish unambiguous speaker
    ) -> None:
        self.min_overlap_ratio = min_overlap_ratio
        self.dominance_threshold = dominance_threshold


class SpeakerAssociationEngine:
    """
    Computes rigorous temporal overlap between word timestamps and speaker cluster intervals.
    """

    @classmethod
    def associate_tokens_with_speakers(
        cls,
        tokens: List[AlignedToken],
        diarization: DiarizationResult,
        config: Optional[SpeakerAssociationConfig] = None,
    ) -> List[AlignedToken]:
        cfg = config or SpeakerAssociationConfig()
        segments = diarization.segments if diarization else []

        updated_tokens: List[AlignedToken] = []

        for token in tokens:
            if token.start_time_seconds is None or token.end_time_seconds is None:
                token.speaker_id = None
                token.speaker_association_status = SpeakerAssociationStatus.UNASSIGNED
                token.notes = "Token timing unavailable for speaker association."
                updated_tokens.append(token)
                continue

            t_start = token.start_time_seconds
            t_end = token.end_time_seconds
            t_dur = t_end - t_start

            if t_dur <= 0:
                token.speaker_id = None
                token.speaker_association_status = SpeakerAssociationStatus.UNASSIGNED
                updated_tokens.append(token)
                continue

            # Calculate intersection with each speaker segment
            speaker_overlaps: dict[str, float] = {}
            overlapping_speech_detected = False
            best_segment_id: Optional[str] = None

            for seg in segments:
                # Intersection bounds
                i_start = max(t_start, seg.start_time_seconds)
                i_end = min(t_end, seg.end_time_seconds)
                intersection = max(0.0, i_end - i_start)

                if intersection > 0:
                    speaker_overlaps[seg.speaker_id] = speaker_overlaps.get(seg.speaker_id, 0.0) + intersection
                    is_ov = getattr(seg, "is_overlapping", None)
                    if is_ov is None:
                        is_ov = getattr(seg, "is_overlap", False)
                    if is_ov:
                        overlapping_speech_detected = True
                    if best_segment_id is None or intersection > (speaker_overlaps.get(seg.speaker_id, 0.0) - intersection):
                        best_segment_id = getattr(seg, "segment_id", None) or f"seg_{seg.speaker_id}"

            if not speaker_overlaps:
                token.speaker_id = None
                token.speaker_association_status = SpeakerAssociationStatus.UNASSIGNED
                token.notes = "Acoustic token falls outside detected speaker intervals."
                updated_tokens.append(token)
                continue

            # Filter speakers meeting minimum overlap
            valid_speakers = [
                (spk, dur) for spk, dur in speaker_overlaps.items()
                if (dur / t_dur) >= cfg.min_overlap_ratio
            ]

            if overlapping_speech_detected and len(valid_speakers) > 1:
                token.speaker_id = None
                token.speaker_association_status = SpeakerAssociationStatus.OVERLAPPING_SPEECH
                token.notes = f"Word falls within acoustic overlap of speakers: {list(speaker_overlaps.keys())}"
                token.diarization_segment_id = best_segment_id
                updated_tokens.append(token)
                continue

            if not valid_speakers:
                token.speaker_id = None
                token.speaker_association_status = SpeakerAssociationStatus.UNASSIGNED
                token.notes = "Overlap duration below minimum attribution threshold."
                updated_tokens.append(token)
                continue

            # Sort by overlap duration descending
            valid_speakers.sort(key=lambda x: x[1], reverse=True)
            top_speaker, top_overlap = valid_speakers[0]
            top_ratio = top_overlap / t_dur

            if len(valid_speakers) > 1:
                second_speaker, second_overlap = valid_speakers[1]
                # Check for competing support (ambiguity)
                if top_overlap < (second_overlap * 1.5) or top_ratio < cfg.dominance_threshold:
                    token.speaker_id = None
                    token.speaker_association_status = SpeakerAssociationStatus.AMBIGUOUS
                    token.notes = f"Competing acoustic overlap between {top_speaker} ({top_overlap:.2f}s) and {second_speaker} ({second_overlap:.2f}s)."
                    token.diarization_segment_id = best_segment_id
                    updated_tokens.append(token)
                    continue

            # Unambiguous assignment
            token.speaker_id = top_speaker
            token.speaker_association_status = SpeakerAssociationStatus.ASSIGNED
            token.diarization_segment_id = best_segment_id
            token.notes = f"Assigned to {top_speaker} with {top_ratio*100:.1f}% acoustic interval overlap."
            updated_tokens.append(token)

        return updated_tokens
