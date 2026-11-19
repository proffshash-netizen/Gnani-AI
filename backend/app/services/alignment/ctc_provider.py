"""
CTC Forced Alignment Provider Implementation (Phase 4.9.5).

Uses Torchaudio's standard wav2vec2 CTC forced alignment bundle (WAV2VEC2_ASR_BASE_960H)
and torchaudio.functional.forced_align to determine word timestamps without altering the
authoritative Gnani Prisma transcript.
"""
from __future__ import annotations

import logging
from pathlib import Path
import re
import time
from typing import Any, List, Optional
import uuid

import numpy as np
import soundfile as sf
import torch
import torchaudio
import torchaudio.functional as F

from app.services.alignment.association import SpeakerAssociationConfig, SpeakerAssociationEngine
from app.services.alignment.evaluator import AlignmentQualityEvaluator
from app.services.alignment.provider import TranscriptAlignmentProvider
from app.services.alignment.schemas import (
    AlignedToken,
    AlignedTurn,
    AlignmentQualityMetrics,
    AlignmentResult,
    AlignmentStatus,
    SpeakerAssociationStatus,
)
from app.services.alignment.tokenizer import RawToken, TranscriptTokenizer
from app.services.diarization.schemas import DiarizationResult

logger = logging.getLogger(__name__)


