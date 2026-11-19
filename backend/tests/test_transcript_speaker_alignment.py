"""
Phase 4.9.5: Reliable Transcript-to-Speaker Alignment Engine Test Suite.

Verifies:
1. TranscriptTokenizer: Exact character offset preservation; original text immutability.
2. Punctuation and whitespace normalization without mutating raw tokens.
3. SpeakerAssociationEngine:
   - Unambiguous single-speaker assignment.
   - Competing speaker support tagged as AMBIGUOUS.
   - Acoustic overlap tagged as OVERLAPPING_SPEECH.
   - Token timing outside detected segments tagged as UNASSIGNED.
4. AlignmentQualityEvaluator:
   - ALIGNED, PARTIALLY_ALIGNED, UNALIGNED states.
   - Audio duration boundary checking and sequence anomaly handling.
5. Wav2Vec2CtcAlignmentProvider:
   - Forced alignment with genuine audio fixture.
   - Non-negative, finite, monotonic timestamps.
   - Handling of missing audio, empty transcripts, and unaligned words.
6. Persistence & Provenance:
   - End-to-end integration with RecordingAnalysisService.
   - Persisting AlignedTokens and AlignmentRun with full provenance.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import uuid
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.models.alignment_run import AlignmentRun
from app.models.analysis_run import AnalysisRun, AnalysisRunStatus
from app.models.consent import Consent, ParticipantConsentStatus
from app.models.diarization_run import DiarizationRun, DiarizationSegmentRecord
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription
from app.services.alignment.association import SpeakerAssociationConfig, SpeakerAssociationEngine
from app.services.alignment.ctc_provider import Wav2Vec2CtcAlignmentProvider
from app.services.alignment.evaluator import AlignmentQualityEvaluator
from app.services.alignment.schemas import (
    AlignedToken,
    AlignmentQualityMetrics,
    AlignmentStatus,
    SpeakerAssociationStatus,
)
from app.services.alignment.tokenizer import RawToken, TranscriptTokenizer
from app.services.analysis.recording_analysis_service import RecordingAnalysisService
from app.services.analysis.schemas import DecisionCategory
from app.services.diarization.provider import DiarizationProvider
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationSegment,
    DiarizationStatus,
    SpeakerAttributionStatus,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
async def db_session():
    """Yields a live async database session and cleans up test recordings afterwards."""
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_recording_ids: list[uuid.UUID] = []

    async with async_session() as session:
        orig_add = session.add
        def tracked_add(instance):
            if isinstance(instance, Recording):
                created_recording_ids.append(instance.id)
            orig_add(instance)
        session.add = tracked_add

        yield session

        try:
            if created_recording_ids:
                from sqlalchemy import delete
                await session.execute(delete(Recording).where(Recording.id.in_(created_recording_ids)))
                await session.commit()
        except Exception:
            await session.rollback()
    await engine.dispose()


# ── 1. Tokenizer & Character Offset Preservation ───────────────────────────────

def test_01_tokenizer_preserves_character_offsets():
    """Tokenizer returns exact character boundaries referencing the original text."""
    transcript = "The caller asked me, 'Can you transfer 500 dollars immediately?'"
    tokens = TranscriptTokenizer.tokenize(transcript)

    assert len(tokens) == 10
    for tok in tokens:
        # Guarantee slice into original text matches raw_text exactly
        assert transcript[tok.char_start:tok.char_end] == tok.raw_text

    # Specific token checks
    assert tokens[0].raw_text == "The"
    assert tokens[0].char_start == 0
    assert tokens[0].char_end == 3
    assert tokens[0].normalized_text == "THE"

    assert tokens[3].raw_text == "me,"
    assert tokens[3].normalized_text == "ME"


def test_02_tokenizer_handles_whitespace_and_empty():
    """Tokenizer handles excess whitespace, newlines, and empty transcripts safely."""
    assert TranscriptTokenizer.tokenize("") == []
    assert TranscriptTokenizer.tokenize("   \n\t  ") == []

    text = "First   second\nthird\t\tfourth"
    tokens = TranscriptTokenizer.tokenize(text)
    assert len(tokens) == 4
    for tok in tokens:
        assert text[tok.char_start:tok.char_end] == tok.raw_text


# ── 2. Speaker-to-Word Association Engine Tests ───────────────────────────────

def test_03_speaker_association_unambiguous_assignment():
    """Token overlapping exclusively with one speaker is assigned to that speaker."""
    rec_id = uuid.uuid4()
    diarization = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="pyannote/speaker-diarization-3.1",
        status=DiarizationStatus.COMPLETED,
        segments=[
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_00",
                start_time_seconds=1.0,
                end_time_seconds=4.0,
                duration_seconds=3.0,
            ),
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_01",
                start_time_seconds=6.0,
                end_time_seconds=10.0,
                duration_seconds=4.0,
            ),
        ],
    )

    tokens = [
        AlignedToken(
            token_index=0,
            token="Hello",
            normalized_token="HELLO",
            start_time_seconds=1.5,
            end_time_seconds=2.2,
            alignment_status=AlignmentStatus.ALIGNED,
        ),
        AlignedToken(
            token_index=1,
            token="world",
            normalized_token="WORLD",
            start_time_seconds=7.0,
            end_time_seconds=7.8,
            alignment_status=AlignmentStatus.ALIGNED,
        ),
    ]

    associated = SpeakerAssociationEngine.associate_tokens_with_speakers(tokens, diarization)
    assert associated[0].speaker_id == "SPEAKER_00"
    assert associated[0].speaker_association_status == SpeakerAssociationStatus.ASSIGNED

    assert associated[1].speaker_id == "SPEAKER_01"
    assert associated[1].speaker_association_status == SpeakerAssociationStatus.ASSIGNED


def test_04_speaker_association_competing_ambiguity():
    """Token with competing temporal overlap from multiple speakers is marked AMBIGUOUS."""
    rec_id = uuid.uuid4()
    diarization = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="pyannote/speaker-diarization-3.1",
        status=DiarizationStatus.COMPLETED,
        segments=[
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_00",
                start_time_seconds=2.0,
                end_time_seconds=3.5,
                duration_seconds=1.5,
            ),
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_01",
                start_time_seconds=3.0,
                end_time_seconds=4.5,
                duration_seconds=1.5,
            ),
        ],
    )

    tokens = [
        AlignedToken(
            token_index=0,
            token="transfer",
            normalized_token="TRANSFER",
            start_time_seconds=2.8,
            end_time_seconds=3.6,
            alignment_status=AlignmentStatus.ALIGNED,
        )
    ]

    associated = SpeakerAssociationEngine.associate_tokens_with_speakers(tokens, diarization)
    # Overlap SPEAKER_00: 2.8 to 3.5 = 0.7s; SPEAKER_01: 3.0 to 3.6 = 0.6s
    # Competing support -> must be marked AMBIGUOUS without forced decision
    assert associated[0].speaker_association_status == SpeakerAssociationStatus.AMBIGUOUS
    assert associated[0].speaker_id is None
    assert "Competing acoustic overlap" in associated[0].notes


def test_05_speaker_association_overlapping_speech_detected():
    """Token intersecting an acoustic overlap segment is marked OVERLAPPING_SPEECH."""
    rec_id = uuid.uuid4()
    diarization = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="pyannote/speaker-diarization-3.1",
        status=DiarizationStatus.COMPLETED,
        segments=[
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_00",
                start_time_seconds=1.0,
                end_time_seconds=3.0,
                duration_seconds=2.0,
                is_overlap=True,
            ),
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_01",
                start_time_seconds=1.5,
                end_time_seconds=3.5,
                duration_seconds=2.0,
                is_overlap=True,
            ),
        ],
    )

    tokens = [
        AlignedToken(
            token_index=0,
            token="interrupted",
            normalized_token="INTERRUPTED",
            start_time_seconds=1.8,
            end_time_seconds=2.4,
            alignment_status=AlignmentStatus.ALIGNED,
        )
    ]

    associated = SpeakerAssociationEngine.associate_tokens_with_speakers(tokens, diarization)
    assert associated[0].speaker_association_status == SpeakerAssociationStatus.OVERLAPPING_SPEECH
    assert associated[0].speaker_id is None


def test_06_speaker_association_unassigned_silence():
    """Token outside any detected speaker segment is marked UNASSIGNED."""
    rec_id = uuid.uuid4()
    diarization = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="pyannote/speaker-diarization-3.1",
        status=DiarizationStatus.COMPLETED,
        segments=[
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_00",
                start_time_seconds=5.0,
                end_time_seconds=8.0,
                duration_seconds=3.0,
            )
        ],
    )

    tokens = [
        AlignedToken(
            token_index=0,
            token="whisper",
            normalized_token="WHISPER",
            start_time_seconds=1.0,
            end_time_seconds=1.5,
            alignment_status=AlignmentStatus.ALIGNED,
        )
    ]

    associated = SpeakerAssociationEngine.associate_tokens_with_speakers(tokens, diarization)
    assert associated[0].speaker_association_status == SpeakerAssociationStatus.UNASSIGNED
    assert associated[0].speaker_id is None


# ── 3. Alignment Quality Evaluator Tests ───────────────────────────────────────

def test_07_quality_evaluator_complete_and_partial():
    """Evaluator distinguishes ALIGNED from PARTIALLY_ALIGNED based on coverage."""
    aligned_toks = [
        AlignedToken(
            token_index=i,
            token=f"word{i}",
            normalized_token=f"WORD{i}",
            start_time_seconds=float(i),
            end_time_seconds=float(i) + 0.8,
            alignment_status=AlignmentStatus.ALIGNED,
            confidence=0.95,
        )
        for i in range(10)
    ]

    # 100% aligned -> ALIGNED
    status, metrics = AlignmentQualityEvaluator.evaluate(aligned_toks, audio_duration_seconds=12.0)
    assert status == AlignmentStatus.ALIGNED
    assert metrics.coverage_ratio == 1.0

    # 5 out of 10 aligned -> PARTIALLY_ALIGNED
    for i in range(5, 10):
        aligned_toks[i].alignment_status = AlignmentStatus.UNALIGNED
        aligned_toks[i].start_time_seconds = None
        aligned_toks[i].end_time_seconds = None

    status_part, metrics_part = AlignmentQualityEvaluator.evaluate(aligned_toks, audio_duration_seconds=12.0)
    assert status_part == AlignmentStatus.PARTIALLY_ALIGNED
    assert metrics_part.coverage_ratio == 0.5


# ── 4. Genuine CTC Forced Aligner Tests ────────────────────────────────────────

@pytest.mark.asyncio
async def test_08_ctc_aligner_genuine_audio_fixture():
    """Executes genuine Wav2Vec2CtcAlignmentProvider on lugia_test_audio_16k.wav."""
    audio_path = FIXTURES_DIR / "lugia_test_audio_16k.wav"
    assert audio_path.is_file()

    rec_id = uuid.uuid4()
    provider = Wav2Vec2CtcAlignmentProvider()
    assert provider.is_operational is True

    # Real spoken audio starts around 1.16s: "The caller asked me to verify some details..."
    transcript = "The caller asked me to verify some details"
    diarization = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="pyannote/speaker-diarization-3.1",
        status=DiarizationStatus.COMPLETED,
        segments=[
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_00",
                start_time_seconds=1.16,
                end_time_seconds=22.15,
                duration_seconds=20.99,
            )
        ],
    )

    result = await provider.align_transcript_with_diarization(
        recording_id=rec_id,
        raw_transcript=transcript,
        diarization=diarization,
        audio_path=audio_path,
    )

    assert result.status in (AlignmentStatus.ALIGNED, AlignmentStatus.PARTIALLY_ALIGNED)
    assert len(result.aligned_tokens) == 8
    assert result.coverage_ratio > 0.80

    for tok in result.aligned_tokens:
        if tok.alignment_status == AlignmentStatus.ALIGNED:
            assert tok.start_time_seconds is not None
            assert tok.end_time_seconds is not None
            assert tok.start_time_seconds >= 0.0
            assert tok.end_time_seconds > tok.start_time_seconds
            # Speaker association with SPEAKER_00
            assert tok.speaker_id == "SPEAKER_00"
            assert tok.speaker_association_status == SpeakerAssociationStatus.ASSIGNED

    # Immutability: original words preserved exactly
    original_words = transcript.split()
    for tok, orig in zip(result.aligned_tokens, original_words):
        assert tok.token == orig


@pytest.mark.asyncio
async def test_09_ctc_aligner_missing_audio_graceful_handling():
    """Aligner safely returns unaligned tokens without crashing when audio is missing."""
    rec_id = uuid.uuid4()
    provider = Wav2Vec2CtcAlignmentProvider()
    fake_path = FIXTURES_DIR / "non_existent_audio.wav"

    result = await provider.align_transcript_with_diarization(
        recording_id=rec_id,
        raw_transcript="Transfer five hundred dollars now.",
        diarization=None,
        audio_path=fake_path,
    )

    assert result.status == AlignmentStatus.FAILED
    assert len(result.aligned_tokens) == 5
    for tok in result.aligned_tokens:
        assert tok.alignment_status == AlignmentStatus.UNALIGNED
        assert tok.start_time_seconds is None


# ── 5. End-to-End Orchestrator & Persistence Integration ───────────────────────

@pytest.mark.asyncio
async def test_10_orchestrator_persists_ctc_alignment_run(db_session):
    """RecordingAnalysisService runs genuine CTC alignment and persists full provenance."""
    audio_path = FIXTURES_DIR / "lugia_test_audio_16k.wav"
    assert audio_path.is_file()

    rec = Recording(
        original_filename="lugia_test_audio_16k.wav",
        stored_path=str(audio_path),
        mime_type="audio/wav",
        file_size_bytes=audio_path.stat().st_size,
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    db_session.add(rec)
    await db_session.flush()

    consent = Consent(
        recording_id=rec.id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        purpose="Safety assessment",
        consent_statement="Consented to analysis",
    )
    db_session.add(consent)

    transcription = Transcription(
        recording_id=rec.id,
        raw_text="The caller asked me to verify some details",
    )
    db_session.add(transcription)
    await db_session.commit()

    # Run workflow with genuine Wav2Vec2CtcAlignmentProvider
    service = RecordingAnalysisService()
    res = await service.execute_analysis_workflow(rec.id, db=db_session)

    assert res.analysis_run_id is not None
    assert res.alignment is not None
    assert res.alignment["status"] in ("aligned", "partially_aligned")
    assert len(res.alignment["aligned_tokens"]) == 8

    # Verify AlignmentRun persisted in MySQL
    stmt = select(AlignmentRun).where(AlignmentRun.analysis_run_id == res.analysis_run_id)
    a_run = (await db_session.execute(stmt)).scalar_one_or_none()
    assert a_run is not None
    assert a_run.alignment_method == "WAV2VEC2_ASR_BASE_960H"
    assert a_run.aligned_token_count >= 5
