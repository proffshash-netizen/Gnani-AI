"""
Audio file storage & validation service.

Enforces deep audio validation:
1. File signature (magic bytes) inspection to combat MIME spoofing.
2. Codec & container header decoding via soundfile and mutagen.
3. Strict rejection of corrupted, truncated, or unparsable audio streams.
4. Server-generated UUID filenames with strictly determined extensions.
5. Strict path traversal prevention.
6. Enforcing a 100 MB maximum size limit during streaming chunks.
7. Cleanup of incomplete or rejected files.
"""
from __future__ import annotations

import io
import uuid
from pathlib import Path
from typing import Tuple

import aiofiles
from fastapi import UploadFile

from app.config import settings

# 100 MB hard limit preserved
MAX_FILE_SIZE_BYTES: int = 100 * 1024 * 1024

# Mapping of verified canonical MIME types to safe extension and signature detectors
MIME_TO_EXTENSION: dict[str, str] = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/ogg": ".ogg",
    "audio/webm": ".webm",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
}

ALLOWED_MIME_TYPES: frozenset[str] = frozenset(MIME_TO_EXTENSION.keys())


class StorageError(Exception):
    """Raised when an audio upload violates storage, format, or size policies."""


class AudioValidationError(StorageError):
    """Raised when audio content fails signature verification or decoding."""


def detect_file_signature(header: bytes) -> str | None:
    """
    Inspect the raw leading magic bytes of a file to determine the true audio container format.
    Prevents MIME-spoofing attacks (e.g. executable or shell script masquerading as audio).
    """
    if len(header) < 12:
        return None

    # RIFF container (WAV)
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "audio/wav"

    # FLAC magic bytes: fLaC
    if header.startswith(b"fLaC"):
        return "audio/flac"

    # Ogg container: OggS
    if header.startswith(b"OggS"):
        return "audio/ogg"

    # Matroska / WebM container: \x1a\x45\xdf\xa3
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"

    # MP4 / M4A: ISO base media file format (contains ftyp at offset 4)
    if len(header) >= 8 and header[4:8] == b"ftyp":
        return "audio/mp4"

    # MP3 ID3v2 container: ID3
    if header.startswith(b"ID3"):
        return "audio/mpeg"

    # MP3 raw sync frame: 11 bits set (0xFF 0xFB, 0xFF 0xF3, 0xFF 0xF2, etc.)
    if header[0] == 0xFF and (header[1] & 0xE0) == 0xE0:
        return "audio/mpeg"

    return None


def verify_audio_decodability(file_path: Path, detected_mime: str) -> None:
    """
    Attempt to parse and decode the audio container using soundfile and mutagen.
    Rejects truncated, corrupted, or invalid audio streams.
    """
    # 1. First line validation via soundfile (WAV, FLAC, OGG, MP3)
    try:
        import soundfile as sf
        info = sf.info(str(file_path))
        if info.frames <= 0 or info.samplerate <= 0:
            raise AudioValidationError("Audio stream contains no decodable frames or invalid sample rate.")
        return
    except Exception as sf_err:
        # If soundfile fails or doesn't support the container (like m4a/webm), fallback to mutagen
        pass

    # 2. Second line validation via mutagen for container/audio stream integrity
    try:
        import mutagen
        audio = mutagen.File(str(file_path))
        if audio is None or audio.info is None:
            raise AudioValidationError("Audio stream metadata or header is corrupted/unreadable.")
        if getattr(audio.info, "length", 0) <= 0:
            raise AudioValidationError("Audio stream has invalid or zero duration.")
    except Exception as mut_err:
        raise AudioValidationError(
            f"Audio validation failed: Unable to decode or verify audio stream integrity ({mut_err})."
        ) from mut_err


async def save_upload(file: UploadFile) -> Tuple[str, int, str]:
    """
    Persist and validate an uploaded audio file securely to disk.

    Returns
    -------
    stored_path : str
        Resolved absolute path to the verified audio file.
    file_size_bytes : int
        Total bytes written.
    detected_mime : str
        Verified MIME type determined by signature inspection.

    Raises
    ------
    StorageError / AudioValidationError
        If MIME type is disallowed, magic bytes mismatch, file exceeds size limit,
        or decoding fails.
    """
    client_content_type = (file.content_type or "").lower().strip()
    if client_content_type not in MIME_TO_EXTENSION:
        raise StorageError(
            f"Unsupported or invalid audio format declaration '{client_content_type}'. "
            f"Allowed formats: {', '.join(sorted(ALLOWED_MIME_TYPES))}"
        )

    # Prepare storage directory
    base_dir = Path(settings.upload_dir).resolve()
    base_dir.mkdir(parents=True, exist_ok=True)

    # Initial temporary destination
    temp_filename = f"tmp_{uuid.uuid4().hex}.bin"
    dest_path = (base_dir / temp_filename).resolve()

    # Path traversal check on base directory
    try:
        dest_path.relative_to(base_dir)
    except ValueError as exc:
        raise StorageError("Invalid storage path destination.") from exc

    written = 0
    header_bytes = bytearray()
    HEADER_SAMPLE_SIZE = 1024

    try:
        async with aiofiles.open(dest_path, "wb") as out:
            while chunk := await file.read(1024 * 256):  # 256 KB chunks
                written += len(chunk)
                if written > MAX_FILE_SIZE_BYTES:
                    raise StorageError(
                        f"File size exceeds the maximum limit of {MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB."
                    )
                if len(header_bytes) < HEADER_SAMPLE_SIZE:
                    needed = HEADER_SAMPLE_SIZE - len(header_bytes)
                    header_bytes.extend(chunk[:needed])
                await out.write(chunk)

        if written == 0:
            raise AudioValidationError("Uploaded audio file is empty (0 bytes).")

        # ── Step 1: Deep magic bytes / file signature inspection ─────────────
        detected_mime = detect_file_signature(bytes(header_bytes))
        if not detected_mime:
            raise AudioValidationError(
                "Audio signature verification failed: File header does not match any allowed audio container."
            )

        # Ensure declared MIME matches or is compatible with detected signature
        wav_family = {"audio/wav", "audio/x-wav"}
        flac_family = {"audio/flac", "audio/x-flac"}
        mp4_family = {"audio/mp4", "audio/x-m4a"}

        compatible = (
            (client_content_type == detected_mime)
            or (client_content_type in wav_family and detected_mime in wav_family)
            or (client_content_type in flac_family and detected_mime in flac_family)
            or (client_content_type in mp4_family and detected_mime in mp4_family)
        )
        if not compatible:
            raise AudioValidationError(
                f"MIME type mismatch: Declared as '{client_content_type}' but signature detected as '{detected_mime}'."
            )

        # ── Step 2: Validate audio decodability & stream integrity ─────────────
        verify_audio_decodability(dest_path, detected_mime)

        # ── Step 3: Rename to final server-generated UUID path with safe extension
        canonical_ext = MIME_TO_EXTENSION[detected_mime]
        final_filename = f"{uuid.uuid4().hex}{canonical_ext}"
        final_path = (base_dir / final_filename).resolve()
        dest_path.rename(final_path)

        return str(final_path), written, detected_mime

    except Exception:
        # Guarantee incomplete or rejected file removal on any failure
        dest_path.unlink(missing_ok=True)
        raise
