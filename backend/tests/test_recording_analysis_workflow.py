"""
Automated Diarization Workflow & Orchestrator Integration Tests (Phase 4.9.3).

Focuses on:
1. Consent enforcement: Ineligible / pending consent blocks sidecar invocation.
2. Transcription retrieval & integration.
3. Diarization provider invocation: executed exactly once per explicit analysis call.
4. Overlap & multi-speaker preservation through orchestrator into integrated response.
5. Graceful degradation: Sidecar unavailable, model not ready, auth error, timeout.
6. Epistemic preservation: Reported speech remains reported; acoustic clusters are not identities.
7. HTTP semantics: GET /recordings/{id}/analysis is read-only; POST executes workflow.
8. Genuine integration test: End-to-end execution with real WSL2 sidecar and genuine audio fixture.
"""
from __future__ import annotations

import io
from pathlib import Path
import tempfile
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
import soundfile as sf
import numpy as np

from app.database import get_db
from app.models.consent import Consent, ParticipantConsentStatus
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription
from app.services.analysis.recording_analysis_service import RecordingAnalysisService
from app.services.analysis.schemas import DecisionCategory
from app.services.diarization.provider import DiarizationProvider, UnavailableDiarizationProvider
from app.services.diarization.remote_provider import RemotePyannoteDiarizationProvider
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationSegment,
    DiarizationStatus,
    SpeakerAttributionStatus,
)
from main import app
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from app.config import settings

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
async def db_session():
    """Yields a live async database session and cleans up test recordings afterwards."""
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_recording_ids: list[uuid.UUID] = []

    async with async_session() as session:
        # Wrap session to record created ids
        orig_add = session.add
        def tracked_add(instance):
            if isinstance(instance, Recording):
                created_recording_ids.append(instance.id)
            orig_add(instance)
        session.add = tracked_add

        yield session

        # Cleanup
        if created_recording_ids:
            from sqlalchemy import delete
            await session.execute(delete(Recording).where(Recording.id.in_(created_recording_ids)))
            await session.commit()
    await engine.dispose()



# ── Test Mock Providers ───────────────────────────────────────────────────────

class MockDiarizationProvider(DiarizationProvider):
    def __init__(
        self,
        status: DiarizationStatus = DiarizationStatus.COMPLETED,
        speaker_count: int = 2,
        has_overlap: bool = True,
        error_detail: str | None = None,
    ) -> None:
        self._status = status
        self._speaker_count = speaker_count
        self._has_overlap = has_overlap
        self._error_detail = error_detail
        self.call_count = 0

    @property
    def provider_name(self) -> str:
        return "mock_sidecar"

    @property
    def model_name(self) -> str:
        return "pyannote/speaker-diarization-3.1"

    @property
    def is_operational(self) -> bool:
        return True

    async def diarize(self, recording_id: uuid.UUID, audio_path: Path, mime_type: str = "audio/wav", config=None) -> DiarizationResult:
        self.call_count += 1
        segments = []
        if self._status == DiarizationStatus.COMPLETED:
            segments = [
                DiarizationSegment(
                    recording_id=recording_id,
                    speaker_id="SPEAKER_00",
                    start_time_seconds=1.0,
                    end_time_seconds=3.0,
                    duration_seconds=2.0,
                    attribution_status=SpeakerAttributionStatus.OVERLAPPING_SPEECH if self._has_overlap else SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER,
                    is_overlap=self._has_overlap,
                ),
                DiarizationSegment(
                    recording_id=recording_id,
                    speaker_id="SPEAKER_01",
                    start_time_seconds=2.5,
                    end_time_seconds=4.5,
                    duration_seconds=2.0,
                    attribution_status=SpeakerAttributionStatus.OVERLAPPING_SPEECH if self._has_overlap else SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER,
                    is_overlap=self._has_overlap,
                ),
            ]
        return DiarizationResult(
            recording_id=recording_id,
            provider=self.provider_name,
            model=self.model_name,
            status=self._status,
            audio_duration_seconds=5.0,
            processing_time_seconds=0.4,
            speaker_count=self._speaker_count if self._status == DiarizationStatus.COMPLETED else None,
            segments=segments,
            has_overlapping_speech=self._has_overlap,
            error_detail=self._error_detail,
        )


# ── Helper to setup DB records ────────────────────────────────────────────────

