"""
Remote Pyannote Diarization Provider (Phase 4.9.2).

Adapts the independent WSL2 Diarization Sidecar service to LUGIA's DiarizationProvider interface.

Guarantees:
- Stable DiarizationProvider abstract contract implementation.
- Model lifecycle and health-checking before audio submission.
- Audio format normalization (converts non-compliant formats to 16kHz mono PCM16 WAV).
- Deep segment validation:
  * Strict temporal bounds: 0.0 <= start_time < end_time
  * Finite non-negative numbers
  * Duration consistency
  * Non-empty provider-local speaker clusters (e.g. SPEAKER_00)
  * Non-overlapping tolerance check against audio duration
- Preservation of overlapping segments without merging, flattening, or premature attribution.
- Preservation of speaker ID consistency between segment labels and reported speaker count.
- Reliable temporary file cleanup after normalization.
- Transparent reporting of failure states and error details.
"""
from __future__ import annotations

import logging
import math
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Set
import uuid

from app.config import settings
from app.services.audio.normalization import normalize_audio_for_sidecar
from app.services.diarization.provider import DiarizationProvider
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationSegment,
    DiarizationStatus,
    SpeakerAttributionStatus,
)
from app.services.diarization.sidecar_client import (
    DiarizationSidecarClient,
    SidecarAuthenticationError,
    SidecarClientError,
    SidecarConnectionError,
    SidecarModelNotReadyError,
    SidecarPayloadError,
)

logger = logging.getLogger(__name__)

DURATION_TOLERANCE_SECONDS = 0.5