class Wav2Vec2CtcAlignmentProvider(TranscriptAlignmentProvider):
    """
    Genuine forced alignment provider based on wav2vec2 CTC emissions and Viterbi alignment.
    """

    def __init__(self, device: str = "cpu") -> None:
        self._device = device
        self._bundle = None
        self._model = None
        self._labels = None
        self._dictionary = None
        self._is_loaded = False

    @property
    def provider_name(self) -> str:
        return "wav2vec2_ctc"

    @property
    def model_name(self) -> str:
        return "WAV2VEC2_ASR_BASE_960H"

    @property
    def is_operational(self) -> bool:
        return True

    def _ensure_model_loaded(self) -> None:
        if not self._is_loaded:
            try:
                self._bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
                self._model = self._bundle.get_model().to(self._device)
                self._model.eval()
                self._labels = self._bundle.get_labels()
                self._dictionary = {c: i for i, c in enumerate(self._labels)}
                self._is_loaded = True
                logger.info("Successfully loaded wav2vec2 CTC alignment model on %s", self._device)
            except Exception as exc:
                logger.error("Failed to load wav2vec2 CTC model: %s", exc)
                raise

    async def align_transcript_with_diarization(
        self,
        recording_id: uuid.UUID,
        raw_transcript: str,
        diarization: DiarizationResult,
        audio_path: Optional[Path] = None,
        config: Optional[dict[str, Any]] = None,
    ) -> AlignmentResult:
        start_time = time.perf_counter()

        # Step 1: Tokenize transcript while preserving exact character offsets
        raw_tokens = TranscriptTokenizer.tokenize(raw_transcript)
        if not raw_tokens:
            return AlignmentResult(
                recording_id=recording_id,
                diarization_id=diarization.id if diarization else None,
                provider=self.provider_name,
                model=self.model_name,
                status=AlignmentStatus.UNALIGNED,
                aligned_tokens=[],
                synthesized_turns=[],
                coverage_ratio=0.0,
                error_detail="Transcript is empty.",
            )

        # Check audio existence
        if audio_path is None or not Path(audio_path).is_file():
            # Graceful fallback: tokens unaligned with traceability preserved
            tokens = [
                AlignedToken(
                    token_index=rt.token_index,
                    token=rt.raw_text,
                    normalized_token=rt.normalized_text,
                    char_start=rt.char_start,
                    char_end=rt.char_end,
                    start_time_seconds=None,
                    end_time_seconds=None,
                    alignment_status=AlignmentStatus.UNALIGNED,
                    speaker_association_status=SpeakerAssociationStatus.UNASSIGNED,
                    notes="Audio file not accessible on disk.",
                )
                for rt in raw_tokens
            ]
            return AlignmentResult(
                recording_id=recording_id,
                diarization_id=diarization.id if diarization else None,
                provider=self.provider_name,
                model=self.model_name,
                status=AlignmentStatus.FAILED,
                aligned_tokens=tokens,
                unaligned_token_count=len(tokens),
                coverage_ratio=0.0,
                error_detail=f"Audio file not found: {audio_path}",
            )

        try:
            self._ensure_model_loaded()

            # Step 2: Load and preprocess audio
            waveform, sr = torchaudio.load(str(audio_path))
            if sr != self._bundle.sample_rate:
                waveform = torchaudio.functional.resample(waveform, sr, self._bundle.sample_rate)
            if waveform.shape[0] > 1:
                waveform = waveform.mean(dim=0, keepdim=True)
            waveform = waveform.to(self._device)

            total_frames = waveform.shape[1]
            audio_duration = total_frames / self._bundle.sample_rate

            # Step 3: Compute acoustic CTC emissions
            with torch.inference_mode():
                emissions, _ = self._model(waveform)
                emissions = torch.log_softmax(emissions, dim=-1)

            emission = emissions[0].cpu().detach()
            num_emission_frames = emission.shape[0]

            # Step 4: Prepare transcript tokens for CTC alignment
            token_list = []
            word_token_boundaries: List[tuple[int, int]] = [] # (start_idx_in_token_list, end_idx)

            for rt in raw_tokens:
                chars = [c for c in rt.normalized_text if c in self._dictionary]
                if not chars:
                    word_token_boundaries.append((-1, -1))
                    continue
                w_start = len(token_list)
                for c in chars:
                    token_list.append(self._dictionary[c])
                w_end = len(token_list)
                word_token_boundaries.append((w_start, w_end))
                # Add word delimiter '|'
                token_list.append(self._dictionary["|"])

            # Remove trailing '|' if present
            if token_list and token_list[-1] == self._dictionary["|"]:
                token_list.pop()

            token_tensor = torch.tensor(token_list, dtype=torch.int32)

            aligned_tokens: List[AlignedToken] = []

            if len(token_list) == 0 or len(token_list) >= num_emission_frames:
                # Transcript too long or empty
                logger.warning("Token list length (%d) incompatible with emission frames (%d)", len(token_list), num_emission_frames)
                for rt in raw_tokens:
                    aligned_tokens.append(
                        AlignedToken(
                            token_index=rt.token_index,
                            token=rt.raw_text,
                            normalized_token=rt.normalized_text,
                            char_start=rt.char_start,
                            char_end=rt.char_end,
                            start_time_seconds=None,
                            end_time_seconds=None,
                            alignment_status=AlignmentStatus.UNALIGNED,
                            speaker_association_status=SpeakerAssociationStatus.UNASSIGNED,
                            notes="Emission frames insufficient for token sequence length.",
                        )
                    )
            else:
                # Step 5: Execute Viterbi forced alignment
                alignments, scores = F.forced_align(
                    emission.unsqueeze(0),
                    token_tensor.unsqueeze(0),
                    blank=0,
                )
                alignment = alignments[0]
                score = scores[0]

                # Merge repeated frames into token spans
                token_spans = F.merge_tokens(alignment, score)

                # Ratio: frame index to seconds
                frame_to_sec = audio_duration / num_emission_frames

                # Map token spans back to each RawToken
                for rt, (w_start, w_end) in zip(raw_tokens, word_token_boundaries):
                    if w_start == -1 or w_end == -1 or w_start >= len(token_spans):
                        aligned_tokens.append(
                            AlignedToken(
                                token_index=rt.token_index,
                                token=rt.raw_text,
                                normalized_token=rt.normalized_text,
                                char_start=rt.char_start,
                                char_end=rt.char_end,
                                start_time_seconds=None,
                                end_time_seconds=None,
                                alignment_status=AlignmentStatus.UNALIGNED,
                                speaker_association_status=SpeakerAssociationStatus.UNASSIGNED,
                                notes="Token contained no acoustically alignable phonemes.",
                            )
                        )
                        continue

                    valid_end = min(w_end, len(token_spans))
                    if valid_end <= w_start:
                        aligned_tokens.append(
                            AlignedToken(
                                token_index=rt.token_index,
                                token=rt.raw_text,
                                normalized_token=rt.normalized_text,
                                char_start=rt.char_start,
                                char_end=rt.char_end,
                                start_time_seconds=None,
                                end_time_seconds=None,
                                alignment_status=AlignmentStatus.UNALIGNED,
                                speaker_association_status=SpeakerAssociationStatus.UNASSIGNED,
                            )
                        )
                        continue

                    spans_for_word = token_spans[w_start:valid_end]
                    first_span = spans_for_word[0]
                    last_span = spans_for_word[-1]

                    t_start = round(first_span.start * frame_to_sec, 3)
                    t_end = round(last_span.end * frame_to_sec, 3)

                    # Ensure strictly monotonic end > start
                    if t_end <= t_start:
                        t_end = round(t_start + 0.05, 3)

                    # Compute score confidence (exp of log prob score)
                    word_scores = [span.score for span in spans_for_word]
                    mean_score = sum(word_scores) / len(word_scores) if word_scores else -1.0
                    conf = round(float(np.exp(mean_score)), 3)
                    conf = max(0.0, min(1.0, conf))

                    aligned_tokens.append(
                        AlignedToken(
                            token_index=rt.token_index,
                            token=rt.raw_text,
                            normalized_token=rt.normalized_text,
                            char_start=rt.char_start,
                            char_end=rt.char_end,
                            start_time_seconds=t_start,
                            end_time_seconds=t_end,
                            alignment_status=AlignmentStatus.ALIGNED,
                            confidence=conf,
                        )
                    )

            # Step 6: Speaker-to-Word Association
            if diarization and diarization.segments:
                aligned_tokens = SpeakerAssociationEngine.associate_tokens_with_speakers(
                    tokens=aligned_tokens,
                    diarization=diarization,
                )
            else:
                for t in aligned_tokens:
                    t.speaker_id = None
                    t.speaker_association_status = SpeakerAssociationStatus.UNASSIGNED
                    t.notes = "No diarization segments provided for speaker association."

            # Step 7: Synthesize Speaker Turns from Continuous Tokens
            synthesized_turns = self._synthesize_turns(aligned_tokens)

            # Step 8: Alignment Quality Assessment
            final_status, quality_metrics = AlignmentQualityEvaluator.evaluate(
                tokens=aligned_tokens,
                audio_duration_seconds=audio_duration,
            )

            return AlignmentResult(
                recording_id=recording_id,
                diarization_id=diarization.id if diarization else None,
                provider=self.provider_name,
                model=self.model_name,
                status=final_status,
                aligned_tokens=aligned_tokens,
                synthesized_turns=synthesized_turns,
                coverage_ratio=quality_metrics.coverage_ratio,
                unaligned_token_count=quality_metrics.unaligned_tokens,
                ambiguous_token_count=quality_metrics.ambiguous_tokens,
                quality_metrics=quality_metrics,
                metadata={
                    "audio_duration_seconds": audio_duration,
                    "emission_frames": num_emission_frames,
                    "execution_time_ms": int((time.perf_counter() - start_time) * 1000),
                },
            )

        except Exception as exc:
            logger.error("CTC forced alignment failed: %s", exc, exc_info=True)
            # Fallback returning all tokens with UNALIGNED status
            fallback_tokens = [
                AlignedToken(
                    token_index=rt.token_index,
                    token=rt.raw_text,
                    normalized_token=rt.normalized_text,
                    char_start=rt.char_start,
                    char_end=rt.char_end,
                    start_time_seconds=None,
                    end_time_seconds=None,
                    alignment_status=AlignmentStatus.FAILED,
                    speaker_association_status=SpeakerAssociationStatus.UNASSIGNED,
                )
                for rt in raw_tokens
            ]
            return AlignmentResult(
                recording_id=recording_id,
                diarization_id=diarization.id if diarization else None,
                provider=self.provider_name,
                model=self.model_name,
                status=AlignmentStatus.FAILED,
                aligned_tokens=fallback_tokens,
                unaligned_token_count=len(fallback_tokens),
                coverage_ratio=0.0,
                error_detail=f"CTC Forced Alignment error: {type(exc).__name__}: {exc}",
            )

    @classmethod
    def _synthesize_turns(cls, tokens: List[AlignedToken]) -> List[AlignedTurn]:
        """Groups continuous aligned tokens from the same speaker into speaker turns."""
        turns: List[AlignedTurn] = []
        current_speaker: Optional[str] = None
        current_tokens: List[AlignedToken] = []
        turn_idx = 0

        for t in tokens:
            spk = t.speaker_id or "UNASSIGNED"
            if current_speaker is None:
                current_speaker = spk
                current_tokens.append(t)
            elif spk == current_speaker:
                current_tokens.append(t)
            else:
                # Emit turn
                valid_times = [tok.start_time_seconds for tok in current_tokens if tok.start_time_seconds is not None]
                start_sec = min(valid_times) if valid_times else 0.0
                end_times = [tok.end_time_seconds for tok in current_tokens if tok.end_time_seconds is not None]
                end_sec = max(end_times) if end_times else start_sec + 0.1
                turn_text = " ".join([tok.token for tok in current_tokens])
                is_ambig = any(tok.speaker_association_status == SpeakerAssociationStatus.AMBIGUOUS for tok in current_tokens)

                turns.append(
                    AlignedTurn(
                        turn_index=turn_idx,
                        speaker_id=current_speaker,
                        tokens=current_tokens,
                        start_time_seconds=start_sec,
                        end_time_seconds=end_sec,
                        transcript_text=turn_text,
                        is_ambiguous=is_ambig,
                    )
                )
                turn_idx += 1
                current_speaker = spk
                current_tokens = [t]

        if current_tokens:
            valid_times = [tok.start_time_seconds for tok in current_tokens if tok.start_time_seconds is not None]
            start_sec = min(valid_times) if valid_times else 0.0
            end_times = [tok.end_time_seconds for tok in current_tokens if tok.end_time_seconds is not None]
            end_sec = max(end_times) if end_times else start_sec + 0.1
            turn_text = " ".join([tok.token for tok in current_tokens])
            is_ambig = any(tok.speaker_association_status == SpeakerAssociationStatus.AMBIGUOUS for tok in current_tokens)

            turns.append(
                AlignedTurn(
                    turn_index=turn_idx,
                    speaker_id=current_speaker or "UNASSIGNED",
                    tokens=current_tokens,
                    start_time_seconds=start_sec,
                    end_time_seconds=end_sec,
                    transcript_text=turn_text,
                    is_ambiguous=is_ambig,
                )
            )

        return turns