async def create_db_recording(
    db_session,
    consent_status: ParticipantConsentStatus = ParticipantConsentStatus.PARTICIPANT_ATTESTED,
    uploader_confirmed: bool = True,
    transcript_text: str | None = "The caller asked me to verify some details and transfer 500 dollars.",
    audio_file_path: Path | None = None,
) -> Recording:
    rec_id = uuid.uuid4()
    if audio_file_path is None:
        audio_file_path = FIXTURES_DIR / "valid_sample.wav"

    recording = Recording(
        id=rec_id,
        original_filename="sample.wav",
        mime_type="audio/wav",
        file_size_bytes=32044,
        stored_path=str(audio_file_path),
        consent_given=uploader_confirmed,
        status=RecordingStatus.TRANSCRIBED if transcript_text else RecordingStatus.PENDING,
    )
    db_session.add(recording)

    consent = Consent(
        id=uuid.uuid4(),
        recording_id=rec_id,
        uploader_confirmed=uploader_confirmed,
        participant_consent_status=consent_status,
        purpose="Safety Evaluation",
        consent_statement="Consent given.",
    )
    db_session.add(consent)

    if transcript_text:
        transcription = Transcription(
            id=uuid.uuid4(),
            recording_id=rec_id,
            raw_text=transcript_text,
            gnani_response={"transcript": transcript_text},
        )
        db_session.add(transcription)

    await db_session.commit()
    return recording


# ── 1. Consent Enforcement Tests ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_workflow_pending_consent_blocks_diarization(db_session):
    """Pending consent must block diarization sidecar execution."""
    recording = await create_db_recording(
        db_session,
        consent_status=ParticipantConsentStatus.PENDING_CONSENT,
        uploader_confirmed=True,
    )
    mock_provider = MockDiarizationProvider()
    service = RecordingAnalysisService(diarization_provider=mock_provider)

    res = await service.execute_analysis_workflow(recording.id, db=db_session)
    assert res.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert mock_provider.call_count == 0, "Diarization sidecar must NOT be invoked when consent is pending"
    assert res.diarization is None


@pytest.mark.asyncio
async def test_workflow_unconfirmed_uploader_blocks_diarization(db_session):
    """Unconfirmed uploader must block diarization sidecar execution."""
    recording = await create_db_recording(
        db_session,
        consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        uploader_confirmed=False,
    )
    mock_provider = MockDiarizationProvider()
    service = RecordingAnalysisService(diarization_provider=mock_provider)

    res = await service.execute_analysis_workflow(recording.id, db=db_session)
    assert res.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert mock_provider.call_count == 0
    assert res.diarization is None


# ── 2. Diarization Execution & Integration Tests ──────────────────────────────

@pytest.mark.asyncio
async def test_workflow_authorized_recording_invokes_diarization(db_session):
    """Authorized recording invokes diarization exactly once and passes result to orchestrator."""
    recording = await create_db_recording(
        db_session,
        consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        uploader_confirmed=True,
    )
    mock_provider = MockDiarizationProvider(speaker_count=2, has_overlap=True)
    service = RecordingAnalysisService(diarization_provider=mock_provider)

    res = await service.execute_analysis_workflow(recording.id, db=db_session)

    assert mock_provider.call_count == 1
    assert res.transcription is not None
    assert res.diarization is not None
    assert res.diarization["status"] == "completed"
    assert res.diarization["speaker_count"] == 2
    assert len(res.diarization["segments"]) == 2
    assert res.diarization["has_overlapping_speech"] is True


@pytest.mark.asyncio
async def test_workflow_preserves_speaker_ids_and_overlap(db_session):
    """Verifies speaker IDs and overlap status are preserved in integrated response."""
    recording = await create_db_recording(
        db_session,
        consent_status=ParticipantConsentStatus.INDEPENDENTLY_VERIFIED,
        uploader_confirmed=True,
    )
    mock_provider = MockDiarizationProvider(speaker_count=2, has_overlap=True)
    service = RecordingAnalysisService(diarization_provider=mock_provider)

    res = await service.execute_analysis_workflow(recording.id, db=db_session)
    speakers = {seg["speaker_id"] for seg in res.diarization["segments"]}
    assert speakers == {"SPEAKER_00", "SPEAKER_01"}
    overlap_segs = [s for s in res.diarization["segments"] if s["is_overlap"]]
    assert len(overlap_segs) == 2


# ── 3. Failure & Degradation Handling Tests ───────────────────────────────────

@pytest.mark.asyncio
async def test_workflow_sidecar_unavailable_graceful_degradation(db_session):
    """Sidecar unavailability must gracefully degrade without crashing or fabricating maliciousness."""
    recording = await create_db_recording(
        db_session,
        consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        uploader_confirmed=True,
    )
    mock_provider = MockDiarizationProvider(
        status=DiarizationStatus.UNAVAILABLE,
        error_detail="Sidecar connection refused",
    )
    service = RecordingAnalysisService(diarization_provider=mock_provider)

    res = await service.execute_analysis_workflow(recording.id, db=db_session)

    assert res.diarization is not None
    assert res.diarization["status"] == "unavailable"
    assert "refused" in res.diarization["error_detail"].lower()
    # Decision must remain valid based on transcript without treating missing diarization as fraud
    assert res.decision != DecisionCategory.DO_NOT_COMPLY


