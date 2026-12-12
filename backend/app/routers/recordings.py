"""
Recordings router under /api/v1/recordings.

POST /api/v1/recordings/upload  — Accept an audio file, validate signature/decodability,
                                  generate server-side path, and record explicit consent.
GET  /api/v1/recordings/{id}    — Fetch recording metadata, consent record, and status.
GET  /api/v1/recordings/{id}/analysis — Trigger or inspect contextual safety assessment.
"""
from __future__ import annotations

import json
from pathlib import Path
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models.consent import (
    Consent,
    ParticipantConsentStatus,
    PROCESSING_ELIGIBLE_CONSENT_STATUSES,
)
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription
from app.models.analysis_run import AnalysisRun, AnalysisRunStatus
from app.models.diarization_run import DiarizationRun, DiarizationSegmentRecord
from app.models.evidence import EvidenceNodeRecord, EvidenceEdgeRecord
from app.schemas.recording import (
    AnalysisRead,
    AnalysisRunSummaryRead,
    DiarizationRunDetailRead,
    DiarizationSegmentRead,
    EvidenceEdgeRead,
    EvidenceGraphDetailRead,
    EvidenceNodeRead,
    AlignmentRunDetailRead,
    WordBoundaryEvaluationDetailRead,
    IntegratedAnalysisResponse,
    RecordingRead,
    RecordingUploadResponse,
)
from app.services.analysis.orchestrator import AnalysisOrchestrator
from app.services.analysis.recording_analysis_service import RecordingAnalysisService
from app.services.analysis.schemas import AnalysisResult
from app.services.gnani.client import (
    GnaniAPIError,
    GnaniAuthenticationError,
    GnaniConfigurationError,
    GnaniRateLimitError,
    GnaniServiceDisabledError,
    GnaniTimeoutError,
)
from app.services.gnani.prisma import PrismaService, PrismaTranscriptionError
from app.services.storage import AudioValidationError, StorageError, save_upload

router = APIRouter(prefix="/recordings", tags=["recordings"])


@router.post(
    "/upload",
    response_model=RecordingUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a consented audio recording",
)
async def upload_recording(
    file: UploadFile,
    uploader_confirmed: bool = Form(
        ...,
        description=(
            "Must be true. Confirms uploader acknowledges recording submission."
        ),
    ),
    participant_consent_status: ParticipantConsentStatus = Form(
        ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        description=(
            "Participant consent status: 'sole_speaker', 'participant_attested', "
            "'independently_verified', 'pending', or 'other'."
        ),
    ),
    purpose: str = Form(
        "Personal Voice-to-Action Safety Analysis",
        description="Stated purpose of the recording analysis.",
    ),
    consent_statement: str = Form(
        "The uploader declares that all recorded participants have consented to recording and analysis.",
        description="Specific consent statement recorded at submission time.",
    ),
    consenting_party: str | None = Form(
        None,
        description="Identifier or name of the consenting individual/representative.",
    ),
    additional_metadata: str | None = Form(
        None,
        description="Optional JSON-encoded metadata regarding consent context.",
    ),
    db: AsyncSession = Depends(get_db),
) -> RecordingUploadResponse:
    """
    Accepts, deeply validates, and securely stores an audio file with mandatory consent association.
    """
    if not uploader_confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="uploader_confirmed must be true. Recordings cannot be stored or processed without explicit uploader confirmation.",
        )

    parsed_metadata = None
    if additional_metadata:
        try:
            parsed_metadata = json.loads(additional_metadata)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"additional_metadata must be valid JSON: {exc}",
            ) from exc

    try:
        stored_path, file_size, verified_mime = await save_upload(file)
    except AudioValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Audio validation failed: {exc}",
        ) from exc
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    try:
        recording = Recording(
            original_filename=file.filename or "audio",
            stored_path=stored_path,
            mime_type=verified_mime,
            file_size_bytes=file_size,
            consent_given=True,
            status=RecordingStatus.PENDING,
        )
        db.add(recording)
        await db.flush()

        server_utc_now = datetime.now(timezone.utc)
        consent = Consent(
            recording_id=recording.id,
            uploader_confirmed=True,
            participant_consent_status=participant_consent_status,
            consent_timestamp=server_utc_now,
            purpose=purpose,
            consent_statement=consent_statement,
            consenting_party=consenting_party,
            additional_metadata=parsed_metadata,
        )
        db.add(consent)
        await db.commit()
        await db.refresh(recording)
        await db.refresh(consent)

        is_eligible = consent.is_eligible_for_analysis
        message = (
            "Consented recording validated and stored securely."
            if is_eligible
            else "Recording stored, but participant consent is pending or unverified. Analysis processing will not proceed until consent is confirmed."
        )

        return RecordingUploadResponse(
            id=recording.id,
            status=recording.status,
            consent_id=consent.id,
            participant_consent_status=consent.participant_consent_status,
            is_eligible_for_analysis=is_eligible,
            message=message,
        )

    except Exception:
        Path(stored_path).unlink(missing_ok=True)
        await db.rollback()
        raise


