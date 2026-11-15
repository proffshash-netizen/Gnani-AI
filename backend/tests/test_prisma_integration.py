"""
Tests for Gnani Prisma v3.0 Speech-to-Text Integration.

Covers Task 7 requirements:
- Missing credentials handling.
- Invalid credentials (401/403).
- Provider unavailable (service disabled).
- API timeout handling.
- Rate limiting (429).
- Malformed API response.
- Invalid transcript response (missing transcript field).
- Successful transcription with genuine provider response format.
- Consent gating (ineligible consent cannot transcribe).
- Transcription persistence in MySQL.
- Duplicate transcription handling (idempotency).
- Failure recovery (recording marked FAILED with error detail).

DISCLAIMER: Mocked HTTP responses are used strictly for software unit and integration
testing. They are clearly labeled as tests, never as actual Gnani model results or
performance evaluations.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch
import uuid
import pytest
import pytest_asyncio
import httpx
from httpx import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.models.consent import Consent, ParticipantConsentStatus
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription
from app.services.gnani.client import (
    GnaniAPIError,
    GnaniAuthenticationError,
    GnaniConfigurationError,
    GnaniRateLimitError,
    GnaniServiceDisabledError,
    GnaniTimeoutError,
)
from app.services.gnani.prisma import (
    PrismaService,
    PrismaTranscriptionError,
    PrismaTranscriptionResult,
)


@pytest.fixture
def dummy_audio_file(tmp_path: Path) -> Path:
    """Creates a temporary dummy audio file on disk for file existence checks."""
    audio_file = tmp_path / "sample_voice.wav"
    audio_file.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00D\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00")
    return audio_file


# ── 1. Unit Tests for PrismaService ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_prisma_disabled_by_default_raises_disabled_error(dummy_audio_file):
    """When GNANI_PRISMA_ENABLED is false, transcribe() must fail fast with GnaniServiceDisabledError."""
    with patch.object(settings, "gnani_prisma_enabled", False):
        service = PrismaService()
        assert not service.is_enabled
        with pytest.raises(GnaniServiceDisabledError) as exc_info:
            await service.transcribe(str(dummy_audio_file))
        assert "disabled" in str(exc_info.value).lower()


@pytest.mark.asyncio
async def test_prisma_missing_credentials_raises_configuration_error(dummy_audio_file):
    """When enabled but missing API key or base URL, PrismaService must raise GnaniConfigurationError."""
    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch.object(settings, "gnani_prisma_api_key", ""), \
         patch.object(settings, "gnani_api_key", ""):
        service = PrismaService(api_key="", base_url="https://api.vachana.ai")
        with pytest.raises(GnaniConfigurationError) as exc_info:
            await service.transcribe(str(dummy_audio_file))
        assert "API key is missing" in str(exc_info.value)


@pytest.mark.asyncio
async def test_prisma_missing_audio_file_raises_filenotfound():
    """Non-existent audio path must raise FileNotFoundError before making any HTTP call."""
    with patch.object(settings, "gnani_prisma_enabled", True):
        service = PrismaService(api_key="test_key", base_url="https://api.vachana.ai")
        with pytest.raises(FileNotFoundError):
            await service.transcribe("non_existent_audio_file_12345.wav")


@pytest.mark.asyncio
async def test_prisma_authentication_failure_raises_auth_error(dummy_audio_file):
    """Mocked 401 response from Gnani API raises GnaniAuthenticationError."""
    mock_response = Response(
        status_code=401,
        content=json.dumps({"detail": {"error_code": "INVALID_API_KEY", "message": "Invalid API key provided."}}),
        headers={"content-type": "application/json"},
    )

    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        service = PrismaService(api_key="invalid_key", base_url="https://api.vachana.ai")

        with pytest.raises(GnaniAuthenticationError) as exc_info:
            await service.transcribe(str(dummy_audio_file))
        assert "401" in str(exc_info.value)
        assert "Invalid API key" in str(exc_info.value)


@pytest.mark.asyncio
async def test_prisma_rate_limit_raises_rate_limit_error(dummy_audio_file):
    """Mocked 429 response from Gnani API raises GnaniRateLimitError."""
    mock_response = Response(
        status_code=429,
        content=json.dumps({"detail": {"error_code": "RATE_LIMITED", "message": "Only 1 active request is allowed."}}),
        headers={"content-type": "application/json"},
    )

    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        service = PrismaService(api_key="test_key", base_url="https://api.vachana.ai")

        with pytest.raises(GnaniRateLimitError) as exc_info:
            await service.transcribe(str(dummy_audio_file))
        assert "rate limit exceeded" in str(exc_info.value).lower()


@pytest.mark.asyncio
async def test_prisma_timeout_handling(dummy_audio_file):
    """Timeout during Gnani API request raises GnaniTimeoutError."""
    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch("httpx.AsyncClient.post", side_effect=httpx.ReadTimeout("Read timed out")):
        service = PrismaService(api_key="test_key", base_url="https://api.vachana.ai")

        with pytest.raises(GnaniTimeoutError) as exc_info:
            await service.transcribe(str(dummy_audio_file))
        assert "timed out" in str(exc_info.value).lower()


@pytest.mark.asyncio
async def test_prisma_malformed_json_response_raises_error(dummy_audio_file):
    """Mocked HTTP 200 response with invalid JSON body raises PrismaTranscriptionError."""
    mock_response = Response(
        status_code=200,
        content=b"<html>Internal Server Error Gateway</html>",
        headers={"content-type": "text/html"},
    )

    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        service = PrismaService(api_key="test_key", base_url="https://api.vachana.ai")

        with pytest.raises(PrismaTranscriptionError) as exc_info:
            await service.transcribe(str(dummy_audio_file))
        assert "Malformed JSON" in str(exc_info.value)


@pytest.mark.asyncio
async def test_prisma_missing_transcript_field_raises_error(dummy_audio_file):
    """Mocked HTTP 200 response missing 'transcript' field raises PrismaTranscriptionError."""
    mock_response = Response(
        status_code=200,
        content=json.dumps({"success": True, "request_id": "123", "processing_time": 0.5}),
        headers={"content-type": "application/json"},
    )

    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        service = PrismaService(api_key="test_key", base_url="https://api.vachana.ai")

        with pytest.raises(PrismaTranscriptionError) as exc_info:
            await service.transcribe(str(dummy_audio_file))
        assert "Invalid or missing 'transcript'" in str(exc_info.value)


@pytest.mark.asyncio
async def test_prisma_successful_response_parsing(dummy_audio_file):
    """Mocked genuine Gnani Prisma v3.0 response successfully validates and parses fields."""
    mock_body = {
        "success": True,
        "request_id": "req-abcd-1234",
        "transcript": "Transfer five thousand rupees immediately to account nine eight seven.",
        "model": "prisma-v3.0",
        "detected_language_code": "en-IN",
        "processing_time": 0.45,
        "end_to_end_latency": 0.52,
    }
    mock_response = Response(
        status_code=200,
        content=json.dumps(mock_body),
        headers={"content-type": "application/json"},
    )

    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response
        service = PrismaService(api_key="test_key", base_url="https://api.vachana.ai")

        result = await service.transcribe(str(dummy_audio_file))

        assert isinstance(result, PrismaTranscriptionResult)
        assert result.transcript == "Transfer five thousand rupees immediately to account nine eight seven."
        assert result.model == "prisma-v3.0"
        assert result.request_id == "req-abcd-1234"
        assert result.detected_language_code == "en-IN"
        assert result.processing_time == 0.45
        assert result.has_timestamps is False  # Explicitly indicates REST limitation
        assert result.has_diarization is False


# ── 2. Live MySQL Integration & Endpoint Pipeline Tests ───────────────────────

@pytest_asyncio.fixture
async def db_session():
    """Live MySQL session for endpoint and persistence integration tests."""
    engine = create_async_engine(settings.database_url, echo=False)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_recording_ids = []

    async with session_factory() as session:
        yield session, created_recording_ids

        # Cleanup
        for rec_id in created_recording_ids:
            try:
                rec = await session.get(Recording, rec_id)
                if rec:
                    await session.delete(rec)
                    await session.commit()
            except Exception:
                await session.rollback()

    await engine.dispose()


@pytest.mark.asyncio
async def test_endpoint_transcribe_consent_gating(db_session, dummy_audio_file):
    """Pending or unverified participant consent MUST block transcription."""
    from app.routers.recordings import transcribe_recording_endpoint
    from fastapi import HTTPException

    session, created_ids = db_session

    recording_id = uuid.uuid4()
    created_ids.append(recording_id)

    recording = Recording(
        id=recording_id,
        original_filename="pending_consent.wav",
        stored_path=str(dummy_audio_file),
        mime_type="audio/wav",
        file_size_bytes=1000,
        consent_given=True,
        status=RecordingStatus.PENDING,
    )
    session.add(recording)
    await session.flush()

    consent = Consent(
        recording_id=recording_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PENDING_CONSENT,  # Ineligible
        purpose="Test Gating",
    )
    session.add(consent)
    await session.commit()

    # Call endpoint directly with session
    with pytest.raises(HTTPException) as exc_info:
        await transcribe_recording_endpoint(recording_id=recording_id, db=session)

    assert exc_info.value.status_code == 403
    assert "ineligible" in exc_info.value.detail.lower()


@pytest.mark.asyncio
async def test_endpoint_transcription_persists_in_mysql(db_session, dummy_audio_file):
    """Successful Prisma transcription creates Transcription row and updates Recording status in MySQL."""
    from app.routers.recordings import transcribe_recording_endpoint

    session, created_ids = db_session

    recording_id = uuid.uuid4()
    created_ids.append(recording_id)

    recording = Recording(
        id=recording_id,
        original_filename="consent_eligible.wav",
        stored_path=str(dummy_audio_file),
        mime_type="audio/wav",
        file_size_bytes=1000,
        consent_given=True,
        status=RecordingStatus.PENDING,
    )
    session.add(recording)
    await session.flush()

    consent = Consent(
        recording_id=recording_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        purpose="Test Transcription Persistence",
    )
    session.add(consent)
    await session.commit()

    mock_body = {
        "success": True,
        "request_id": "gnani-req-555",
        "transcript": "Send two thousand rupees to merchant via UPI.",
        "model": "prisma-v3.0",
        "detected_language_code": "en-IN",
        "processing_time": 0.38,
    }
    mock_response = Response(status_code=200, content=json.dumps(mock_body), headers={"content-type": "application/json"})

    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch.object(settings, "gnani_prisma_api_key", "test_key"), \
         patch.object(settings, "gnani_prisma_endpoint", "https://api.vachana.ai"), \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = mock_response

        response_read = await transcribe_recording_endpoint(recording_id=recording_id, db=session)

        assert response_read.status == RecordingStatus.TRANSCRIBED
        assert response_read.transcription is not None
        assert response_read.transcription.raw_text == "Send two thousand rupees to merchant via UPI."

        # Verify directly in MySQL database
        trans_res = await session.execute(select(Transcription).where(Transcription.recording_id == recording_id))
        persisted_trans = trans_res.scalar_one_or_none()
        assert persisted_trans is not None
        assert persisted_trans.raw_text == "Send two thousand rupees to merchant via UPI."
        assert persisted_trans.gnani_response["model"] == "prisma-v3.0"


@pytest.mark.asyncio
async def test_endpoint_duplicate_transcription_is_idempotent(db_session, dummy_audio_file):
    """Calling transcribe on an already transcribed recording returns existing record without duplicate DB calls."""
    from app.routers.recordings import transcribe_recording_endpoint

    session, created_ids = db_session

    recording_id = uuid.uuid4()
    created_ids.append(recording_id)

    recording = Recording(
        id=recording_id,
        original_filename="already_done.wav",
        stored_path=str(dummy_audio_file),
        mime_type="audio/wav",
        file_size_bytes=1000,
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    session.add(recording)
    await session.flush()

    consent = Consent(
        recording_id=recording_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        purpose="Idempotency Test",
    )
    session.add(consent)
    transcription = Transcription(
        recording_id=recording_id,
        raw_text="Already transcribed text that must not be overwritten.",
        gnani_response={"cached": True},
    )
    session.add(transcription)
    await session.commit()

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        # Endpoint should not invoke Prisma HTTP client at all
        res = await transcribe_recording_endpoint(recording_id=recording_id, db=session)
        assert not mock_post.called
        assert res.transcription.raw_text == "Already transcribed text that must not be overwritten."


@pytest.mark.asyncio
async def test_endpoint_transcription_failure_recovery_marks_failed(db_session, dummy_audio_file):
    """When the API raises an error, recording status in MySQL is updated to FAILED with error detail."""
    from app.routers.recordings import transcribe_recording_endpoint
    from fastapi import HTTPException

    session, created_ids = db_session

    recording_id = uuid.uuid4()
    created_ids.append(recording_id)

    recording = Recording(
        id=recording_id,
        original_filename="failing_call.wav",
        stored_path=str(dummy_audio_file),
        mime_type="audio/wav",
        file_size_bytes=1000,
        consent_given=True,
        status=RecordingStatus.PENDING,
    )
    session.add(recording)
    await session.flush()

    consent = Consent(
        recording_id=recording_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        purpose="Failure Recovery Test",
    )
    session.add(consent)
    await session.commit()

    with patch.object(settings, "gnani_prisma_enabled", True), \
         patch.object(settings, "gnani_prisma_api_key", "test_key"), \
         patch.object(settings, "gnani_prisma_endpoint", "https://api.vachana.ai"), \
         patch("httpx.AsyncClient.post", side_effect=httpx.ConnectTimeout("Connect timeout")):

        with pytest.raises(HTTPException) as exc_info:
            await transcribe_recording_endpoint(recording_id=recording_id, db=session)

        assert exc_info.value.status_code == 504

        # Verify status in database was updated to FAILED
        updated_rec = await session.get(Recording, recording_id)
        assert updated_rec.status == RecordingStatus.FAILED
        assert "timed out" in updated_rec.error_detail.lower()