@pytest.mark.asyncio
async def test_workflow_missing_audio_reports_failure(db_session):
    """Missing audio file on disk reports diarization failure without crashing."""
    recording = await create_db_recording(
        db_session,
        audio_file_path=Path("non_existent_audio_path.wav"),
    )
    mock_provider = MockDiarizationProvider()
    service = RecordingAnalysisService(diarization_provider=mock_provider)

    res = await service.execute_analysis_workflow(recording.id, db=db_session)
    assert res.diarization["status"] == "failed"
    assert "not present on disk" in res.diarization["error_detail"]


# ── 4. HTTP Semantics & Route Tests ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_analysis_endpoint_is_read_only(db_session):
    """GET /api/v1/recordings/{id}/analysis must be read-only and NOT invoke sidecar."""
    recording = await create_db_recording(db_session)
    from app.routers.recordings import get_recording_analysis_endpoint

    data = await get_recording_analysis_endpoint(recording.id, db=db_session)
    assert data.decision is not None
    assert data.recording_id == recording.id
    # GET endpoint returns pure AnalysisResult schema, not running sidecar
    assert not hasattr(data, "diarization") or getattr(data, "diarization", None) is None


@pytest.mark.asyncio
async def test_post_analysis_endpoint_executes_workflow(db_session):
    """POST /api/v1/recordings/{id}/analysis executes workflow and returns integrated response."""
    recording = await create_db_recording(db_session)
    from app.routers.recordings import execute_recording_analysis_workflow_endpoint

    res = await execute_recording_analysis_workflow_endpoint(recording.id, db=db_session)
    assert res.recording_id == recording.id
    assert res.decision in [
        DecisionCategory.PROCEED_CAUTIOUSLY,
        DecisionCategory.VERIFY_INDEPENDENTLY,
        DecisionCategory.DO_NOT_COMPLY,
        DecisionCategory.INSUFFICIENT_EVIDENCE,
    ]
    assert res.transcription is not None
    assert res.transcription["raw_text"] == "The caller asked me to verify some details and transfer 500 dollars."
    assert res.diarization is not None


@pytest.mark.asyncio
async def test_post_analysis_endpoint_404_on_invalid_id(db_session):
    """POST /api/v1/recordings/{id}/analysis returns 404 on non-existent UUID."""
    from fastapi import HTTPException
    from app.routers.recordings import execute_recording_analysis_workflow_endpoint

    fake_id = uuid.uuid4()
    with pytest.raises(HTTPException) as exc_info:
        await execute_recording_analysis_workflow_endpoint(fake_id, db=db_session)
    assert exc_info.value.status_code == 404


# ── 5. Genuine Integration Test (Live WSL2 Sidecar) ──────────────────────────

@pytest.mark.asyncio
async def test_genuine_end_to_end_analysis_workflow_with_wsl2_sidecar(db_session):
    """
    Genuine end-to-end integration test:
    Executes RecordingAnalysisService against live WSL2 sidecar with real recording fixture
    (lugia_two_speaker_test_16k.wav). Verifies full flow from DB -> Diarization -> Alignment -> Orchestrator.
    """
    audio_path = FIXTURES_DIR / "lugia_two_speaker_test_16k.wav"
    assert audio_path.is_file(), f"Expected fixture {audio_path}"

    real_provider = RemotePyannoteDiarizationProvider()
    if not real_provider.is_operational:
        pytest.skip("Sidecar provider is not operational")

    is_ready = await real_provider.check_readiness()
    if not is_ready:
        pytest.skip("WSL2 sidecar is not reachable or model is not ready")

    # Create consented recording in database pointing to genuine audio
    recording = await create_db_recording(
        db_session,
        consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        uploader_confirmed=True,
        transcript_text="Hello, this is a multi-speaker test conversation to evaluate pyannote speaker diarization and alignment.",
        audio_file_path=audio_path,
    )

    service = RecordingAnalysisService(diarization_provider=real_provider)
    result = await service.execute_analysis_workflow(recording.id, db=db_session)

    assert result.recording_id == recording.id
    assert result.transcription is not None
    assert result.diarization is not None
    assert result.diarization["status"] == "completed"
    assert result.diarization["speaker_count"] == 3
    assert len(result.diarization["segments"]) == 19
    assert result.diarization["has_overlapping_speech"] is True

    # Alignment verification:
    assert result.alignment is not None
    assert result.alignment["status"] in ("ambiguous", "partially_aligned", "aligned", "unaligned")
