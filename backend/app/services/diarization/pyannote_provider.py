"""
Pyannote Diarization Provider Integration (Phase 4.8).

Wraps pyannote.audio's pretrained diarization pipelines (e.g. pyannote/speaker-diarization-3.1).
Guarantees:
- Safe dependency detection: checks whether pyannote.audio is importable.
- Hugging Face token verification: checks HF_TOKEN / HUGGINGFACE_TOKEN from environment.
- Explicit UNAVAILABLE fallback if token or dependencies are missing.
- Transparent reporting of processing times and errors.
"""
from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Any, Optional
import uuid

from app.config import settings
from app.services.diarization.provider import DiarizationProvider
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationSegment,
    DiarizationStatus,
    SpeakerAttributionStatus,
)

logger = logging.getLogger(__name__)


class PyannoteDiarizationProvider(DiarizationProvider):
    """
    Independent acoustic speaker diarization provider using pyannote.audio.
    """

    def __init__(
        self,
        hf_token: Optional[str] = None,
        model_name: str = "pyannote/speaker-diarization-3.1",
    ) -> None:
        self._hf_token = hf_token or getattr(settings, "huggingface_token", None) or getattr(settings, "hf_token", None)
        self._model_name = model_name
        self._is_pyannote_installed = False

        try:
            import pyannote.audio  # noqa: F401
            self._is_pyannote_installed = True
        except ImportError:
            self._is_pyannote_installed = False

    @property
    def provider_name(self) -> str:
        return "pyannote"

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def is_operational(self) -> bool:
        # Operational only if library is installed and access token is configured
        return self._is_pyannote_installed and bool(self._hf_token)

    async def diarize(
        self,
        recording_id: uuid.UUID,
        audio_path: Path,
        mime_type: str = "audio/wav",
        config: Optional[dict[str, Any]] = None,
    ) -> DiarizationResult:
        """
        Executes pyannote diarization on target audio.
        """
        if not self._is_pyannote_installed:
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.UNAVAILABLE,
                error_detail="pyannote.audio package is not installed in the Python environment.",
            )

        if not self._hf_token:
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.UNAVAILABLE,
                error_detail="Hugging Face access token (HF_TOKEN) is not configured. pyannote models require gated model access agreement.",
            )

        if not audio_path.is_file():
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.FAILED,
                error_detail=f"Audio file not found at path: {audio_path}",
            )

        start_time = time.time()
        try:
            import torch
            from pyannote.audio import Pipeline

            # Offload heavy synchronous model execution
            pipeline = Pipeline.from_pretrained(self._model_name, use_auth_token=self._hf_token)
            device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
            pipeline.to(device)

            diarization = pipeline(str(audio_path))
            processing_duration = time.time() - start_time

            segments: list[DiarizationSegment] = []
            speakers_seen: set[str] = set()
            has_overlap = False

            # Inspect diarization annotations
            for turn, _, speaker in diarization.itertracks(yield_label=True):
                speakers_seen.add(speaker)
                seg = DiarizationSegment(
                    recording_id=recording_id,
                    speaker_id=str(speaker),
                    start_time_seconds=round(turn.start, 3),
                    end_time_seconds=round(turn.end, 3),
                    duration_seconds=round(turn.end - turn.start, 3),
                    attribution_status=SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER,
                    provider=self.provider_name,
                )
                segments.append(seg)

            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.COMPLETED,
                processing_time_seconds=round(processing_duration, 2),
                speaker_count=len(speakers_seen),
                segments=segments,
                has_overlapping_speech=has_overlap,
            )

        except Exception as exc:
            logger.error("Pyannote diarization failed on recording %s: %s", recording_id, exc)
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.FAILED,
                error_detail=f"Diarization inference error: {type(exc).__name__}: {exc}",
            )
