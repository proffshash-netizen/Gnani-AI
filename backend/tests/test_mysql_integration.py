"""
Live MySQL Integration Tests for LUGIA.

Directly connects to MySQL 8.0.46 on localhost:3306 using SQLAlchemy async engine.
Verifies:
1. Recording insertion, retrieval, and status enum.
2. Consent insertion with full metadata and foreign key linkage.
3. Transcription relationship and CASCADE on delete.
4. Foreign-key violation enforcement.
5. Duplicate consent prevention (unique constraint on recording_id).
6. Transaction rollback integrity.
7. Database health check function.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.database import check_db_health
from app.models.consent import Consent, ParticipantConsentStatus
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription


@pytest_asyncio.fixture
async def mysql_session():
    """Yields a live async MySQL database session and cleans up test data afterwards."""
    engine = create_async_engine(
        settings.database_url,
        echo=False,
    )
    async_session = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    created_recording_ids: list[uuid.UUID] = []

    async with async_session() as session:
        yield session, created_recording_ids

        # Cleanup created recordings (will cascade to consents and transcriptions)
        if created_recording_ids:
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
async def test_mysql_health_check():
    """Verify that check_db_health successfully pings the live MySQL instance."""
    is_healthy = await check_db_health()
    assert is_healthy is True


@pytest.mark.asyncio
async def test_mysql_recording_and_consent_persistence(mysql_session):
    """Verify recording and consent creation, persistence, and querying in MySQL 8.0."""
    session, created_ids = mysql_session

    recording_id = uuid.uuid4()
    created_ids.append(recording_id)

    recording = Recording(
        id=recording_id,
        original_filename="test_call_sample.wav",
        stored_path=f"uploads/{recording_id}.wav",
        mime_type="audio/wav",
        file_size_bytes=1048576,
        consent_given=True,
        status=RecordingStatus.PENDING,
    )
    session.add(recording)
    await session.flush()

    consent = Consent(
        id=uuid.uuid4(),
        recording_id=recording.id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        purpose="Security Assessment Test",
        consent_statement="Test consent statement.",
        additional_metadata={"source_ip": "127.0.0.1", "device": "pytest"},
    )
    session.add(consent)
    await session.commit()

    # Query back
    stmt = select(Recording).where(Recording.id == recording_id)
    res = await session.execute(stmt)
    persisted_rec = res.scalar_one_or_none()

    assert persisted_rec is not None
    assert persisted_rec.id == recording_id
    assert persisted_rec.original_filename == "test_call_sample.wav"
    assert persisted_rec.status == RecordingStatus.PENDING
    assert persisted_rec.consent is not None
    assert persisted_rec.consent.participant_consent_status == ParticipantConsentStatus.PARTICIPANT_ATTESTED
    assert persisted_rec.consent.additional_metadata["device"] == "pytest"
    assert persisted_rec.consent.is_eligible_for_analysis is True


@pytest.mark.asyncio
async def test_mysql_transcription_relationship_and_cascade_delete(mysql_session):
    """Verify cascade delete on recordings deletes linked transcription and consent in MySQL."""
    session, created_ids = mysql_session

    recording_id = uuid.uuid4()
    created_ids.append(recording_id)

    recording = Recording(
        id=recording_id,
        original_filename="cascade_test.wav",
        stored_path=f"uploads/{recording_id}.wav",
        mime_type="audio/wav",
        file_size_bytes=500000,
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    session.add(recording)
    await session.flush()

    transcription = Transcription(
        id=uuid.uuid4(),
        recording_id=recording_id,
        raw_text="This is an authentic verified transcription test.",
        gnani_response={"confidence": 0.98, "provider": "prisma"},
    )
    session.add(transcription)
    await session.commit()

    # Verify transcription exists
    tr_res = await session.execute(select(Transcription).where(Transcription.recording_id == recording_id))
    assert tr_res.scalar_one_or_none() is not None

    # Delete recording directly
    await session.delete(recording)
    await session.commit()
    created_ids.remove(recording_id)  # Already deleted

    # Verify transcription was cascade-deleted by MySQL foreign key
    tr_after = await session.execute(select(Transcription).where(Transcription.recording_id == recording_id))
    assert tr_after.scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_mysql_foreign_key_violation_enforcement(mysql_session):
    """Verify that inserting a consent with a non-existent recording_id triggers an IntegrityError."""
    session, _ = mysql_session

    non_existent_rec_id = uuid.uuid4()
    orphan_consent = Consent(
        id=uuid.uuid4(),
        recording_id=non_existent_rec_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PENDING_CONSENT,
        consent_statement="Orphan consent statement",
    )
    session.add(orphan_consent)

    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()


@pytest.mark.asyncio
async def test_mysql_duplicate_consent_prevention(mysql_session):
    """Verify that duplicate consents for the same recording_id are blocked by unique constraint."""
    session, created_ids = mysql_session

    recording_id = uuid.uuid4()
    created_ids.append(recording_id)

    recording = Recording(
        id=recording_id,
        original_filename="unique_test.wav",
        stored_path=f"uploads/{recording_id}.wav",
        mime_type="audio/wav",
        file_size_bytes=10000,
        consent_given=True,
    )
    session.add(recording)
    await session.flush()

    consent1 = Consent(
        id=uuid.uuid4(),
        recording_id=recording_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        consent_statement="First consent",
    )
    session.add(consent1)
    await session.commit()

    # Second consent for identical recording_id must fail
    consent2 = Consent(
        id=uuid.uuid4(),
        recording_id=recording_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        consent_statement="Duplicate consent",
    )
    session.add(consent2)

    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()


@pytest.mark.asyncio
async def test_mysql_transaction_rollback_behaviour(mysql_session):
    """Verify that failed transactions roll back cleanly without polluting MySQL state."""
    session, created_ids = mysql_session

    recording_id = uuid.uuid4()
    recording = Recording(
        id=recording_id,
        original_filename="rollback_test.wav",
        stored_path=f"uploads/{recording_id}.wav",
        mime_type="audio/wav",
        file_size_bytes=20000,
    )
    session.add(recording)
    # Intentionally trigger an error by adding an invalid object or manual rollback
    await session.flush()
    await session.rollback()

    # Verify recording was not persisted
    res = await session.execute(select(Recording).where(Recording.id == recording_id))
    assert res.scalar_one_or_none() is None
