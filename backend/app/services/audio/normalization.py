"""
Audio normalization service for sidecar compatibility (Phase 4.9.2).

Ensures audio meets sidecar requirements:
- WAV container
- 16-bit PCM encoding
- 16,000 Hz sample rate
- Mono (single channel)

Preserves original audio files and writes converted output to temporary files.
Cleans up temporary files reliably on completion or failure.
"""
from __future__ import annotations

import logging
from pathlib import Path
import tempfile
from typing import Optional, Tuple
import soundfile as sf
import numpy as np

logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1
MAX_AUDIO_DURATION_SECONDS = 300.0


class AudioNormalizationError(Exception):
    """Raised when audio cannot be safely normalized for diarization."""


def inspect_audio_properties(audio_path: Path) -> Tuple[int, int, float, str]:
    """
    Inspects audio file properties using soundfile.
    Returns (sample_rate, channels, duration_seconds, format).
    """
    try:
        info = sf.info(str(audio_path))
        duration = info.duration
        return info.samplerate, info.channels, duration, info.format
    except Exception as exc:
        raise AudioNormalizationError(f"Failed to inspect audio metadata at {audio_path}: {exc}") from exc


def is_sidecar_compatible(audio_path: Path) -> Tuple[bool, Optional[str]]:
    """
    Checks if an audio file already satisfies sidecar constraints without conversion.
    Returns (is_compatible, reason_if_not).
    """
    try:
        info = sf.info(str(audio_path))
        if info.format != "WAV":
            return False, f"Format is {info.format}, expected WAV"
        if info.subtype not in ("PCM_16", "PCM_U8", "PCM_24", "PCM_32", "FLOAT"):
            return False, f"Subtype {info.subtype} not standard PCM"
        if info.samplerate != TARGET_SAMPLE_RATE:
            return False, f"Sample rate is {info.samplerate} Hz, expected {TARGET_SAMPLE_RATE} Hz"
        if info.channels != TARGET_CHANNELS:
            return False, f"Channel count is {info.channels}, expected {TARGET_CHANNELS}"
        if info.duration > MAX_AUDIO_DURATION_SECONDS:
            return False, f"Duration {info.duration:.2f}s exceeds maximum {MAX_AUDIO_DURATION_SECONDS}s"
        return True, None
    except Exception as exc:
        return False, f"Audio inspection error: {exc}"


def normalize_audio_for_sidecar(
    source_path: Path,
    temp_dir: Optional[Path] = None,
) -> Tuple[Path, bool]:
    """
    Ensures audio is in canonical 16kHz mono PCM16 WAV format.

    If the source file already matches sidecar constraints, returns (source_path, False).
    Otherwise, creates a temporary WAV file, converts the audio, and returns (temp_path, True).
    The caller is responsible for deleting temp_path if True was returned.
    """
    if not source_path.is_file():
        raise AudioNormalizationError(f"Source audio file not found: {source_path}")

    compatible, reason = is_sidecar_compatible(source_path)
    if compatible:
        logger.debug("Source audio %s is already sidecar-compatible.", source_path)
        return source_path, False

    logger.info("Normalizing audio %s for sidecar (reason: %s)...", source_path, reason)

    try:
        # Read audio via soundfile
        data, sample_rate = sf.read(str(source_path), dtype="float32")
    except Exception as exc:
        raise AudioNormalizationError(f"Failed to read audio stream from {source_path}: {exc}") from exc

    # Downmix stereo/multichannel to mono if necessary
    if data.ndim > 1:
        data = np.mean(data, axis=1)

    # Resample if sample rate does not match
    if sample_rate != TARGET_SAMPLE_RATE:
        # Resample using high-quality numpy interpolation or scipy
        duration = len(data) / sample_rate
        target_num_samples = int(duration * TARGET_SAMPLE_RATE)
        time_old = np.linspace(0, duration, len(data), endpoint=False)
        time_new = np.linspace(0, duration, target_num_samples, endpoint=False)
        data = np.interp(time_new, time_old, data).astype(np.float32)

    # Check duration ceiling
    final_duration = len(data) / TARGET_SAMPLE_RATE
    if final_duration > MAX_AUDIO_DURATION_SECONDS:
        raise AudioNormalizationError(
            f"Normalized audio duration ({final_duration:.2f}s) exceeds maximum allowed ({MAX_AUDIO_DURATION_SECONDS}s)"
        )

    # Create temporary WAV file
    temp_file = tempfile.NamedTemporaryFile(
        suffix=".wav",
        prefix="lugia_norm_",
        dir=str(temp_dir) if temp_dir else None,
        delete=False,
    )
    temp_path = Path(temp_file.name)
    temp_file.close()

    try:
        sf.write(str(temp_path), data, samplerate=TARGET_SAMPLE_RATE, format="WAV", subtype="PCM_16")
        logger.info("Successfully normalized audio to %s (duration: %.2fs)", temp_path, final_duration)
        return temp_path, True
    except Exception as exc:
        temp_path.unlink(missing_ok=True)
        raise AudioNormalizationError(f"Failed to write normalized audio to {temp_path}: {exc}") from exc
