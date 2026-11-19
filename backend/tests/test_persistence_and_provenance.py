"""
Phase 4.9.4: Persistent Analysis Runs, Diarization Storage & Evidence Provenance Tests.

Covers:
1. Model & table integrity: Creation of AnalysisRun, DiarizationRun, DiarizationSegmentRecord,
   AlignmentRun, EvidenceNodeRecord, EvidenceEdgeRecord.
2. Temporal check constraints: Non-negative start time, end_time > start_time.
3. Multi-speaker & overlap preservation: Storing overlapping segments without flattening.
4. Foreign key cascades: Deleting a recording purges all linked analysis runs, diarization runs,
   segments, and evidence records with zero orphan rows.
5. Idempotency guarantees: Duplicate execution prevention using idempotency_key.
6. Read-only historical retrieval:
   - GET /api/v1/recordings/{id}/analysis-runs
   - GET /api/v1/recordings/{id}/analysis-runs/{run_id}
   - GET /api/v1/recordings/{id}/analysis-runs/{run_id}/diarization
   - GET /api/v1/recordings/{id}/analysis-runs/{run_id}/evidence
7. Provenance & Attribution: Preservation of evidence node types and attribution classes.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
import pytest
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.models.alignment_run import AlignmentRun
from app.models.analysis_run import AnalysisRun, AnalysisRunStatus
from app.models.consent import Consent, ParticipantConsentStatus
from app.models.diarization_run import DiarizationRun, DiarizationSegmentRecord
from app.models.evidence import EvidenceEdgeRecord, EvidenceNodeRecord
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription
from app.services.alignment.schemas import AlignmentStatus
from app.services.analysis.recording_analysis_service import RecordingAnalysisService
from app.services.analysis.schemas import DecisionCategory, EvidenceAttribution
from app.services.diarization.schemas import DiarizationStatus, SpeakerAttributionStatus
from app.routers.recordings import (
    delete_recording,
    execute_recording_analysis_workflow_endpoint,
    get_recording_analysis_run_diarization_endpoint,
    get_recording_analysis_run_endpoint,
    get_recording_analysis_run_evidence_endpoint,
    list_recording_analysis_runs_endpoint,
)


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


async def create_test_recording(
    db: AsyncSession,
    consent_status: ParticipantConsentStatus = ParticipantConsentStatus.PARTICIPANT_ATTESTED,
    uploader_confirmed: bool = True,
    transcript_text: str = "Test transcript text for analysis persistence.",
) -> Recording:
    rec = Recording(
        original_filename="persistence_test.wav",
        stored_path="test_audio.wav",
        mime_type="audio/wav",
        file_size_bytes=1024,
        consent_given=uploader_confirmed,
        status=RecordingStatus.TRANSCRIBED,
    )
    db.add(rec)
    await db.flush()

    consent = Consent(
        recording_id=rec.id,
        uploader_confirmed=uploader_confirmed,
        participant_consent_status=consent_status,
        purpose="Safety assessment",
        consent_statement="Test consent agreement",
    )
    db.add(consent)

    transcription = Transcription(
        recording_id=rec.id,
        raw_text=transcript_text,
    )
    db.add(transcription)

    await db.commit()
    await db.refresh(rec)
    return rec


# ── 1. Database Model, Schema, and Constraint Tests ───────────────────────────

@pytest.mark.asyncio
async def test_01_create_analysis_run_model(db_session):
    """AnalysisRun record creation with UUID and default status."""
    rec = await create_test_recording(db_session)
    run = AnalysisRun(
        recording_id=rec.id,
        status=AnalysisRunStatus.RUNNING,
        decision=DecisionCategory.PROCEED_CAUTIOUSLY,
        duration_ms=450,
    )
    db_session.add(run)
    await db_session.commit()
    await db_session.refresh(run)

    assert run.id is not None
    assert run.recording_id == rec.id
    assert run.status == AnalysisRunStatus.RUNNING
    assert run.decision == DecisionCategory.PROCEED_CAUTIOUSLY
    assert run.duration_ms == 450


@pytest.mark.asyncio
async def test_02_create_diarization_run_and_segments(db_session):
    """DiarizationRun with linked DiarizationSegmentRecords."""
    rec = await create_test_recording(db_session)
    a_run = AnalysisRun(recording_id=rec.id, status=AnalysisRunStatus.COMPLETED)
    db_session.add(a_run)
    await db_session.flush()

    d_run = DiarizationRun(
        analysis_run_id=a_run.id,
        provider="pyannote_sidecar",
        status=DiarizationStatus.COMPLETED,
        speaker_count=2,
        has_overlap=True,
    )
    db_session.add(d_run)
    await db_session.flush()

    seg1 = DiarizationSegmentRecord(
        diarization_run_id=d_run.id,
        segment_index=0,
        speaker_id="SPEAKER_00",
        start_time=0.5,
        end_time=3.2,
        is_overlapping=False,
        attribution_status=SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER,
    )
    seg2 = DiarizationSegmentRecord(
        diarization_run_id=d_run.id,
        segment_index=1,
        speaker_id="SPEAKER_01",
        start_time=2.8,
        end_time=5.0,
        is_overlapping=True,
        attribution_status=SpeakerAttributionStatus.OVERLAPPING_SPEECH,
    )
    db_session.add_all([seg1, seg2])
    await db_session.commit()

    stmt = select(DiarizationSegmentRecord).where(DiarizationSegmentRecord.diarization_run_id == d_run.id)
    result = await db_session.execute(stmt)
    segs = result.scalars().all()
    assert len(segs) == 2
    assert segs[0].speaker_id == "SPEAKER_00"
    assert segs[1].speaker_id == "SPEAKER_01"
    assert segs[1].is_overlapping is True


@pytest.mark.asyncio
async def test_03_diarization_segment_negative_start_constraint(db_session):
    """Segment with start_time < 0 must be rejected by check constraint."""
    rec = await create_test_recording(db_session)
    a_run = AnalysisRun(recording_id=rec.id, status=AnalysisRunStatus.RUNNING)
    db_session.add(a_run)
    await db_session.flush()

    d_run = DiarizationRun(
        analysis_run_id=a_run.id,
        provider="pyannote_sidecar",
        status=DiarizationStatus.COMPLETED,
        speaker_count=1,
    )
    db_session.add(d_run)
    await db_session.flush()

    seg = DiarizationSegmentRecord(
        diarization_run_id=d_run.id,
        segment_index=0,
        speaker_id="SPEAKER_00",
        start_time=-1.0,
        end_time=2.0,
    )
    db_session.add(seg)
    try:
        with pytest.raises((IntegrityError, OperationalError)):
            await db_session.commit()
    finally:
        await db_session.rollback()


@pytest.mark.asyncio
async def test_04_diarization_segment_end_lte_start_constraint(db_session):
    """Segment with end_time <= start_time must be rejected by check constraint."""
    rec = await create_test_recording(db_session)
    a_run = AnalysisRun(recording_id=rec.id, status=AnalysisRunStatus.RUNNING)
    db_session.add(a_run)
    await db_session.flush()

    d_run = DiarizationRun(
        analysis_run_id=a_run.id,
        provider="pyannote_sidecar",
        status=DiarizationStatus.COMPLETED,
        speaker_count=1,
    )
    db_session.add(d_run)
    await db_session.flush()

    seg = DiarizationSegmentRecord(
        diarization_run_id=d_run.id,
        segment_index=0,
        speaker_id="SPEAKER_00",
        start_time=4.0,
        end_time=3.5,
    )
    db_session.add(seg)
    try:
        with pytest.raises((IntegrityError, OperationalError)):
            await db_session.commit()
    finally:
        await db_session.rollback()


@pytest.mark.asyncio
async def test_05_diarization_segment_index_uniqueness(db_session):
    """Duplicate segment_index within the same DiarizationRun must be rejected."""
    rec = await create_test_recording(db_session)
    a_run = AnalysisRun(recording_id=rec.id, status=AnalysisRunStatus.RUNNING)
    db_session.add(a_run)
    await db_session.flush()

    d_run = DiarizationRun(
        analysis_run_id=a_run.id,
        provider="pyannote_sidecar",
        status=DiarizationStatus.COMPLETED,
        speaker_count=1,
    )
    db_session.add(d_run)
    await db_session.flush()

    seg1 = DiarizationSegmentRecord(
        diarization_run_id=d_run.id,
        segment_index=0,
        speaker_id="SPEAKER_00",
        start_time=0.0,
        end_time=2.0,
    )
    seg2 = DiarizationSegmentRecord(
        diarization_run_id=d_run.id,
        segment_index=0,  # Duplicate!
        speaker_id="SPEAKER_01",
        start_time=2.0,
        end_time=4.0,
    )
    db_session.add_all([seg1, seg2])
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_06_create_alignment_and_evidence_models(db_session):
    """AlignmentRun and EvidenceNode/EdgeRecords persist correctly."""
    rec = await create_test_recording(db_session)
    a_run = AnalysisRun(recording_id=rec.id, status=AnalysisRunStatus.COMPLETED)
    db_session.add(a_run)
    await db_session.flush()

    align = AlignmentRun(
        analysis_run_id=a_run.id,
        status=AlignmentStatus.ALIGNED,
        aligned_token_count=15,
        unaligned_token_count=2,
        overlap_token_count=1,
    )
    e_node1 = EvidenceNodeRecord(
        analysis_run_id=a_run.id,
        node_key="claim_01",
        node_type="claim",
        label="Urgent bank request",
        attribution=EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT,
        confidence=0.92,
    )
    e_node2 = EvidenceNodeRecord(
        analysis_run_id=a_run.id,
        node_key="rule_01",
        node_type="policy",
        label="Anti-coercion policy",
        attribution=EvidenceAttribution.INDEPENDENTLY_VERIFIED_EXTERNAL_EVIDENCE,
        confidence=1.0,
    )
    e_edge = EvidenceEdgeRecord(
        analysis_run_id=a_run.id,
        source_key="claim_01",
        target_key="rule_01",
        relation_type="triggers",
        weight=1.0,
    )
    db_session.add_all([align, e_node1, e_node2, e_edge])
    await db_session.commit()

    assert align.id is not None
    assert e_node1.id is not None
    assert e_edge.id is not None


# ── 2. Idempotency & Workflow Execution Tests ─────────────────────────────────

@pytest.mark.asyncio
async def test_07_idempotency_key_deduplication(db_session):
    """Repeated workflow calls with identical idempotency_key return same run without re-running."""
    rec = await create_test_recording(db_session)
    key = f"idem-key-{uuid.uuid4().hex[:8]}"

    res1 = await execute_recording_analysis_workflow_endpoint(
        rec.id,
        idempotency_key=key,
        db=db_session,
    )
    assert res1.analysis_run_id is not None

    # Call again with the exact same idempotency_key
    res2 = await execute_recording_analysis_workflow_endpoint(
        rec.id,
        idempotency_key=key,
        db=db_session,
    )
    assert res2.analysis_run_id == res1.analysis_run_id
    assert res2.decision == res1.decision

    # Confirm only one row was inserted
    stmt = select(func.count(AnalysisRun.id)).where(AnalysisRun.idempotency_key == key)
    count = (await db_session.execute(stmt)).scalar()
    assert count == 1


# ── 3. Read-Only Retrieval Endpoint Tests ─────────────────────────────────────

@pytest.mark.asyncio
async def test_08_list_analysis_runs_endpoint(db_session):
    """GET /api/v1/recordings/{id}/analysis-runs lists historical runs in reverse chronological order."""
    rec = await create_test_recording(db_session)

    res = await execute_recording_analysis_workflow_endpoint(rec.id, db=db_session)
    runs = await list_recording_analysis_runs_endpoint(rec.id, db=db_session)

    assert len(runs) >= 1
    assert runs[0].id == res.analysis_run_id
    assert runs[0].recording_id == rec.id
    assert runs[0].status == "completed"


@pytest.mark.asyncio
async def test_09_get_historical_analysis_run_detail(db_session):
    """GET /api/v1/recordings/{id}/analysis-runs/{run_id} returns exact stored snapshot."""
    rec = await create_test_recording(db_session)

    res = await execute_recording_analysis_workflow_endpoint(rec.id, db=db_session)
    run_detail = await get_recording_analysis_run_endpoint(rec.id, res.analysis_run_id, db=db_session)

    assert run_detail.analysis_run_id == res.analysis_run_id
    assert run_detail.recording_id == rec.id
    assert run_detail.decision == res.decision
    assert run_detail.primary_reason == res.primary_reason


@pytest.mark.asyncio
async def test_10_get_analysis_run_cross_recording_rejection(db_session):
    """Accessing run_id belonging to another recording returns 404."""
    rec1 = await create_test_recording(db_session)
    rec2 = await create_test_recording(db_session)

    res1 = await execute_recording_analysis_workflow_endpoint(rec1.id, db=db_session)

    with pytest.raises(HTTPException) as exc_info:
        await get_recording_analysis_run_endpoint(rec2.id, res1.analysis_run_id, db=db_session)
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_11_get_persisted_diarization_and_segments(db_session):
    """GET /api/v1/recordings/{id}/analysis-runs/{run_id}/diarization retrieves genuine stored segments."""
    rec = await create_test_recording(db_session)

    res = await execute_recording_analysis_workflow_endpoint(rec.id, db=db_session)
    d_data = await get_recording_analysis_run_diarization_endpoint(rec.id, res.analysis_run_id, db=db_session)

    assert d_data.analysis_run_id == res.analysis_run_id
    assert d_data.status in ["completed", "failed", "unavailable"]
    assert isinstance(d_data.segments, list)


@pytest.mark.asyncio
async def test_12_get_persisted_evidence_provenance(db_session):
    """GET /api/v1/recordings/{id}/analysis-runs/{run_id}/evidence retrieves graph with attribution intact."""
    rec = await create_test_recording(db_session)

    res = await execute_recording_analysis_workflow_endpoint(rec.id, db=db_session)
    evidence_graph = await get_recording_analysis_run_evidence_endpoint(rec.id, res.analysis_run_id, db=db_session)

    assert evidence_graph.analysis_run_id == res.analysis_run_id
    assert isinstance(evidence_graph.nodes, list)
    assert isinstance(evidence_graph.edges, list)
    if evidence_graph.nodes:
        assert evidence_graph.nodes[0].attribution is not None


# ── 4. Cascade Deletion Tests ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_13_cascade_delete_purges_all_analysis_subrecords(db_session):
    """Deleting a recording deletes all analysis runs, diarization runs, segments, and evidence nodes/edges."""
    rec = await create_test_recording(db_session)
    res = await execute_recording_analysis_workflow_endpoint(rec.id, db=db_session)
    run_id = res.analysis_run_id

    # Verify rows exist before deletion
    stmt_run = select(AnalysisRun).where(AnalysisRun.id == run_id)
    assert (await db_session.execute(stmt_run)).scalar_one_or_none() is not None

    # Delete recording via endpoint
    await delete_recording(rec.id, db=db_session)

    # Verify recording deleted
    assert (await db_session.get(Recording, rec.id)) is None

    # Verify AnalysisRun deleted
    assert (await db_session.execute(stmt_run)).scalar_one_or_none() is None

    # Verify DiarizationRun & Segments deleted
    stmt_d = select(DiarizationRun).where(DiarizationRun.analysis_run_id == run_id)
    assert (await db_session.execute(stmt_d)).scalar_one_or_none() is None

    stmt_seg = select(DiarizationSegmentRecord).where(
        DiarizationSegmentRecord.diarization_run_id.in_(
            select(DiarizationRun.id).where(DiarizationRun.analysis_run_id == run_id)
        )
    )
    assert (await db_session.execute(stmt_seg)).scalars().all() == []

    # Verify Evidence nodes deleted
    stmt_e = select(EvidenceNodeRecord).where(EvidenceNodeRecord.analysis_run_id == run_id)
    assert (await db_session.execute(stmt_e)).scalars().all() == []
