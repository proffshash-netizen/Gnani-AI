"""
Phase 4.9.10 Human Annotation Workbench & Inter-Annotator Agreement Test Suite.

Verifies:
1. Audio streaming endpoint access control, mime-type, and file streaming.
2. Annotation drafting, persistence, token validation, and error on inverted boundaries.
3. Annotator isolation (Annotator B cannot access Annotator A's drafts).
4. Modification restrictions (locked sets cannot be modified).
5. Formal review workflow (draft -> submit -> review -> approved/rejected/revision_required).
6. Inter-annotator agreement engine (concordance calculation across independent sets).
7. Single-annotator agreement fallback (reports NOT_ASSESSED, not accuracy).
8. Approved annotation sets unlock empirical boundary accuracy evaluation in Phase 4.9.9 engine.
9. Cascade deletion: deleting a recording cleanly removes all associated annotation records.
"""
from __future__ import annotations

import os
import uuid
import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select, delete

from main import app
from app.config import settings
from app.database import get_db
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription
from app.models.analysis_run import AnalysisRun, AnalysisRunStatus
from app.models.alignment_run import AlignmentRun
from app.models.annotation import AnnotationSetRecord, AnnotationSetStatus, WordAnnotationRecord
from app.schemas.annotation import (
    AnnotationReviewAction,
    AnnotationSetCreate,
    AnnotationSetUpdate,
    WordAnnotationCreate,
)
from app.services.alignment.annotation_service import AnnotationService
from app.services.alignment.evaluation_schemas import (
    AnnotationCertainty,
    TokenScriptCategory,
    WordBoundaryEvaluationStatus,
)
from app.services.alignment.schemas import (
    AlignmentClassification,
    AlignmentStatus,
    TranscriptAudioCorrespondence,
    TranscriptProvenance,
)
from app.services.alignment.agreement_engine import (
    InterAnnotatorAgreementEngine,
    InterAnnotatorAgreementStatus,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@pytest.fixture
def genuine_audio_path():
    path = os.path.abspath("backend/tests/fixtures/lugia_two_speaker_test_16k.wav")
    assert os.path.isfile(path), f"Fixture audio not found at {path}"
    return path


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

        if created_recording_ids:
            try:
                await session.execute(delete(Recording).where(Recording.id.in_(created_recording_ids)))
                await session.commit()
            except Exception:
                await session.rollback()
    await engine.dispose()


@pytest.fixture
async def test_client(db_session):
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_audio_streaming_endpoint(test_client, db_session, genuine_audio_path):
    from app.models.user import User, UserRole
    from app.services.auth_service import create_session, hash_password

    user = User(
        id=uuid.uuid4(),
        username=f"audio_user_{uuid.uuid4().hex[:8]}",
        password_hash=hash_password("TestPass123!"),
        role=UserRole.ANNOTATOR,
    )
    db_session.add(user)
    await db_session.commit()
    token = await create_session(db_session, user)
    headers = {"Authorization": f"Bearer {token}"}

    rec_id = uuid.uuid4()
    recording = Recording(
        id=rec_id,
        original_filename="lugia_two_speaker_test_16k.wav",
        stored_path=genuine_audio_path,
        mime_type="audio/wav",
        file_size_bytes=os.path.getsize(genuine_audio_path),
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    db_session.add(recording)
    await db_session.commit()

    resp = await test_client.get(f"/api/v1/recordings/{rec_id}/audio", headers=headers)
    assert resp.status_code == 200
    assert "audio/wav" in resp.headers.get("content-type", "")
    assert len(resp.content) == os.path.getsize(genuine_audio_path)

    fake_id = uuid.uuid4()
    resp_404 = await test_client.get(f"/api/v1/recordings/{fake_id}/audio", headers=headers)
    assert resp_404.status_code == 404

    await db_session.delete(user)
    await db_session.commit()


@pytest.mark.asyncio
async def test_annotation_service_drafting_and_validation(db_session, genuine_audio_path):
    rec_id = uuid.uuid4()
    recording = Recording(
        id=rec_id,
        original_filename="test.wav",
        stored_path=genuine_audio_path,
        mime_type="audio/wav",
        file_size_bytes=os.path.getsize(genuine_audio_path),
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    db_session.add(recording)
    await db_session.commit()

    # Invalid timestamp bounds: start > end must raise ValueError
    bad_payload = AnnotationSetCreate(
        annotator_id="annotator_1",
        version="1.0.0",
        word_annotations=[
            WordAnnotationCreate(
                token_index=0,
                word="hello",
                start_time_seconds=2.5,
                end_time_seconds=1.0,
                certainty=AnnotationCertainty.VERIFIED,
                script_category=TokenScriptCategory.ENGLISH_LATIN,
            )
        ],
    )
    with pytest.raises(ValueError) as exc_info:
        await AnnotationService.create_annotation_set(db_session, rec_id, bad_payload)
    assert "Invalid timestamp bounds" in str(exc_info.value)

    # Valid payload creates draft set
    valid_payload = AnnotationSetCreate(
        annotator_id="annotator_1",
        version="1.0.0",
        methodology_notes="Annotated with Audacity listening pass",
        word_annotations=[
            WordAnnotationCreate(
                token_index=0,
                word="hello",
                start_time_seconds=0.5,
                end_time_seconds=0.9,
                certainty=AnnotationCertainty.VERIFIED,
                script_category=TokenScriptCategory.ENGLISH_LATIN,
            ),
            WordAnnotationCreate(
                token_index=1,
                word="vanakkam",
                start_time_seconds=1.0,
                end_time_seconds=1.6,
                certainty=AnnotationCertainty.VERIFIED,
                script_category=TokenScriptCategory.TAMIL_ROMANIZED,
            ),
        ],
    )
    new_set = await AnnotationService.create_annotation_set(db_session, rec_id, valid_payload)
    assert new_set.status == AnnotationSetStatus.DRAFT
    assert len(new_set.word_annotations) == 2
    assert new_set.annotator_id == "annotator_1"

    # Update draft
    update_payload = AnnotationSetUpdate(
        methodology_notes="Updated methodology notes",
        word_annotations=[
            WordAnnotationCreate(
                token_index=0,
                word="hello",
                start_time_seconds=0.52,
                end_time_seconds=0.88,
                certainty=AnnotationCertainty.VERIFIED,
                script_category=TokenScriptCategory.ENGLISH_LATIN,
            )
        ],
    )
    updated = await AnnotationService.update_annotation_set(
        db_session, rec_id, new_set.id, update_payload, annotator_id="annotator_1"
    )
    assert len(updated.word_annotations) == 1
    assert updated.word_annotations[0].start_time_seconds == 0.52


@pytest.mark.asyncio
async def test_annotator_isolation_and_review_workflow(db_session, genuine_audio_path):
    rec_id = uuid.uuid4()
    recording = Recording(
        id=rec_id,
        original_filename="test.wav",
        stored_path=genuine_audio_path,
        mime_type="audio/wav",
        file_size_bytes=os.path.getsize(genuine_audio_path),
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    db_session.add(recording)
    await db_session.commit()

    payload_a = AnnotationSetCreate(
        annotator_id="annotator_alice",
        word_annotations=[
            WordAnnotationCreate(
                token_index=0,
                word="test",
                start_time_seconds=0.1,
                end_time_seconds=0.4,
                certainty=AnnotationCertainty.VERIFIED,
            )
        ],
    )
    set_a = await AnnotationService.create_annotation_set(db_session, rec_id, payload_a)

    # Isolation check: Bob cannot access Alice's draft
    with pytest.raises(PermissionError):
        await AnnotationService.get_annotation_set(
            db_session, rec_id, set_a.id, current_annotator_id="annotator_bob"
        )

    # Bob cannot update Alice's draft
    with pytest.raises(PermissionError):
        await AnnotationService.update_annotation_set(
            db_session,
            rec_id,
            set_a.id,
            AnnotationSetUpdate(methodology_notes="Tampered"),
            annotator_id="annotator_bob",
        )

    # Alice submits
    submitted = await AnnotationService.submit_annotation_set(
        db_session, rec_id, set_a.id, annotator_id="annotator_alice"
    )
    assert submitted.status == AnnotationSetStatus.SUBMITTED

    # Submitted set cannot be directly edited
    with pytest.raises(ValueError):
        await AnnotationService.update_annotation_set(
            db_session,
            rec_id,
            set_a.id,
            AnnotationSetUpdate(methodology_notes="Attempt edit"),
            annotator_id="annotator_alice",
        )

    # Lead researcher reviews and approves
    review_action = AnnotationReviewAction(
        reviewer_id="lead_researcher_dr_k",
        action=AnnotationSetStatus.APPROVED,
        reviewer_notes="High agreement with acoustic markers.",
    )
    approved = await AnnotationService.review_annotation_set(db_session, rec_id, set_a.id, review_action)
    assert approved.status == AnnotationSetStatus.APPROVED
    assert approved.reviewer_id == "lead_researcher_dr_k"


@pytest.mark.asyncio
async def test_inter_annotator_agreement_engine(db_session, genuine_audio_path):
    rec_id = uuid.uuid4()
    recording = Recording(
        id=rec_id,
        original_filename="test.wav",
        stored_path=genuine_audio_path,
        mime_type="audio/wav",
        file_size_bytes=os.path.getsize(genuine_audio_path),
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    db_session.add(recording)
    await db_session.commit()

    # 0 sets -> NOT_ASSESSED
    rep_none = await AnnotationService.compare_annotators(db_session, rec_id)
    assert rep_none.status == InterAnnotatorAgreementStatus.NOT_ASSESSED

    # 1 set -> NOT_ASSESSED
    payload_a = AnnotationSetCreate(
        annotator_id="annotator_A",
        word_annotations=[
            WordAnnotationCreate(token_index=0, word="hello", start_time_seconds=1.00, end_time_seconds=1.50, certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.ENGLISH_LATIN),
            WordAnnotationCreate(token_index=1, word="world", start_time_seconds=1.60, end_time_seconds=2.10, certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.ENGLISH_LATIN),
        ],
    )
    set_a = await AnnotationService.create_annotation_set(db_session, rec_id, payload_a)
    await AnnotationService.submit_annotation_set(db_session, rec_id, set_a.id, annotator_id="annotator_A")

    rep_one = await AnnotationService.compare_annotators(db_session, rec_id)
    assert rep_one.status == InterAnnotatorAgreementStatus.NOT_ASSESSED

    # 2 sets -> COMPUTED
    payload_b = AnnotationSetCreate(
        annotator_id="annotator_B",
        word_annotations=[
            WordAnnotationCreate(token_index=0, word="hello", start_time_seconds=1.03, end_time_seconds=1.52, certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.ENGLISH_LATIN),
            WordAnnotationCreate(token_index=1, word="world", start_time_seconds=1.60, end_time_seconds=2.17, certainty=AnnotationCertainty.UNCERTAIN, script_category=TokenScriptCategory.ENGLISH_LATIN),
        ],
    )
    set_b = await AnnotationService.create_annotation_set(db_session, rec_id, payload_b)
    await AnnotationService.submit_annotation_set(db_session, rec_id, set_b.id, annotator_id="annotator_B")

    rep_cmp = await AnnotationService.compare_annotators(db_session, rec_id)
    assert rep_cmp.status == InterAnnotatorAgreementStatus.COMPUTED
    assert rep_cmp.both_placed_tokens == 2
    assert rep_cmp.mean_absolute_start_diff_ms == pytest.approx(15.0, abs=1.0)
    assert rep_cmp.certainty_disagreements == 1
    assert rep_cmp.percentage_within_50ms == pytest.approx(0.5, abs=0.01)
    assert rep_cmp.percentage_within_100ms == pytest.approx(1.0, abs=0.01)


@pytest.mark.asyncio
async def test_approved_reference_enables_empirical_evaluation(test_client, db_session, genuine_audio_path):
    rec_id = uuid.uuid4()
    recording = Recording(
        id=rec_id,
        original_filename="lugia_two_speaker_test_16k.wav",
        stored_path=genuine_audio_path,
        mime_type="audio/wav",
        file_size_bytes=os.path.getsize(genuine_audio_path),
        consent_given=True,
        status=RecordingStatus.COMPLETE,
    )
    db_session.add(recording)
    await db_session.flush()

    run_id = uuid.uuid4()
    analysis_run = AnalysisRun(
        id=run_id,
        recording_id=rec_id,
        status=AnalysisRunStatus.COMPLETED,
    )
    db_session.add(analysis_run)
    await db_session.flush()

    align_run = AlignmentRun(
        id=uuid.uuid4(),
        analysis_run_id=run_id,
        status=AlignmentStatus.ALIGNED,
        transcript_provenance=TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING,
        correspondence=TranscriptAudioCorrespondence.VERIFIED_SOURCE_ASSOCIATION,
        classification=AlignmentClassification.TRUST_ELIGIBLE_ALIGNMENT,
        word_boundary_accuracy_assessed=False,
        alignment_method="facebook/wav2vec2-base-960h",
        aligned_token_count=2,
        unaligned_token_count=0,
        overlap_token_count=0,
    )
    db_session.add(align_run)
    await db_session.commit()

    # 1. Before approved annotation: not_assessed
    resp_before = await test_client.get(f"/api/v1/recordings/{rec_id}/analysis-runs/{run_id}/alignment/evaluation")
    assert resp_before.status_code == 200
    assert resp_before.json()["evaluation_status"] == "not_assessed"

    # 2. Create annotation set directly via AnnotationService and approve it
    payload = AnnotationSetCreate(
        annotator_id="gold_standard_annotator",
        word_annotations=[
            WordAnnotationCreate(token_index=0, word="test", start_time_seconds=1.0, end_time_seconds=1.5, certainty=AnnotationCertainty.VERIFIED, script_category=TokenScriptCategory.ENGLISH_LATIN),
        ],
    )
    anno_set = await AnnotationService.create_annotation_set(db_session, rec_id, payload)
    await AnnotationService.submit_annotation_set(db_session, rec_id, anno_set.id, annotator_id="gold_standard_annotator")
    await AnnotationService.review_annotation_set(
        db_session,
        rec_id,
        anno_set.id,
        AnnotationReviewAction(reviewer_id="research_lead", action=AnnotationSetStatus.APPROVED),
    )

    # 3. After approval, endpoint retrieves approved set and returns empirical coverage
    resp_after = await test_client.get(f"/api/v1/recordings/{rec_id}/analysis-runs/{run_id}/alignment/evaluation")
    assert resp_after.status_code == 200
    eval_data = resp_after.json()
    assert eval_data["human_annotated_tokens_count"] == 1


@pytest.mark.asyncio
async def test_cascade_deletion(db_session, genuine_audio_path):
    rec_id = uuid.uuid4()
    recording = Recording(
        id=rec_id,
        original_filename="test.wav",
        stored_path=genuine_audio_path,
        mime_type="audio/wav",
        file_size_bytes=os.path.getsize(genuine_audio_path),
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    db_session.add(recording)
    await db_session.commit()

    payload = AnnotationSetCreate(
        annotator_id="annotator_temp",
        word_annotations=[
            WordAnnotationCreate(token_index=0, word="hello", start_time_seconds=0.1, end_time_seconds=0.5, certainty=AnnotationCertainty.VERIFIED)
        ],
    )
    anno_set = await AnnotationService.create_annotation_set(db_session, rec_id, payload)
    anno_id = anno_set.id

    # Verify rows exist in DB
    set_row = await db_session.get(AnnotationSetRecord, anno_id)
    assert set_row is not None

    # Delete recording directly
    await db_session.delete(recording)
    await db_session.commit()

    db_session.expunge_all()

    # Verify set was cascaded
    deleted_set = await db_session.get(AnnotationSetRecord, anno_id)
    assert deleted_set is None