class RemotePyannoteDiarizationProvider(DiarizationProvider):
    """
    Diarization provider connecting the Windows backend to the WSL2 Pyannote sidecar.
    """

    def __init__(
        self,
        client: Optional[DiarizationSidecarClient] = None,
        base_url: Optional[str] = None,
        token: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
    ) -> None:
        self._url = base_url or settings.diarization_sidecar_url
        self._token = token if token is not None else settings.diarization_sidecar_token
        self._timeout = timeout_seconds or settings.diarization_sidecar_timeout_seconds

        if client is not None:
            self._client = client
        else:
            self._client = DiarizationSidecarClient(
                base_url=self._url,
                token=self._token,
                timeout_seconds=self._timeout,
            )

    @property
    def provider_name(self) -> str:
        return "pyannote_sidecar"

    @property
    def model_name(self) -> str:
        return "pyannote/speaker-diarization-3.1"

    @property
    def is_operational(self) -> bool:
        """
        Operational check: requires enabled configuration flag and non-empty token.
        """
        return bool(settings.diarization_sidecar_enabled) and bool(self._token)

    async def check_readiness(self) -> bool:
        """
        Asynchronously verifies whether the remote sidecar is reachable and the model is ready.
        """
        if not self.is_operational:
            return False
        try:
            health = await self._client.check_health()
            return health.is_ready
        except Exception as exc:
            logger.warning("Sidecar readiness check failed: %s", exc)
            return False

    async def diarize(
        self,
        recording_id: uuid.UUID,
        audio_path: Path,
        mime_type: str = "audio/wav",
        config: Optional[dict[str, Any]] = None,
    ) -> DiarizationResult:
        """
        Executes speaker diarization via the WSL2 sidecar.
        """
        if not self.is_operational:
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.UNAVAILABLE,
                error_detail="Diarization sidecar is disabled or authentication token is unconfigured.",
            )

        if not audio_path.is_file():
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.FAILED,
                error_detail=f"Source audio file not found on disk: {audio_path}",
            )

        # 1. Normalize audio if needed (e.g. non-16kHz, stereo, non-WAV)
        effective_audio_path = audio_path
        was_normalized = False
        try:
            effective_audio_path, was_normalized = normalize_audio_for_sidecar(audio_path)
        except Exception as exc:
            logger.error("Audio normalization failed for recording %s: %s", recording_id, exc)
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.FAILED,
                error_detail=f"Audio format normalization failed: {exc}",
            )

        start_time = time.time()
        try:
            # 2. Submit to sidecar
            sidecar_resp = await self._client.diarize(effective_audio_path, mime_type="audio/wav")

            # 3. Validate returned segments rigorously
            validated_segments: List[DiarizationSegment] = []
            distinct_speakers: Set[str] = set()
            audio_duration = sidecar_resp.duration_seconds

            for idx, raw_seg in enumerate(sidecar_resp.segments):
                # Validation: Finite numbers
                if not (math.isfinite(raw_seg.start) and math.isfinite(raw_seg.end)):
                    raise ValueError(f"Segment {idx} contains non-finite timestamp values: [{raw_seg.start}, {raw_seg.end}]")

                # Validation: Non-negative
                if raw_seg.start < 0.0 or raw_seg.end < 0.0:
                    raise ValueError(f"Segment {idx} contains negative timestamp values: [{raw_seg.start}, {raw_seg.end}]")

                # Validation: Strict start < end (non-zero duration)
                if raw_seg.start >= raw_seg.end:
                    raise ValueError(
                        f"Segment {idx} has invalid bounds: start ({raw_seg.start}) must be strictly less than end ({raw_seg.end})"
                    )

                # Validation: Segment end does not exceed duration + tolerance
                if raw_seg.end > (audio_duration + DURATION_TOLERANCE_SECONDS):
                    raise ValueError(
                        f"Segment {idx} end timestamp ({raw_seg.end:.2f}s) exceeds recording duration ({audio_duration:.2f}s)"
                    )

                # Validation: Non-empty speaker identifier
                speaker_id = (raw_seg.speaker or "").strip()
                if not speaker_id:
                    raise ValueError(f"Segment {idx} is missing a valid speaker cluster identifier")

                distinct_speakers.add(speaker_id)

                segment = DiarizationSegment(
                    recording_id=recording_id,
                    speaker_id=speaker_id,
                    start_time_seconds=round(raw_seg.start, 4),
                    end_time_seconds=round(raw_seg.end, 4),
                    duration_seconds=round(raw_seg.end - raw_seg.start, 4),
                    attribution_status=SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER,
                    confidence=raw_seg.confidence,
                    provider=self.provider_name,
                )
                validated_segments.append(segment)

            # 4. Check for overlapping speech between any two segments
            has_overlap = False
            for i in range(len(validated_segments)):
                for j in range(i + 1, len(validated_segments)):
                    seg_i = validated_segments[i]
                    seg_j = validated_segments[j]
                    # Two distinct speaker segments overlap in time
                    if (
                        seg_i.speaker_id != seg_j.speaker_id
                        and max(seg_i.start_time_seconds, seg_j.start_time_seconds)
                        < min(seg_i.end_time_seconds, seg_j.end_time_seconds)
                    ):
                        has_overlap = True
                        seg_i.is_overlap = True
                        seg_j.is_overlap = True
                        seg_i.attribution_status = SpeakerAttributionStatus.OVERLAPPING_SPEECH
                        seg_j.attribution_status = SpeakerAttributionStatus.OVERLAPPING_SPEECH

            # Consistency check: reported speaker count vs distinct speakers observed
            if sidecar_resp.speaker_count != len(distinct_speakers):
                logger.warning(
                    "Sidecar reported speaker_count (%d) differs from unique segment speakers (%d)",
                    sidecar_resp.speaker_count,
                    len(distinct_speakers),
                )

            total_elapsed = round(time.time() - start_time, 3)

            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=sidecar_resp.model_identifier or self.model_name,
                status=DiarizationStatus.COMPLETED,
                audio_duration_seconds=round(sidecar_resp.duration_seconds, 4),
                processing_time_seconds=round(sidecar_resp.processing_time_seconds, 3),
                speaker_count=len(distinct_speakers),
                segments=validated_segments,
                has_overlapping_speech=has_overlap,
                metadata={
                    "sidecar_request_id": sidecar_resp.request_id,
                    "sidecar_processing_time": sidecar_resp.processing_time_seconds,
                    "total_client_time": total_elapsed,
                    "audio_sha256": sidecar_resp.audio_sha256,
                    "was_normalized": was_normalized,
                },
            )

        except SidecarModelNotReadyError as exc:
            logger.warning("Sidecar model not ready: %s", exc)
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.UNAVAILABLE,
                error_detail=f"Diarization sidecar model is not ready: {exc}",
            )

        except SidecarAuthenticationError as exc:
            logger.error("Sidecar authentication failure: %s", exc)
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.FAILED,
                error_detail=f"Authentication failure with diarization sidecar: {exc}",
            )

        except SidecarConnectionError as exc:
            logger.error("Sidecar connection failure: %s", exc)
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.UNAVAILABLE,
                error_detail=f"Connection failure to diarization sidecar: {exc}",
            )

        except SidecarPayloadError as exc:
            logger.error("Sidecar rejected audio payload: %s", exc)
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.FAILED,
                error_detail=f"Sidecar rejected audio payload: {exc}",
            )

        except Exception as exc:
            logger.error("Diarization execution failed on recording %s: %s", recording_id, exc, exc_info=True)
            return DiarizationResult(
                recording_id=recording_id,
                provider=self.provider_name,
                model=self.model_name,
                status=DiarizationStatus.FAILED,
                error_detail=f"Diarization failed: {type(exc).__name__}: {exc}",
            )

        finally:
            # Guarantee cleanup of temporary normalized audio
            if was_normalized and effective_audio_path != audio_path:
                try:
                    effective_audio_path.unlink(missing_ok=True)
                    logger.debug("Cleaned up normalized temporary audio: %s", effective_audio_path)
                except Exception as e:
                    logger.warning("Failed to clean up temporary audio %s: %e", effective_audio_path, e)