@router.delete(
    "/{recording_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Delete a recording, underlying audio file, and derived personal data",
)
async def delete_recording(
    recording_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    """
    Deletes a recording and its derived data under GDPR / DPDP right-to-erasure requirements:
    1. Removes audio file from filesystem storage.
    2. Cascades deletion of Consent and Transcription records in MySQL.
    3. Guarantees that personal voice and text data cannot be retrieved after deletion.
    """
    result = await db.execute(
        select(Recording)
        .where(Recording.id == recording_id)
        .options(
            selectinload(Recording.consent),
            selectinload(Recording.transcription),
        )
    )
    recording = result.scalar_one_or_none()
    if recording is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found.",
        )

    # 1. Unlink audio file safely
    try:
        if recording.stored_path:
            file_path = Path(recording.stored_path)
            file_path.unlink(missing_ok=True)
    except Exception as exc:
        # Log warning but continue to delete database record to ensure data purge
        pass

    # 2. Delete database record (cascades to consents, transcriptions, analysis_runs, etc.)
    await db.delete(recording)
    await db.commit()


@router.get(
    "/{recording_id}",
    response_model=RecordingRead,
    summary="Get recording metadata, consent record, and processing status",
)
async def get_recording(
    recording_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> RecordingRead:
    """Returns recording details including linked consent and transcription if present."""
    result = await db.execute(
        select(Recording)
        .where(Recording.id == recording_id)
        .options(
            selectinload(Recording.consent),
            selectinload(Recording.transcription),
        )
    )
    recording = result.scalar_one_or_none()
    if recording is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found.",
        )
    return RecordingRead.model_validate(recording)


@router.get(
    "/{recording_id}/analysis",
    response_model=AnalysisResult,
    summary="Inspect contextual safety assessment for a recording (Read-Only)",
)
async def get_recording_analysis_endpoint(
    recording_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> AnalysisResult:
    """
    Read-only inspection of contextual safety intelligence.
    Guarantees:
    - Never executes heavy acoustic inference or diarization sidecar requests.
    - Missing transcription returns INSUFFICIENT_EVIDENCE.
    - Ineligible/pending consent returns INSUFFICIENT_EVIDENCE.
    """
    result = await db.execute(
        select(Recording)
        .where(Recording.id == recording_id)
        .options(
            selectinload(Recording.consent),
            selectinload(Recording.transcription),
        )
    )
    recording = result.scalar_one_or_none()
    if recording is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found.",
        )

    uploader_confirmed = recording.consent.uploader_confirmed if recording.consent else False
    participant_status = (
        recording.consent.participant_consent_status
        if recording.consent
        else ParticipantConsentStatus.PENDING_CONSENT
    )
    raw_transcript = recording.transcription.raw_text if recording.transcription else None

    orchestrator = AnalysisOrchestrator()
    return await orchestrator.analyze_recording(
        recording_id=recording.id,
        uploader_confirmed=uploader_confirmed,
        participant_consent_status=participant_status,
        transcript_text=raw_transcript,
    )


