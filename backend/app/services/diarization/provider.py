"""
Speaker Diarization Provider Interface (Phase 4.8).

Defines the contract for acoustic speaker diarization engines.
Guarantees:
- Model-independent execution contract.
- Explicit unavailable handling when external models / credentials are unconfigured.
- Non-blocking execution semantics.
- Rejection of synthetic/fabricated speaker clusters.
"""
from __future__ import annotations

import abc
from pathlib import Path
from typing import Any, Optional
import uuid

from app.services.diarization.schemas import DiarizationResult, DiarizationStatus


class DiarizationProvider(abc.ABC):
    """
    Abstract interface for acoustic speaker diarization providers.
    """

    @property
    @abc.abstractmethod
    def provider_name(self) -> str:
        """Unique identifier of the diarization provider."""
        pass

    @property
    @abc.abstractmethod
    def model_name(self) -> str:
        """Name and version of the acoustic diarization model."""
        pass

    @property
    @abc.abstractmethod
    def is_operational(self) -> bool:
        """Returns True only if the provider has all local/remote dependencies configured and accessible."""
        pass

    @abc.abstractmethod
    async def diarize(
        self,
        recording_id: uuid.UUID,
        audio_path: Path,
        mime_type: str = "audio/wav",
        config: Optional[dict[str, Any]] = None,
    ) -> DiarizationResult:
        """
        Executes speaker diarization on audio file.
        Returns DiarizationResult with explicit status.
        """
        pass


class UnavailableDiarizationProvider(DiarizationProvider):
    """
    Default provider when pyannote or alternative diarization models are unconfigured or unavailable.
    Explicitly reports UNAVAILABLE status without fabricating synthetic speaker segments.
    """

    def __init__(
        self,
        provider_name: str = "unavailable",
        model_name: str = "none",
        reason: str = "No speaker diarization engine is configured or active.",
    ) -> None:
        self._provider_name = provider_name
        self._model_name = model_name
        self._reason = reason

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def is_operational(self) -> bool:
        return False

    async def diarize(
        self,
        recording_id: uuid.UUID,
        audio_path: Path,
        mime_type: str = "audio/wav",
        config: Optional[dict[str, Any]] = None,
    ) -> DiarizationResult:
        return DiarizationResult(
            recording_id=recording_id,
            provider=self.provider_name,
            model=self.model_name,
            status=DiarizationStatus.UNAVAILABLE,
            speaker_count=None,
            segments=[],
            has_overlapping_speech=False,
            error_detail=self._reason,
        )
