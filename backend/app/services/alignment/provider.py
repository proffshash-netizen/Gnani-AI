"""
Transcript Alignment Provider Interface & Baseline Implementation (Phase 4.8).

Defines the contract for aligning unsegmented STT transcripts against acoustic diarization segments.
Guarantees:
- Never forces transcript tokens into speaker turns when alignment is missing or ambiguous.
- Preserves raw transcripts verbatim.
- Explicitly flags UNALIGNED and AMBIGUOUS segments.
- Supports both acoustic forced alignment and segment-intersection association.
"""
from __future__ import annotations

import abc
from pathlib import Path
import re
from typing import Any, List, Optional
import uuid

from app.services.alignment.schemas import (
    AlignedToken,
    AlignedTurn,
    AlignmentResult,
    AlignmentStatus,
    SpeakerAssociationStatus,
)
from app.services.diarization.schemas import DiarizationResult, DiarizationSegment


class TranscriptAlignmentProvider(abc.ABC):
    """
    Abstract interface for aligning transcript text with acoustic diarization segments.
    """

    @property
    @abc.abstractmethod
    def provider_name(self) -> str:
        pass

    @property
    @abc.abstractmethod
    def model_name(self) -> str:
        pass

    @property
    @abc.abstractmethod
    def is_operational(self) -> bool:
        pass

    @abc.abstractmethod
    async def align_transcript_with_diarization(
        self,
        recording_id: uuid.UUID,
        raw_transcript: str,
        diarization: DiarizationResult,
        audio_path: Optional[Path] = None,
        config: Optional[dict[str, Any]] = None,
    ) -> AlignmentResult:
        """
        Associates transcript text with diarization segments and timing.
        """
        pass


class UnavailableAlignmentProvider(TranscriptAlignmentProvider):
    """
    Default provider when acoustic forced alignment models are unavailable.
    Explicitly reports UNAVAILABLE without guessing word boundaries.
    """

    def __init__(self, provider_id: str = "unavailable", reason: str = "Alignment engine is unconfigured") -> None:
        self._provider_name = provider_id
        self._reason = reason

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return "none"

    @property
    def is_operational(self) -> bool:
        return False

    async def align_transcript_with_diarization(
        self,
        recording_id: uuid.UUID,
        raw_transcript: str,
        diarization: DiarizationResult,
        audio_path: Optional[Path] = None,
        config: Optional[dict[str, Any]] = None,
    ) -> AlignmentResult:
        # Tokenize words to preserve token count, but mark each token as UNALIGNED
        from app.services.alignment.tokenizer import TranscriptTokenizer
        raw_tokens = TranscriptTokenizer.tokenize(raw_transcript)
        tokens = [
            AlignedToken(
                token_index=rt.token_index,
                token=rt.raw_text,
                normalized_token=rt.normalized_text,
                char_start=rt.char_start,
                char_end=rt.char_end,
                start_time_seconds=None,
                end_time_seconds=None,
                speaker_id=None,
                alignment_status=AlignmentStatus.UNALIGNED,
                speaker_association_status=SpeakerAssociationStatus.UNASSIGNED,
                notes=self._reason,
            )
            for rt in raw_tokens
        ]

        return AlignmentResult(
            recording_id=recording_id,
            diarization_id=diarization.id,
            provider=self.provider_name,
            model=self.model_name,
            status=AlignmentStatus.UNAVAILABLE,
            aligned_tokens=tokens,
            synthesized_turns=[],
            coverage_ratio=0.0,
            unaligned_token_count=len(tokens),
            ambiguous_token_count=0,
            error_detail=self._reason,
        )


