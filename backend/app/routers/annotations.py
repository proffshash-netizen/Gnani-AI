"""
Annotations router under /api/v1/recordings/{recording_id}/annotations and related endpoints (Phase 4.9.10).

Provides:
- Audio streaming / playback endpoint with range requests and consent validation.
- Annotator drafting, submission, and strict isolation.
- Reviewer approval / rejection workflow.
- Inter-annotator agreement comparison.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import List, Optional
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.dependencies.auth import get_current_user, require_role
from app.models.annotation import AnnotationSetRecord, AnnotationSetStatus, WordAnnotationRecord
from app.models.recording import Recording
from app.models.user import User, UserRole
from app.schemas.annotation import (
    AnnotationReviewAction,
    AnnotationSetCreate,
    AnnotationSetRead,
    AnnotationSetUpdate,
)
from app.services.alignment.agreement_engine import (
    InterAnnotatorAgreementEngine,
    InterAnnotatorAgreementStatus,
    InterAnnotatorComparisonReport,
)

router = APIRouter(prefix="/recordings", tags=["annotations"])


def _calculate_file_sha256(filepath: str) -> str:
    """Calculate SHA-256 hash of a file on disk."""
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


# ── Audio Playback Endpoint ──────────────────────────────────────────────────

@router.get(
    "/{recording_id}/audio",
    summary="Stream or download consented audio for annotation workbench (Phase 4.9.10)",
)
async def get_recording_audio_stream(
    recording_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Returns audio file for playback in the annotation workbench.
    Enforces that recording exists, is stored on disk, and has consent verified.
    """
    stmt = select(Recording).where(Recording.id == recording_id)
    result = await db.execute(stmt)
    recording = result.scalar_one_or_none()

    if not recording:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found.",
        )

    if not recording.consent_given:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Audio playback denied: recording consent has not been granted.",
        )

    # Path traversal & symlink safety check
    from app.config import settings
    upload_root = Path(settings.upload_dir).resolve()
    fixtures_root = (Path(__file__).resolve().parent.parent.parent / "tests" / "fixtures").resolve()
    try:
        resolved_path = Path(recording.stored_path).resolve(strict=True)
    except (OSError, RuntimeError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Audio file for recording {recording_id} is missing or inaccessible on disk.",
        )

    if not (resolved_path.is_relative_to(upload_root) or resolved_path.is_relative_to(fixtures_root)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: audio path is outside authorized storage boundaries.",
        )

    if not resolved_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Audio file for recording {recording_id} is missing on disk.",
        )

    # Return FileResponse with no-store cache headers to prevent caching of sensitive audio
    return FileResponse(
        path=str(resolved_path),
        media_type=recording.mime_type or "audio/wav",
        filename=recording.original_filename or f"{recording_id}.wav",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


# ── Annotation Set CRUD & Workflow ───────────────────────────────────────────

@router.post(
    "/{recording_id}/annotations",
    response_model=AnnotationSetRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new draft annotation set for a recording",
)
async def create_annotation_set_endpoint(
    recording_id: uuid.UUID,
    payload: AnnotationSetCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AnnotationSetRead:
    """
    Creates a new ground-truth annotation set in DRAFT status.
    Derives annotator identity from the authenticated principal and rejects forged IDs.
    """
    if payload.annotator_id and payload.annotator_id != current_user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forged annotator_id: caller-supplied annotator_id does not match authenticated user.",
        )
    rec_result = await db.execute(
        select(Recording)
        .where(Recording.id == recording_id)
        .options(selectinload(Recording.transcription))
    )
    recording = rec_result.scalar_one_or_none()
    if not recording:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found.",
        )

    if not os.path.isfile(recording.stored_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Audio file not found on disk for recording {recording_id}.",
        )

    audio_sha256 = _calculate_file_sha256(recording.stored_path)
    transcription_id = recording.transcription.id if recording.transcription else None

    # Validate timestamps in word_annotations
    for wa in payload.word_annotations:
        if wa.start_time_seconds is not None and wa.end_time_seconds is not None:
            if wa.end_time_seconds <= wa.start_time_seconds:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid timestamp bounds for token '{wa.word}' at index {wa.token_index}: start ({wa.start_time_seconds}) must be < end ({wa.end_time_seconds})",
                )

    new_set = AnnotationSetRecord(
        recording_id=recording_id,
        transcription_id=transcription_id,
        annotator_id=current_user.username,
        version=payload.version,
        status=AnnotationSetStatus.DRAFT,
        audio_sha256=audio_sha256,
        methodology_notes=payload.methodology_notes,
    )
    db.add(new_set)
    await db.flush()  # assign new_set.id

    for wa in payload.word_annotations:
        word_rec = WordAnnotationRecord(
            annotation_set_id=new_set.id,
            token_index=wa.token_index,
            word=wa.word,
            start_time_seconds=wa.start_time_seconds,
            end_time_seconds=wa.end_time_seconds,
            script_category=wa.script_category,
            certainty=wa.certainty,
            is_overlapping=wa.is_overlapping,
            speaker_label=wa.speaker_label,
            notes=wa.notes,
        )
        db.add(word_rec)

    await db.commit()
    await db.refresh(new_set)
    return AnnotationSetRead.model_validate(new_set)


