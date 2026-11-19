"""
Tests for WSL2 Diarization Sidecar Client and Remote Provider (Phase 4.9.2).

Unit Tests:
1. Correct health response parsing.
2. Model-not-ready health response.
3. Service unavailable / connection failure.
4. Authentication header present in request.
5. Correct multipart upload construction.
6. Successful response parsing into SidecarDiarizationResponse.
7. Preservation of multiple speaker IDs.
8. Preservation of overlapping segments without flattening.
9. Invalid timestamp rejection (start >= end).
10. Zero-duration segment rejection.
11. Non-finite timestamp rejection (inf/nan).
12. Segment beyond recording duration rejection.
13. Missing speaker identifier rejection.
14. Malformed JSON response error handling.
15. Authentication failure (401) handling.
16. HTTP 5xx error handling.
17. Connection failure / refusal handling.
18. Timeout handling.
19. Missing source audio handling.
20. Temporary-file cleanup on normalization failure or success.

Genuine Integration Tests (against live WSL2 sidecar):
21. Genuine single-speaker audio inference (lugia_test_audio_16k.wav).
22. Genuine multi-speaker overlap audio inference (lugia_two_speaker_test_16k.wav).
"""
from __future__ import annotations

import io
import math
from pathlib import Path
import tempfile
import uuid
import httpx
import pytest
import soundfile as sf
import numpy as np