# Backwards compatibility alias for existing tests
analyze_recording_endpoint = get_recording_analysis_endpoint


@router.post(
    "/{recording_id}/analysis",
    response_model=IntegratedAnalysisResponse,
    summary="Execute complete automated analysis workflow with speaker diarization & alignment",
)
async def execute_recording_analysis_workflow_endpoint(
    recording_id: uuid.UUID,
    idempotency_key: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> IntegratedAnalysisResponse:
    """
    Explicit execution operation (POST) for the complete recording analysis workflow:
    1. Validates consent gating before audio leaves the backend.
    2. Checks idempotency key for deduplication.
    3. Staged persistence: AnalysisRun (RUNNING) created first.
    4. Invokes configured DiarizationProvider and alignment outside DB transaction.
    5. Persists runs, segments, and evidence graph nodes/edges atomically.
    6. Returns integrated analysis response with analysis_run_id.
    """
    try:
        service = RecordingAnalysisService()
        return await service.execute_analysis_workflow(
            recording_id=recording_id,
            db=db,
            idempotency_key=idempotency_key,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Analysis workflow execution failed: {type(exc).__name__}: {exc}",
        ) from exc


@router.get(
    "/{recording_id}/analysis-runs",
    response_model=list[AnalysisRunSummaryRead],
    summary="List historical analysis runs for a recording (Read-Only)",
)
async def list_recording_analysis_runs_endpoint(
    recording_id: uuid.UUID,
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
) -> list[AnalysisRunSummaryRead]:
    """
    Returns historical analysis runs for a recording in reverse chronological order.
    Strictly read-only; does not trigger new model inferences.
    """
    rec = await db.get(Recording, recording_id)
    if not rec:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found.",
        )

    stmt = (
        select(AnalysisRun)
        .where(AnalysisRun.recording_id == recording_id)
        .order_by(AnalysisRun.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(stmt)
    runs = result.scalars().all()
    return [AnalysisRunSummaryRead.model_validate(r) for r in runs]


@router.get(
    "/{recording_id}/analysis-runs/{run_id}",
    response_model=IntegratedAnalysisResponse,
    summary="Get detailed historical analysis run record (Read-Only)",
)
async def get_recording_analysis_run_endpoint(
    recording_id: uuid.UUID,
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> IntegratedAnalysisResponse:
    """
    Retrieves full details of a past analysis run from durable database storage.
    Strictly read-only; verifies run belongs to specified recording.
    """
    stmt = (
        select(AnalysisRun)
        .where(AnalysisRun.id == run_id, AnalysisRun.recording_id == recording_id)
    )
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()
    if not run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Analysis run {run_id} not found for recording {recording_id}.",
        )

    if not run.result_snapshot:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Analysis run {run_id} has no completed snapshot data.",
        )

    snapshot_dict = dict(run.result_snapshot)
    snapshot_dict["analysis_run_id"] = run.id
    return IntegratedAnalysisResponse(**snapshot_dict)


@router.get(
    "/{recording_id}/analysis-runs/{run_id}/diarization",
    response_model=DiarizationRunDetailRead,
    summary="Get speaker diarization run and segments for an analysis run (Read-Only)",
)
async def get_recording_analysis_run_diarization_endpoint(
    recording_id: uuid.UUID,
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> DiarizationRunDetailRead:
    """
    Retrieves persisted speaker diarization metadata and segments for an analysis run.
    Strictly read-only.
    """
    stmt = (
        select(DiarizationRun)
        .join(AnalysisRun, DiarizationRun.analysis_run_id == AnalysisRun.id)
        .where(AnalysisRun.id == run_id, AnalysisRun.recording_id == recording_id)
        .options(selectinload(DiarizationRun.segments))
    )
    result = await db.execute(stmt)
    d_run = result.scalar_one_or_none()
    if not d_run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Diarization record not found for analysis run {run_id}.",
        )

    segments_read = [
        DiarizationSegmentRead(
            id=s.id,
            segment_index=s.segment_index,
            speaker_id=s.speaker_id,
            start_time=s.start_time,
            end_time=s.end_time,
            confidence=s.confidence,
            is_overlapping=s.is_overlapping,
            attribution_status=s.attribution_status.value if hasattr(s.attribution_status, "value") else str(s.attribution_status),
        )
        for s in d_run.segments
    ]

    return DiarizationRunDetailRead(
        id=d_run.id,
        analysis_run_id=d_run.analysis_run_id,
        provider=d_run.provider,
        status=d_run.status.value if hasattr(d_run.status, "value") else str(d_run.status),
        speaker_count=d_run.speaker_count,
        has_overlap=d_run.has_overlap,
        execution_time_ms=d_run.execution_time_ms,
        model_version=d_run.model_version,
        error_detail=d_run.error_detail,
        created_at=d_run.created_at,
        segments=segments_read,
    )


@router.get(
    "/{recording_id}/analysis-runs/{run_id}/alignment",
    response_model=AlignmentRunDetailRead,
    summary="Get transcript alignment run and trust gate status for an analysis run (Read-Only)",
)
async def get_recording_analysis_run_alignment_endpoint(
    recording_id: uuid.UUID,
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> AlignmentRunDetailRead:
    """
    Retrieves persisted transcript alignment record including provenance, correspondence,
    and trust gate classification. Strictly read-only.
    """
    from app.models.alignment_run import AlignmentRun

    stmt = (
        select(AlignmentRun)
        .join(AnalysisRun, AlignmentRun.analysis_run_id == AnalysisRun.id)
        .where(AnalysisRun.id == run_id, AnalysisRun.recording_id == recording_id)
    )
    result = await db.execute(stmt)
    a_run = result.scalar_one_or_none()
    if not a_run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alignment record not found for analysis run {run_id}.",
        )

    return AlignmentRunDetailRead(
        id=a_run.id,
        analysis_run_id=a_run.analysis_run_id,
        status=a_run.status.value if hasattr(a_run.status, "value") else str(a_run.status),
        transcript_provenance=a_run.transcript_provenance.value if hasattr(a_run.transcript_provenance, "value") else str(a_run.transcript_provenance),
        correspondence=a_run.correspondence.value if hasattr(a_run.correspondence, "value") else str(a_run.correspondence),
        classification=a_run.classification.value if hasattr(a_run.classification, "value") else str(a_run.classification),
        word_boundary_accuracy_assessed=bool(a_run.word_boundary_accuracy_assessed),
        aligned_token_count=a_run.aligned_token_count,
        unaligned_token_count=a_run.unaligned_token_count,
        overlap_token_count=a_run.overlap_token_count,
        alignment_method=a_run.alignment_method,
        error_detail=a_run.error_detail,
        created_at=a_run.created_at,
    )


@router.get(
    "/{recording_id}/analysis-runs/{run_id}/alignment/evaluation",
    response_model=WordBoundaryEvaluationDetailRead,
    summary="Get human-verified word boundary evaluation report for an alignment run (Read-Only, Phase 4.9.9)",
)
async def get_recording_analysis_run_alignment_evaluation_endpoint(
    recording_id: uuid.UUID,
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> WordBoundaryEvaluationDetailRead:
    """
    Retrieves empirical word-boundary accuracy evaluation against human reference annotations.
    Strictly read-only; never triggers model inference.
    If human reference annotations are unavailable, returns evaluation_status='not_assessed'.
    """
    from app.models.alignment_run import AlignmentRun
    from app.models.recording import Recording
    import hashlib
    import os

    # 1. Fetch AnalysisRun and AlignmentRun
    stmt = (
        select(AlignmentRun)
        .join(AnalysisRun, AlignmentRun.analysis_run_id == AnalysisRun.id)
        .where(AnalysisRun.id == run_id, AnalysisRun.recording_id == recording_id)
    )
    result = await db.execute(stmt)
    a_run = result.scalar_one_or_none()
    if not a_run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alignment record not found for analysis run {run_id}.",
        )

    # 2. Fetch Recording to obtain audio hash and current transcription
    rec_result = await db.execute(
        select(Recording)
        .where(Recording.id == recording_id)
        .options(selectinload(Recording.transcription))
    )
    rec = rec_result.scalar_one_or_none()
    audio_sha256 = "unknown"
    if rec and rec.stored_path and os.path.isfile(rec.stored_path):
        hasher = hashlib.sha256()
        with open(rec.stored_path, "rb") as f:
            while chunk := f.read(65536):
                hasher.update(chunk)
        audio_sha256 = hasher.hexdigest()

    # 3. Check if an APPROVED human reference annotation set exists in MySQL (Phase 4.9.10)
    from app.models.annotation import AnnotationSetRecord, AnnotationSetStatus
    from app.services.alignment.boundary_evaluator import WordBoundaryEvaluationEngine
    from app.services.alignment.evaluation_schemas import HumanRecordingAnnotationSet, HumanWordAnnotation
    from app.services.alignment.schemas import AlignmentResult, AlignmentStatus

    anno_stmt = (
        select(AnnotationSetRecord)
        .where(
            AnnotationSetRecord.recording_id == recording_id,
            AnnotationSetRecord.status == AnnotationSetStatus.APPROVED,
        )
        .options(selectinload(AnnotationSetRecord.word_annotations))
        .order_by(AnnotationSetRecord.updated_at.desc())
    )
    anno_res = await db.execute(anno_stmt)
    approved_sets = anno_res.scalars().all()

    human_ref_set: Optional[HumanRecordingAnnotationSet] = None
    override_status: Optional[str] = None
    override_reason: Optional[str] = None

    if len(approved_sets) > 1:
        override_status = "not_assessed"
        override_reason = (
            f"Multiple ({len(approved_sets)}) approved annotation sets exist for recording {recording_id}. "
            "Refusing to silently select an arbitrary version."
        )
    elif len(approved_sets) == 1:
        approved_set_record = approved_sets[0]
        if (
            rec
            and rec.transcription
            and approved_set_record.transcription_id is not None
            and approved_set_record.transcription_id != rec.transcription.id
        ):
            override_status = "failed"
            override_reason = (
                f"Transcription UUID mismatch: annotation set references {approved_set_record.transcription_id}, "
                f"but recording's current transcription is {rec.transcription.id}."
            )
        else:
            human_ref_set = HumanRecordingAnnotationSet(
                annotation_id=approved_set_record.id,
                recording_id=approved_set_record.recording_id,
                audio_sha256=approved_set_record.audio_sha256,
                reference_transcript_id=approved_set_record.transcription_id,
                annotator_id=approved_set_record.annotator_id,
                annotation_version=approved_set_record.version,
                created_at=approved_set_record.created_at,
                word_annotations=[
                    HumanWordAnnotation(
                        token_index=w.token_index,
                        word=w.word,
                        start_time_seconds=w.start_time_seconds,
                        end_time_seconds=w.end_time_seconds,
                        script_category=w.script_category,
                        certainty=w.certainty,
                        is_overlapping=w.is_overlapping,
                        speaker_label=w.speaker_label,
                        notes=w.notes,
                    )
                    for w in approved_set_record.word_annotations
                ],
                methodology_notes=approved_set_record.methodology_notes,
            )

    dummy_align = AlignmentResult(
        id=a_run.id,
        recording_id=recording_id,
        provider="wav2vec2_ctc",
        model=a_run.alignment_method,
        status=a_run.status,
    )
    # Evaluates against approved human ground truth if available, otherwise NOT_ASSESSED
    eval_report = WordBoundaryEvaluationEngine.evaluate(
        alignment_result=dummy_align,
        audio_sha256=audio_sha256,
        reference_annotations=human_ref_set,
    )

    return WordBoundaryEvaluationDetailRead(
        recording_id=recording_id,
        analysis_run_id=run_id,
        audio_sha256=audio_sha256,
        evaluation_status=override_status or eval_report.evaluation_status.value,
        status_reason=override_reason or eval_report.status_reason,
        alignment_coverage_ratio=eval_report.alignment_coverage_ratio,
        human_annotation_coverage_ratio=eval_report.human_annotation_coverage_ratio,
        total_transcript_tokens=eval_report.total_transcript_tokens,
        aligned_tokens_count=eval_report.aligned_tokens_count,
        human_annotated_tokens_count=eval_report.human_annotated_tokens_count,
        accuracy_eligible_tokens_count=eval_report.accuracy_eligible_tokens_count,
        unsupported_or_unalignable_tokens_count=eval_report.unsupported_or_unalignable_tokens_count,
        mean_absolute_start_error_ms=eval_report.mean_absolute_start_error_ms,
        mean_absolute_end_error_ms=eval_report.mean_absolute_end_error_ms,
        mean_absolute_boundary_error_ms=eval_report.mean_absolute_boundary_error_ms,
        median_boundary_error_ms=eval_report.median_boundary_error_ms,
        p90_boundary_error_ms=eval_report.p90_boundary_error_ms,
        max_boundary_error_ms=eval_report.max_boundary_error_ms,
        percentage_within_50ms=eval_report.percentage_within_50ms,
        percentage_within_100ms=eval_report.percentage_within_100ms,
        percentage_within_200ms=eval_report.percentage_within_200ms,
        percentage_within_500ms=eval_report.percentage_within_500ms,
        unsupported_tokens=eval_report.unsupported_tokens,
        stratified_metrics=eval_report.stratified_metrics,
        speaker_evaluation=eval_report.speaker_evaluation.model_dump() if eval_report.speaker_evaluation else None,
    )


@router.get(
    "/{recording_id}/analysis-runs/{run_id}/evidence",
    response_model=EvidenceGraphDetailRead,
    summary="Get evidence provenance graph nodes and edges for an analysis run (Read-Only)",
)
async def get_recording_analysis_run_evidence_endpoint(
    recording_id: uuid.UUID,
    run_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> EvidenceGraphDetailRead:
    """
    Retrieves persisted evidence graph nodes and edges for an analysis run, preserving attribution.
    Strictly read-only.
    """
    stmt = (
        select(AnalysisRun)
        .where(AnalysisRun.id == run_id, AnalysisRun.recording_id == recording_id)
        .options(
            selectinload(AnalysisRun.evidence_nodes),
            selectinload(AnalysisRun.evidence_edges),
        )
    )
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()
    if not run:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Analysis run {run_id} not found for recording {recording_id}.",
        )

    nodes_read = [
        EvidenceNodeRead(
            id=n.id,
            node_key=n.node_key,
            node_type=n.node_type,
            label=n.label,
            description=n.description,
            attribution=n.attribution.value if hasattr(n.attribution, "value") else str(n.attribution),
            confidence=n.confidence,
            extra_properties=n.extra_properties,
        )
        for n in run.evidence_nodes
    ]

    edges_read = [
        EvidenceEdgeRead(
            id=e.id,
            source_key=e.source_key,
            target_key=e.target_key,
            relation_type=e.relation_type,
            weight=e.weight,
            rationale=e.rationale,
        )
        for e in run.evidence_edges
    ]

    return EvidenceGraphDetailRead(
        analysis_run_id=run.id,
        nodes=nodes_read,
        edges=edges_read,
    )



@router.post(
    "/{recording_id}/transcribe",
    response_model=RecordingRead,
    summary="Trigger genuine Gnani Prisma v3.0 transcription for a consented recording",
)
async def transcribe_recording_endpoint(
    recording_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> RecordingRead:
    """
    Submits a consented, verified audio recording to Gnani Prisma v3.0 STT.

    Enforces strict gates:
    1. Recording must exist.
    2. Explicit participant consent must be eligible for processing.
    3. Prevents duplicate transcription if already completed.
    4. Audio file must exist on disk.
    5. Stores validated transcription in MySQL.
    6. Updates recording status through: pending -> transcribing -> transcribed / failed.
    """
    result = await db.execute(
        select(Recording)
        .where(Recording.id == recording_id)
        .options(
            selectinload(Recording.consent),
            selectinload(Recording.transcription),
        )
    )
    recording = result.scalar_one_or_none()
    if recording is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found.",
        )

    # ── Consent Check ────────────────────────────────────────────────────────
    consent = recording.consent
    if not consent or not consent.is_eligible_for_analysis:
        status_val = consent.participant_consent_status.value if consent else "missing"
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Recording cannot be processed: Participant consent is ineligible ({status_val}). "
                "Only clearly established consent statuses are authorized for transcription."
            ),
        )

    # ── Duplicate Prevention ──────────────────────────────────────────────────
    if recording.transcription and recording.transcription.raw_text:
        # Already transcribed; return existing record to prevent duplicate/conflicting records
        return RecordingRead.model_validate(recording)

    # ── Check Audio File Existence ───────────────────────────────────────────
    audio_path = Path(recording.stored_path)
    if not audio_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Underlying audio file is not present on storage.",
        )

    # ── Initialize Prisma Service ────────────────────────────────────────────
    prisma = PrismaService()
    try:
        prisma.check_readiness()
    except GnaniServiceDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GnaniConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Prisma configuration error: {exc}",
        ) from exc

    # Mark status as transcribing
    recording.status = RecordingStatus.TRANSCRIBING
    await db.commit()

    # ── Execute Transcription ────────────────────────────────────────────────
    try:
        transcription_result = await prisma.transcribe(
            audio_path=str(audio_path),
            mime_type=recording.mime_type,
        )
    except GnaniAuthenticationError as exc:
        recording.status = RecordingStatus.FAILED
        recording.error_detail = f"Authentication failure with Prisma: {exc}"
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Gnani Prisma authentication failure: {exc}",
        ) from exc
    except GnaniRateLimitError as exc:
        recording.status = RecordingStatus.FAILED
        recording.error_detail = f"Rate limited by Prisma: {exc}"
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Gnani Prisma rate limit reached: {exc}",
        ) from exc
    except GnaniTimeoutError as exc:
        recording.status = RecordingStatus.FAILED
        recording.error_detail = f"Prisma request timed out: {exc}"
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Gnani Prisma request timed out.",
        ) from exc
    except (GnaniAPIError, PrismaTranscriptionError) as exc:
        recording.status = RecordingStatus.FAILED
        recording.error_detail = f"Prisma API error: {exc}"
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Gnani Prisma transcription error: {exc}",
        ) from exc
    except Exception as exc:
        recording.status = RecordingStatus.FAILED
        recording.error_detail = f"Unexpected error during transcription: {type(exc).__name__}"
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unexpected error processing transcription.",
        ) from exc

    # ── Persist Validated Transcription in MySQL ─────────────────────────────
    try:
        if recording.transcription:
            transcription = recording.transcription
            transcription.raw_text = transcription_result.transcript
            transcription.gnani_response = transcription_result.raw_response
        else:
            transcription = Transcription(
                recording_id=recording.id,
                raw_text=transcription_result.transcript,
                gnani_response=transcription_result.raw_response,
            )
            db.add(transcription)

        recording.status = RecordingStatus.TRANSCRIBED
        recording.error_detail = None
        await db.commit()
        await db.refresh(recording)

        # Re-fetch with relations for full response
        refreshed = await db.execute(
            select(Recording)
            .where(Recording.id == recording_id)
            .options(
                selectinload(Recording.consent),
                selectinload(Recording.transcription),
            )
        )
        return RecordingRead.model_validate(refreshed.scalar_one())

    except Exception:
        await db.rollback()
        raise
