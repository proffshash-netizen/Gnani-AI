import io
from pathlib import Path
import pytest
from fastapi import UploadFile

from app.services.storage import (
    AudioValidationError,
    StorageError,
    detect_file_signature,
    save_upload,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.mark.asyncio
async def test_disallowed_mime_type_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path))

    fake_file = UploadFile(
        file=io.BytesIO(b"executable content"),
        filename="exploit.exe",
        headers={"content-type": "application/x-dosexec"},
    )

    with pytest.raises(StorageError) as excinfo:
        await save_upload(fake_file)

    assert "Unsupported or invalid audio format declaration" in str(excinfo.value)


@pytest.mark.asyncio
async def test_mime_spoofing_rejected(tmp_path, monkeypatch):
    """
    Test defense against MIME spoofing:
    A shell script or executable pretending to be audio/wav with fake extension.
    Must be rejected by file signature inspection.
    """
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path))

    spoofed_file = UploadFile(
        file=io.BytesIO(b"#!/bin/bash\necho 'malicious command'\n"),
        filename="legit_recording.wav",
        headers={"content-type": "audio/wav"},
    )

    with pytest.raises(AudioValidationError) as excinfo:
        await save_upload(spoofed_file)

    assert "Audio signature verification failed" in str(excinfo.value)
    # Ensure temporary file is removed
    assert len(list(tmp_path.glob("*"))) == 0


@pytest.mark.asyncio
async def test_corrupted_audio_rejected(tmp_path, monkeypatch):
    """
    Test defense against corrupted audio:
    A file having 'RIFF....WAVE' magic header but corrupted/truncated payload that cannot be decoded.
    """
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path))

    # Incomplete / damaged RIFF header without valid chunks
    corrupted_bytes = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00corrupted_truncated_stream"
    corrupted_file = UploadFile(
        file=io.BytesIO(corrupted_bytes),
        filename="corrupted.wav",
        headers={"content-type": "audio/wav"},
    )

    with pytest.raises(AudioValidationError):
        await save_upload(corrupted_file)

    # Temporary file must be cleaned up
    assert len(list(tmp_path.glob("*"))) == 0


@pytest.mark.asyncio
async def test_valid_audio_persisted_with_safe_uuid_and_extension(tmp_path, monkeypatch):
    """
    Test that real, decodable audio is saved under a server-generated UUID
    and client path traversal characters are neutralized.
    """
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path))

    valid_wav_path = FIXTURES_DIR / "valid_sample.wav"
    assert valid_wav_path.exists()
    audio_bytes = valid_wav_path.read_bytes()

    traversal_filename = "../../../etc/passwd.exe.wav"
    upload = UploadFile(
        file=io.BytesIO(audio_bytes),
        filename=traversal_filename,
        headers={"content-type": "audio/wav"},
    )

    saved_path, size, verified_mime = await save_upload(upload)

    # 1. Stored inside upload directory
    assert str(tmp_path) in saved_path
    # 2. Extension is canonical .wav
    assert saved_path.endswith(".wav")
    # 3. Filename is clean UUID, traversal names completely stripped
    assert "passwd" not in saved_path
    assert verified_mime == "audio/wav"
    assert size == len(audio_bytes)
    assert Path(saved_path).exists()


@pytest.mark.asyncio
async def test_oversized_audio_rejected_and_cleaned_up(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path))
    monkeypatch.setattr("app.services.storage.MAX_FILE_SIZE_BYTES", 50)

    upload = UploadFile(
        file=io.BytesIO(b"0" * 200),
        filename="oversized.wav",
        headers={"content-type": "audio/wav"},
    )

    with pytest.raises(StorageError) as excinfo:
        await save_upload(upload)

    assert "exceeds the maximum limit" in str(excinfo.value)
    # Cleaned up immediately
    assert len(list(tmp_path.glob("*"))) == 0