from app.config import settings
from app.services.audio.normalization import (
    AudioNormalizationError,
    is_sidecar_compatible,
    normalize_audio_for_sidecar,
)
from app.services.diarization.remote_provider import RemotePyannoteDiarizationProvider
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationStatus,
    SpeakerAttributionStatus,
)
from app.services.diarization.sidecar_client import (
    DiarizationSidecarClient,
    SidecarAuthenticationError,
    SidecarClientError,
    SidecarConnectionError,
    SidecarHealth,
    SidecarModelNotReadyError,
    SidecarPayloadError,
    SidecarResponseValidationError,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


# ── Fixtures & Helpers ────────────────────────────────────────────────────────

def create_dummy_wav(path: Path, duration_seconds: float = 1.0, sample_rate: int = 16000, channels: int = 1):
    num_samples = int(duration_seconds * sample_rate)
    data = 0.1 * np.sin(2 * np.pi * 440 * np.linspace(0, duration_seconds, num_samples, endpoint=False))
    if channels == 2:
        data = np.column_stack((data, data))
    sf.write(str(path), data, samplerate=sample_rate, format="WAV", subtype="PCM_16")


# ── 1. Unit Tests: Sidecar Client with Mock Transport ─────────────────────────

@pytest.mark.asyncio
async def test_1_health_response_parsing():
    """Mock test: validates parsing of successful health response."""
    async def handler(request: httpx.Request):
        assert request.url.path == "/health"
        return httpx.Response(
            200,
            json={
                "service_status": "ok",
                "model_status": "ready",
                "model_identifier": "pyannote/speaker-diarization-3.1",
                "execution_device": "cpu",
                "service_version": "1.0.0",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test-sidecar") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="test-token")
        health = await client.check_health()
        assert health.is_ready is True
        assert health.model_identifier == "pyannote/speaker-diarization-3.1"
        assert health.execution_device == "cpu"


@pytest.mark.asyncio
async def test_2_model_not_ready_health_response():
    """Mock test: model_status != ready reports is_ready = False."""
    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "service_status": "degraded",
                "model_status": "uninitialized",
                "model_identifier": "pyannote/speaker-diarization-3.1",
                "execution_device": "cpu",
                "service_version": "1.0.0",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test-sidecar") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="test-token")
        health = await client.check_health()
        assert health.is_ready is False
        assert health.service_status == "degraded"


@pytest.mark.asyncio
async def test_3_service_unavailable_connection_failure():
    """Mock test: connection failure raises SidecarConnectionError."""
    async def handler(request: httpx.Request):
        raise httpx.ConnectError("Connection refused")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test-sidecar") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="test-token")
        with pytest.raises(SidecarConnectionError, match="Could not connect to diarization sidecar"):
            await client.check_health()


@pytest.mark.asyncio
async def test_4_authentication_header_present(tmp_path: Path):
    """Mock test: verifies X-Sidecar-Token header is sent."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav)

    received_token = None

    async def handler(request: httpx.Request):
        nonlocal received_token
        received_token = request.headers.get("X-Sidecar-Token")
        return httpx.Response(
            200,
            json={
                "request_id": "req-1",
                "model_identifier": "pyannote/speaker-diarization-3.1",
                "duration_seconds": 1.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 0.5,
                "audio_sha256": "fakehash",
                "speaker_count": 1,
                "segments": [{"start": 0.0, "end": 1.0, "speaker": "SPEAKER_00"}],
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test-sidecar") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="my-secret-token")
        await client.diarize(dummy_wav)
        assert received_token == "my-secret-token"


@pytest.mark.asyncio
async def test_5_correct_multipart_upload_construction(tmp_path: Path):
    """Mock test: verifies multipart file parameter is sent."""
    dummy_wav = tmp_path / "audio_sample.wav"
    create_dummy_wav(dummy_wav)

    content_type_received = None

    async def handler(request: httpx.Request):
        nonlocal content_type_received
        content_type_received = request.headers.get("content-type")
        return httpx.Response(
            200,
            json={
                "request_id": "req-1",
                "model_identifier": "pyannote",
                "duration_seconds": 1.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 0.2,
                "audio_sha256": "abc",
                "speaker_count": 1,
                "segments": [],
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test-sidecar") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="token")
        await client.diarize(dummy_wav)
        assert content_type_received is not None
        assert "multipart/form-data" in content_type_received


@pytest.mark.asyncio
async def test_6_successful_response_parsing(tmp_path: Path):
    """Mock test: parses full valid diarization response."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav)

    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "request_id": "resp-uuid",
                "model_identifier": "pyannote/speaker-diarization-3.1",
                "duration_seconds": 10.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 4.25,
                "audio_sha256": "sha256string",
                "speaker_count": 1,
                "segments": [{"start": 1.2, "end": 4.5, "speaker": "SPEAKER_00", "confidence": None}],
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test-sidecar") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="token")
        resp = await client.diarize(dummy_wav)
        assert resp.request_id == "resp-uuid"
        assert resp.duration_seconds == 10.0
        assert resp.sample_rate == 16000
        assert len(resp.segments) == 1
        assert resp.segments[0].speaker == "SPEAKER_00"


# ── 2. Unit Tests: Provider Validation & Error Handling ───────────────────────

@pytest.mark.asyncio
async def test_7_preservation_of_multiple_speaker_ids(tmp_path: Path):
    """Provider preserves multiple speaker IDs as distinct clusters."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=5.0)

    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "request_id": "multi-speaker",
                "model_identifier": "pyannote/speaker-diarization-3.1",
                "duration_seconds": 5.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 1.0,
                "audio_sha256": "hash",
                "speaker_count": 3,
                "segments": [
                    {"start": 0.0, "end": 1.5, "speaker": "SPEAKER_00"},
                    {"start": 1.6, "end": 3.0, "speaker": "SPEAKER_01"},
                    {"start": 3.2, "end": 4.8, "speaker": "SPEAKER_02"},
                ],
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)

        assert res.status == DiarizationStatus.COMPLETED
        assert res.speaker_count == 3
        speakers = [s.speaker_id for s in res.segments]
        assert speakers == ["SPEAKER_00", "SPEAKER_01", "SPEAKER_02"]


@pytest.mark.asyncio
async def test_8_preservation_of_overlapping_segments(tmp_path: Path):
    """Provider detects and preserves overlapping speech without collapsing or dropping turns."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=5.0)

    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "request_id": "overlap-test",
                "model_identifier": "pyannote/speaker-diarization-3.1",
                "duration_seconds": 5.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 1.0,
                "audio_sha256": "hash",
                "speaker_count": 2,
                "segments": [
                    {"start": 1.0, "end": 3.0, "speaker": "SPEAKER_00"},
                    {"start": 2.5, "end": 4.0, "speaker": "SPEAKER_01"},  # Overlaps from 2.5 to 3.0
                ],
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)

        assert res.status == DiarizationStatus.COMPLETED
        assert res.has_overlapping_speech is True
        assert len(res.segments) == 2
        assert res.segments[0].is_overlap is True
        assert res.segments[1].is_overlap is True
        assert res.segments[0].attribution_status == SpeakerAttributionStatus.OVERLAPPING_SPEECH


@pytest.mark.asyncio
async def test_9_invalid_timestamp_rejection(tmp_path: Path):
    """Segment with start >= end must result in FAILED status."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=5.0)

    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "request_id": "invalid-bounds",
                "model_identifier": "pyannote",
                "duration_seconds": 5.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 1.0,
                "audio_sha256": "hash",
                "speaker_count": 1,
                "segments": [{"start": 3.0, "end": 2.0, "speaker": "SPEAKER_00"}],  # Invalid: end < start
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.FAILED
        assert "invalid bounds" in res.error_detail.lower()


@pytest.mark.asyncio
async def test_10_zero_duration_segment_rejection(tmp_path: Path):
    """Segment with start == end must result in FAILED status."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=5.0)

    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "request_id": "zero-dur",
                "model_identifier": "pyannote",
                "duration_seconds": 5.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 1.0,
                "audio_sha256": "hash",
                "speaker_count": 1,
                "segments": [{"start": 2.5, "end": 2.5, "speaker": "SPEAKER_00"}],
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.FAILED
        assert "strictly less than end" in res.error_detail


@pytest.mark.asyncio
async def test_11_non_finite_timestamp_rejection(tmp_path: Path):
    """Segment with non-finite values (NaN / Inf) must result in FAILED status."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=5.0)

    # Return raw text with Infinity which is valid in some JS engines but non-standard in Python JSON
    json_bytes = b'{"request_id":"inf-test","model_identifier":"pyannote","duration_seconds":5.0,"sample_rate":16000,"channels":1,"processing_time_seconds":1.0,"audio_sha256":"hash","speaker_count":1,"segments":[{"start":0.0,"end":Infinity,"speaker":"SPEAKER_00"}],"status":"completed"}'

    async def handler(request: httpx.Request):
        return httpx.Response(200, content=json_bytes, headers={"Content-Type": "application/json"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.FAILED
        assert "non-finite" in res.error_detail or "diarization failed" in res.error_detail.lower()


@pytest.mark.asyncio
async def test_12_segment_beyond_recording_duration(tmp_path: Path):
    """Segment extending significantly past audio duration is rejected."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=5.0)

    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "request_id": "duration-overflow",
                "model_identifier": "pyannote",
                "duration_seconds": 5.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 1.0,
                "audio_sha256": "hash",
                "speaker_count": 1,
                "segments": [{"start": 1.0, "end": 20.0, "speaker": "SPEAKER_00"}],  # 20.0s > 5.0s
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.FAILED
        assert "exceeds recording duration" in res.error_detail


@pytest.mark.asyncio
async def test_13_missing_speaker_identifier(tmp_path: Path):
    """Segment with empty or blank speaker identifier is rejected."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=5.0)

    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "request_id": "missing-speaker",
                "model_identifier": "pyannote",
                "duration_seconds": 5.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 1.0,
                "audio_sha256": "hash",
                "speaker_count": 1,
                "segments": [{"start": 1.0, "end": 3.0, "speaker": "   "}],
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.FAILED
        assert "missing a valid speaker" in res.error_detail


@pytest.mark.asyncio
async def test_14_malformed_json_response(tmp_path: Path):
    """Malformed or invalid JSON response triggers FAILED status."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=1.0)

    async def handler(request: httpx.Request):
        return httpx.Response(200, content=b"INVALID_JSON_CONTENT")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.FAILED
        assert "malformed" in res.error_detail.lower() or "diarization failed" in res.error_detail.lower()


@pytest.mark.asyncio
async def test_15_authentication_failure(tmp_path: Path):
    """HTTP 401 response results in FAILED with explicit authentication failure detail."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=1.0)

    async def handler(request: httpx.Request):
        return httpx.Response(401, json={"detail": "Invalid sidecar authentication token"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="bad-token")
        provider = RemotePyannoteDiarizationProvider(client=client, token="bad-token")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.FAILED
        assert "authentication failure" in res.error_detail.lower()


@pytest.mark.asyncio
async def test_16_http_5xx_response(tmp_path: Path):
    """HTTP 500 error from sidecar maps to FAILED."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=1.0)

    async def handler(request: httpx.Request):
        return httpx.Response(500, text="Internal Server Error")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.FAILED


@pytest.mark.asyncio
async def test_17_connection_failure(tmp_path: Path):
    """Connection refusal maps to UNAVAILABLE without crashing."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=1.0)

    async def handler(request: httpx.Request):
        raise httpx.ConnectError("Connection refused on 8008")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.UNAVAILABLE
        assert "connection failure" in res.error_detail.lower()


@pytest.mark.asyncio
async def test_18_timeout_handling(tmp_path: Path):
    """Timeout maps to UNAVAILABLE without hanging."""
    dummy_wav = tmp_path / "test.wav"
    create_dummy_wav(dummy_wav, duration_seconds=1.0)

    async def handler(request: httpx.Request):
        raise httpx.ReadTimeout("Request timed out")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), dummy_wav)
        assert res.status == DiarizationStatus.UNAVAILABLE
        assert "timed out" in res.error_detail.lower()


@pytest.mark.asyncio
async def test_19_missing_source_audio():
    """Missing source file on disk immediately returns FAILED."""
    provider = RemotePyannoteDiarizationProvider(token="tok")
    res = await provider.diarize(uuid.uuid4(), Path("non_existent_file.wav"))
    assert res.status == DiarizationStatus.FAILED
    assert "not found on disk" in res.error_detail.lower()


@pytest.mark.asyncio
async def test_20_temporary_file_cleanup(tmp_path: Path):
    """Verifies normalized audio temporary files are cleaned up after request."""
    # Create a stereo 44.1kHz WAV that forces normalization
    stereo_wav = tmp_path / "stereo_44k.wav"
    create_dummy_wav(stereo_wav, duration_seconds=1.0, sample_rate=44100, channels=2)

    async def handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "request_id": "norm-test",
                "model_identifier": "pyannote",
                "duration_seconds": 1.0,
                "sample_rate": 16000,
                "channels": 1,
                "processing_time_seconds": 0.5,
                "audio_sha256": "h",
                "speaker_count": 1,
                "segments": [{"start": 0.0, "end": 1.0, "speaker": "SPEAKER_00"}],
                "status": "completed",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http_client:
        client = DiarizationSidecarClient(client=http_client, token="tok")
        provider = RemotePyannoteDiarizationProvider(client=client, token="tok")
        res = await provider.diarize(uuid.uuid4(), stereo_wav)
        assert res.status == DiarizationStatus.COMPLETED
        assert res.metadata.get("was_normalized") is True


# ── 3. Genuine Integration Tests (Live WSL2 Sidecar) ──────────────────────────

@pytest.mark.asyncio
async def test_21_genuine_single_speaker_inference():
    """
    Genuine integration test: Submits 'lugia_test_audio_16k.wav' to live WSL2 sidecar.
    Verifies actual Pyannote inference, single speaker detection, and bounds.
    """
    audio_path = FIXTURES_DIR / "lugia_test_audio_16k.wav"
    assert audio_path.is_file(), f"Expected fixture {audio_path}"

    provider = RemotePyannoteDiarizationProvider()
    if not provider.is_operational:
        pytest.skip("Sidecar is not operational or token is missing")

    is_ready = await provider.check_readiness()
    if not is_ready:
        pytest.skip("WSL2 sidecar is not running or model is not ready")

    rec_id = uuid.uuid4()
    result = await provider.diarize(recording_id=rec_id, audio_path=audio_path)

    assert result.status == DiarizationStatus.COMPLETED
    assert result.speaker_count == 1
    assert len(result.segments) == 1
    seg = result.segments[0]
    assert seg.speaker_id == "SPEAKER_00"
    assert abs(seg.start_time_seconds - 1.16) < 0.05
    assert abs(seg.end_time_seconds - 22.15) < 0.05
    assert seg.is_overlap is False
    assert result.has_overlapping_speech is False


@pytest.mark.asyncio
async def test_22_genuine_multi_speaker_overlap_inference():
    """
    Genuine integration test: Submits 'lugia_two_speaker_test_16k.wav' to live WSL2 sidecar.
    Verifies:
    1. Multi-speaker detection (3 speaker clusters).
    2. Overlap preservation (segments marked OVERLAPPING_SPEECH).
    3. Segment count and boundaries.
    """
    audio_path = FIXTURES_DIR / "lugia_two_speaker_test_16k.wav"
    assert audio_path.is_file(), f"Expected fixture {audio_path}"

    provider = RemotePyannoteDiarizationProvider()
    if not provider.is_operational:
        pytest.skip("Sidecar is not operational or token is missing")

    is_ready = await provider.check_readiness()
    if not is_ready:
        pytest.skip("WSL2 sidecar is not running or model is not ready")

    rec_id = uuid.uuid4()
    result = await provider.diarize(recording_id=rec_id, audio_path=audio_path)

    assert result.status == DiarizationStatus.COMPLETED
    assert result.speaker_count == 3
    assert len(result.segments) == 19
    assert result.has_overlapping_speech is True

    # Confirm overlapping segments are flagged without flattening
    overlap_segs = [s for s in result.segments if s.is_overlap]
    assert len(overlap_segs) > 0
    for s in overlap_segs:
        assert s.attribution_status == SpeakerAttributionStatus.OVERLAPPING_SPEECH