@router.get(
    "/{recording_id}/annotations",
    response_model=List[AnnotationSetRead],
    summary="List annotation sets for a recording",
)
async def list_annotation_sets_endpoint(
    recording_id: uuid.UUID,
    annotator_id: Optional[str] = Query(None, description="Filter sets by annotator (enforces isolation)"),
    status_filter: Optional[AnnotationSetStatus] = Query(None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> List[AnnotationSetRead]:
    """
    List annotation sets for a recording.
    Annotators can inspect their own draft/submitted sets; reviewers can inspect submitted/approved sets.
    """
    stmt = (
        select(AnnotationSetRecord)
        .where(AnnotationSetRecord.recording_id == recording_id)
        .options(selectinload(AnnotationSetRecord.word_annotations))
        .order_by(AnnotationSetRecord.created_at.desc())
    )

    if annotator_id:
        stmt = stmt.where(AnnotationSetRecord.annotator_id == annotator_id)
        if annotator_id != current_user.username:
            stmt = stmt.where(AnnotationSetRecord.status != AnnotationSetStatus.DRAFT)
    else:
        # Never expose another user's unsubmitted DRAFT sets
        stmt = stmt.where(
            (AnnotationSetRecord.status != AnnotationSetStatus.DRAFT)
            | (AnnotationSetRecord.annotator_id == current_user.username)
        )
    if status_filter:
        stmt = stmt.where(AnnotationSetRecord.status == status_filter)

    result = await db.execute(stmt)
    records = result.scalars().all()
    return [AnnotationSetRead.model_validate(r) for r in records]


# ── Inter-Annotator Agreement Endpoint (Defined BEFORE /{annotation_id} to avoid route shadowing) ──

@router.get(
    "/{recording_id}/annotations/comparison",
    response_model=InterAnnotatorComparisonReport,
    summary="Compute inter-annotator agreement between two independent annotation sets",
)
async def compare_annotation_sets_endpoint(
    recording_id: uuid.UUID,
    annotator_a: Optional[str] = Query(None, description="Annotator ID A (optional if only 2 exist)"),
    annotator_b: Optional[str] = Query(None, description="Annotator ID B (optional if only 2 exist)"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> InterAnnotatorComparisonReport:
    """
    Evaluates concordance between independent human annotators on the same genuine recording.
    If fewer than 2 independent sets exist, returns status='not_assessed'.
    """
    # 1. Fetch recording to get verified audio SHA-256
    rec_result = await db.execute(select(Recording).where(Recording.id == recording_id))
    recording = rec_result.scalar_one_or_none()
    if not recording:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recording {recording_id} not found.",
        )

    if not os.path.isfile(recording.stored_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Audio file missing on disk.",
        )

    audio_sha256 = _calculate_file_sha256(recording.stored_path)

    # 2. Fetch all non-draft sets for this recording (never leak unsubmitted DRAFT boundaries)
    stmt = (
        select(AnnotationSetRecord)
        .where(
            AnnotationSetRecord.recording_id == recording_id,
            AnnotationSetRecord.status != AnnotationSetStatus.DRAFT,
        )
        .options(selectinload(AnnotationSetRecord.word_annotations))
        .order_by(AnnotationSetRecord.created_at.desc())
    )
    result = await db.execute(stmt)
    all_sets = result.scalars().all()

    if len(all_sets) < 2:
        return InterAnnotatorComparisonReport(
            recording_id=recording_id,
            audio_sha256=audio_sha256,
            annotator_ids=[s.annotator_id for s in all_sets],
            status=InterAnnotatorAgreementStatus.NOT_ASSESSED,
            status_reason=f"Requires at least 2 independent annotation sets. Currently only {len(all_sets)} set(s) exist.",
        )

    set_a = None
    set_b = None

    if annotator_a and annotator_b:
        for s in all_sets:
            if s.annotator_id == annotator_a and set_a is None:
                set_a = s
            elif s.annotator_id == annotator_b and set_b is None:
                set_b = s
    else:
        # Pick the two most recent distinct annotators
        seen_annotators = {}
        for s in all_sets:
            if s.annotator_id not in seen_annotators:
                seen_annotators[s.annotator_id] = s
            if len(seen_annotators) == 2:
                break
        if len(seen_annotators) == 2:
            annotator_keys = list(seen_annotators.keys())
            set_a = seen_annotators[annotator_keys[0]]
            set_b = seen_annotators[annotator_keys[1]]

    if not set_a or not set_b:
        return InterAnnotatorComparisonReport(
            recording_id=recording_id,
            audio_sha256=audio_sha256,
            annotator_ids=[s.annotator_id for s in all_sets],
            status=InterAnnotatorAgreementStatus.NOT_ASSESSED,
            status_reason="Could not identify two distinct annotator sets matching criteria.",
        )

    # Compute agreement using InterAnnotatorAgreementEngine
    return InterAnnotatorAgreementEngine.compare_sets(
        recording_id=recording_id,
        audio_sha256=audio_sha256,
        set_a=set_a,
        set_b=set_b,
    )


@router.get(
    "/{recording_id}/annotations/{annotation_id}",
    response_model=AnnotationSetRead,
    summary="Get details of a specific annotation set",
)
async def get_annotation_set_endpoint(
    recording_id: uuid.UUID,
    annotation_id: uuid.UUID,
    current_annotator_id: Optional[str] = Query(None, description="Optional check; must match authenticated user"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AnnotationSetRead:
    """
    Fetch an annotation set by ID.
    Enforces isolation: draft sets of annotator A cannot be retrieved by annotator B.
    """
    if current_annotator_id is not None and current_annotator_id != current_user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forged current_annotator_id does not match authenticated user.",
        )
    stmt = (
        select(AnnotationSetRecord)
        .where(
            AnnotationSetRecord.id == annotation_id,
            AnnotationSetRecord.recording_id == recording_id,
        )
        .options(selectinload(AnnotationSetRecord.word_annotations))
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Annotation set {annotation_id} not found for recording {recording_id}.",
        )

    # Annotator isolation check:
    # DRAFT sets are strictly isolated to their authenticated owner
    if record.status == AnnotationSetStatus.DRAFT and record.annotator_id != current_user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Draft annotation sets are strictly isolated and cannot be viewed by other annotators.",
        )

    return AnnotationSetRead.model_validate(record)


@router.put(
    "/{recording_id}/annotations/{annotation_id}",
    response_model=AnnotationSetRead,
    summary="Update a draft annotation set",
)
async def update_annotation_set_endpoint(
    recording_id: uuid.UUID,
    annotation_id: uuid.UUID,
    payload: AnnotationSetUpdate,
    annotator_id: Optional[str] = Header(None, alias="X-Annotator-ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AnnotationSetRead:
    """
    Update tokens and metadata of a DRAFT or REVISION_REQUIRED annotation set.
    Locked sets (SUBMITTED, UNDER_REVIEW, APPROVED) cannot be directly modified.
    """
    stmt = (
        select(AnnotationSetRecord)
        .where(
            AnnotationSetRecord.id == annotation_id,
            AnnotationSetRecord.recording_id == recording_id,
        )
        .options(selectinload(AnnotationSetRecord.word_annotations))
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Annotation set {annotation_id} not found.",
        )

    if record.status not in (AnnotationSetStatus.DRAFT, AnnotationSetStatus.REVISION_REQUIRED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot edit annotation set with status '{record.status}'. Only 'draft' and 'revision_required' can be edited.",
        )

    if annotator_id is not None and annotator_id != current_user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forged X-Annotator-ID header does not match authenticated user.",
        )

    if record.annotator_id != current_user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Annotator '{current_user.username}' is not authorized to edit set owned by '{record.annotator_id}'.",
        )

    if payload.version:
        record.version = payload.version
    if payload.methodology_notes is not None:
        record.methodology_notes = payload.methodology_notes

    if payload.word_annotations is not None:
        # Validate timestamp bounds
        for wa in payload.word_annotations:
            if wa.start_time_seconds is not None and wa.end_time_seconds is not None:
                if wa.end_time_seconds <= wa.start_time_seconds:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=f"Invalid timestamp bounds for token '{wa.word}' at index {wa.token_index}: start ({wa.start_time_seconds}) must be < end ({wa.end_time_seconds})",
                    )

        # Clear existing word annotations and replace
        record.word_annotations.clear()
        await db.flush()

        for wa in payload.word_annotations:
            word_rec = WordAnnotationRecord(
                annotation_set_id=record.id,
                token_index=wa.token_index,
                word=wa.word,
                start_time_seconds=wa.start_time_seconds,
                end_time_seconds=wa.end_time_seconds,
                script_category=wa.script_category,
                certainty=wa.certainty,
                is_overlapping=wa.is_overlapping,
                speaker_label=wa.speaker_label,
                notes=wa.notes,
            )
            db.add(word_rec)

    await db.commit()
    await db.refresh(record)
    return AnnotationSetRead.model_validate(record)


@router.post(
    "/{recording_id}/annotations/{annotation_id}/submit",
    response_model=AnnotationSetRead,
    summary="Submit a draft annotation set for formal review",
)
async def submit_annotation_set_endpoint(
    recording_id: uuid.UUID,
    annotation_id: uuid.UUID,
    annotator_id: Optional[str] = Header(None, alias="X-Annotator-ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AnnotationSetRead:
    """
    Submits a draft or revision_required annotation set for review, transitioning it to SUBMITTED.
    """
    stmt = (
        select(AnnotationSetRecord)
        .where(
            AnnotationSetRecord.id == annotation_id,
            AnnotationSetRecord.recording_id == recording_id,
        )
        .options(selectinload(AnnotationSetRecord.word_annotations))
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Annotation set {annotation_id} not found.",
        )

    if record.status not in (AnnotationSetStatus.DRAFT, AnnotationSetStatus.REVISION_REQUIRED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Annotation set is already in '{record.status}' status and cannot be submitted.",
        )

    if annotator_id is not None and annotator_id != current_user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forged X-Annotator-ID header does not match authenticated user.",
        )

    if record.annotator_id != current_user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Annotator '{current_user.username}' is not authorized to submit set owned by '{record.annotator_id}'.",
        )

    record.status = AnnotationSetStatus.SUBMITTED
    await db.commit()
    await db.refresh(record)
    return AnnotationSetRead.model_validate(record)


@router.post(
    "/{recording_id}/annotations/{annotation_id}/review",
    response_model=AnnotationSetRead,
    summary="Review and approve, reject, or request revisions for an annotation set",
)
async def review_annotation_set_endpoint(
    recording_id: uuid.UUID,
    annotation_id: uuid.UUID,
    action: AnnotationReviewAction,
    reviewer: User = Depends(require_role(UserRole.REVIEWER, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> AnnotationSetRead:
    """
    Formal review gate. An authorized reviewer can set the status to APPROVED, REJECTED, or REVISION_REQUIRED.
    Only human-APPROVED sets become eligible for Phase 4.9.9 empirical accuracy evaluation.
    """
    stmt = (
        select(AnnotationSetRecord)
        .where(
            AnnotationSetRecord.id == annotation_id,
            AnnotationSetRecord.recording_id == recording_id,
        )
        .options(selectinload(AnnotationSetRecord.word_annotations))
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Annotation set {annotation_id} not found.",
        )

    if action.action not in (
        AnnotationSetStatus.APPROVED,
        AnnotationSetStatus.REJECTED,
        AnnotationSetStatus.REVISION_REQUIRED,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid review action '{action.action}'. Must be 'approved', 'rejected', or 'revision_required'.",
        )

    if action.reviewer_id and action.reviewer_id != reviewer.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forged reviewer_id: caller-supplied reviewer_id does not match authenticated reviewer.",
        )

    if reviewer.username == record.annotator_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-approval or self-review is prohibited: reviewer cannot match annotator.",
        )

    if record.status not in (AnnotationSetStatus.SUBMITTED, AnnotationSetStatus.UNDER_REVIEW):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot review annotation set in '{record.status}' status. Must be 'submitted' or 'under_review'.",
        )

    record.status = action.action
    record.reviewer_id = reviewer.username
    record.reviewer_notes = action.reviewer_notes

    await db.commit()
    await db.refresh(record)
    return AnnotationSetRead.model_validate(record)