class SegmentIntersectionAlignmentProvider(TranscriptAlignmentProvider):
    """
    Deterministic alignment engine that associates verified segment boundaries
    with lexical units, strictly enforcing:
    1. If diarization has 0 segments, status is UNALIGNED.
    2. If diarization has multiple competing segments without word-timestamps,
       tokens intersecting ambiguous boundaries are flagged AMBIGUOUS, not guessed.
    3. If single speaker segment spans entire audio, maps tokens with status PARTIALLY_ALIGNED
       (speaker identified, word-level exact timestamps unestablished).
    """

    def __init__(self, provider_id: str = "segment_intersection_aligner") -> None:
        self._provider_name = provider_id

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return "v1.0-segment-intersection"

    @property
    def is_operational(self) -> bool:
        return True

    async def align_transcript_with_diarization(
        self,
        recording_id: uuid.UUID,
        raw_transcript: str,
        diarization: DiarizationResult,
        audio_path: Optional[Path] = None,
        config: Optional[dict[str, Any]] = None,
    ) -> AlignmentResult:
        words = re.findall(r"\b[\w'-]+\b|[^\w\s]", raw_transcript.strip())
        if not words:
            return AlignmentResult(
                recording_id=recording_id,
                diarization_id=diarization.id,
                provider=self.provider_name,
                model=self.model_name,
                status=AlignmentStatus.UNALIGNED,
                aligned_tokens=[],
                synthesized_turns=[],
                coverage_ratio=0.0,
                unaligned_token_count=0,
                ambiguous_token_count=0,
            )

        # Case 1: No diarization segments available
        if not diarization.segments:
            tokens = [
                AlignedToken(
                    token=w,
                    normalized_token=w.lower(),
                    start_time_seconds=None,
                    end_time_seconds=None,
                    speaker_id=None,
                    alignment_status=AlignmentStatus.UNALIGNED,
                    notes="Diarization returned 0 acoustic segments; cannot align to speaker.",
                )
                for w in words
            ]
            return AlignmentResult(
                recording_id=recording_id,
                diarization_id=diarization.id,
                provider=self.provider_name,
                model=self.model_name,
                status=AlignmentStatus.UNALIGNED,
                aligned_tokens=tokens,
                synthesized_turns=[],
                coverage_ratio=0.0,
                unaligned_token_count=len(tokens),
                ambiguous_token_count=0,
                error_detail="No speaker segments available from diarization provider.",
            )

        # Case 2: Exactly one speaker cluster in the recording (homogeneous speaker)
        distinct_speakers = {seg.speaker_id for seg in diarization.segments}
        if len(distinct_speakers) == 1:
            sole_speaker = next(iter(distinct_speakers))
            min_start = min(s.start_time_seconds for s in diarization.segments)
            max_end = max(s.end_time_seconds for s in diarization.segments)

            tokens = [
                AlignedToken(
                    token=w,
                    normalized_token=w.lower(),
                    start_time_seconds=None,  # Word-level timestamps not supplied by Prisma v3.0 REST
                    end_time_seconds=None,
                    speaker_id=sole_speaker,
                    alignment_status=AlignmentStatus.PARTIALLY_ALIGNED,
                    notes=f"Attributed to sole acoustic speaker '{sole_speaker}'. Word-level timestamps unestablished.",
                )
                for w in words
            ]

            turn = AlignedTurn(
                turn_index=0,
                speaker_id=sole_speaker,
                tokens=tokens,
                start_time_seconds=min_start,
                end_time_seconds=max_end,
                transcript_text=raw_transcript.strip(),
                is_ambiguous=False,
            )

            return AlignmentResult(
                recording_id=recording_id,
                diarization_id=diarization.id,
                provider=self.provider_name,
                model=self.model_name,
                status=AlignmentStatus.PARTIALLY_ALIGNED,
                aligned_tokens=tokens,
                synthesized_turns=[turn],
                coverage_ratio=1.0,
                unaligned_token_count=0,
                ambiguous_token_count=0,
            )

        # Case 3: Multiple speakers present, but acoustic forced alignment is required
        # to separate which sentence belongs to which speaker without word timestamps.
        # Mark tokens as AMBIGUOUS to prevent arbitrary speaker guessing.
        tokens = [
            AlignedToken(
                token=w,
                normalized_token=w.lower(),
                start_time_seconds=None,
                end_time_seconds=None,
                speaker_id=None,
                alignment_status=AlignmentStatus.AMBIGUOUS,
                notes="Multiple acoustic speakers detected; token-to-speaker boundary cannot be guessed without acoustic forced alignment.",
            )
            for w in words
        ]

        return AlignmentResult(
            recording_id=recording_id,
            diarization_id=diarization.id,
            provider=self.provider_name,
            model=self.model_name,
            status=AlignmentStatus.AMBIGUOUS,
            aligned_tokens=tokens,
            synthesized_turns=[],
            coverage_ratio=0.0,
            unaligned_token_count=0,
            ambiguous_token_count=len(tokens),
            error_detail="Acoustic forced alignment required to associate words with multiple speaker turns.",
        )
