"""
Human Ground-Truth Annotation Service (Phase 4.9.10).

Manages CRUD, lifecycle states, annotator isolation, and inter-annotator comparison.
"""
from __future__ import annotations

import hashlib
import os
from typing import List, Optional
import uuid

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.models.annotation import AnnotationSetRecord, AnnotationSetStatus, WordAnnotationRecord
from app.models.recording import Recording
from app.schemas.annotation import (
    AnnotationReviewAction,
    AnnotationSetCreate,
    AnnotationSetUpdate,
)
from app.services.alignment.agreement_engine import (
    InterAnnotatorAgreementEngine,
    InterAnnotatorAgreementStatus,
    InterAnnotatorComparisonReport,
)


def calculate_file_sha256(filepath: str) -> str:
    """Calculate SHA-256 hash of a file on disk."""
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


class AnnotationService:
    """
    Application service managing ground-truth annotation datasets and inter-annotator concordance.
    """

    @classmethod
    async def create_annotation_set(
        cls,
        db: AsyncSession,
        recording_id: uuid.UUID,
        payload: AnnotationSetCreate,
    ) -> AnnotationSetRecord:
        # Verify recording exists
        rec_result = await db.execute(
            select(Recording)
            .where(Recording.id == recording_id)
            .options(selectinload(Recording.transcription))
        )
        recording = rec_result.scalar_one_or_none()
        if not recording:
            raise ValueError(f"Recording {recording_id} not found.")

        if not os.path.isfile(recording.stored_path):
            raise FileNotFoundError(f"Audio file not found on disk for recording {recording_id}.")

        audio_sha256 = calculate_file_sha256(recording.stored_path)
        transcription_id = recording.transcription.id if recording.transcription else None

        # Validate timestamp bounds
        for wa in payload.word_annotations:
            if wa.start_time_seconds is not None and wa.end_time_seconds is not None:
                if wa.end_time_seconds <= wa.start_time_seconds:
                    raise ValueError(
                        f"Invalid timestamp bounds for token '{wa.word}' at index {wa.token_index}: "
                        f"start ({wa.start_time_seconds}) must be < end ({wa.end_time_seconds})"
                    )

        new_set = AnnotationSetRecord(
            recording_id=recording_id,
            transcription_id=transcription_id,
            annotator_id=payload.annotator_id,
            version=payload.version,
            status=AnnotationSetStatus.DRAFT,
            audio_sha256=audio_sha256,
            methodology_notes=payload.methodology_notes,
        )
        db.add(new_set)
        await db.flush()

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
        return new_set

    @classmethod
    async def list_annotation_sets(
        cls,
        db: AsyncSession,
        recording_id: uuid.UUID,
        annotator_id: Optional[str] = None,
        status: Optional[AnnotationSetStatus] = None,
    ) -> List[AnnotationSetRecord]:
        stmt = (
            select(AnnotationSetRecord)
            .where(
                AnnotationSetRecord.recording_id == recording_id,
                AnnotationSetRecord.status != AnnotationSetStatus.DRAFT,
            )
            .options(selectinload(AnnotationSetRecord.word_annotations))
            .order_by(AnnotationSetRecord.created_at.desc())
        )
        if annotator_id:
            stmt = stmt.where(AnnotationSetRecord.annotator_id == annotator_id)
        if status:
            stmt = stmt.where(AnnotationSetRecord.status == status)

        result = await db.execute(stmt)
        return list(result.scalars().all())

    @classmethod
    async def get_annotation_set(
        cls,
        db: AsyncSession,
        recording_id: uuid.UUID,
        annotation_id: uuid.UUID,
        current_annotator_id: Optional[str] = None,
    ) -> AnnotationSetRecord:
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
            raise LookupError(f"Annotation set {annotation_id} not found.")

        # Annotator isolation check:
        if record.status == AnnotationSetStatus.DRAFT:
            if current_annotator_id is None or record.annotator_id != current_annotator_id:
                raise PermissionError("Draft annotation sets are strictly isolated and cannot be viewed by other annotators.")

        return record

    @classmethod
    async def update_annotation_set(
        cls,
        db: AsyncSession,
        recording_id: uuid.UUID,
        annotation_id: uuid.UUID,
        payload: AnnotationSetUpdate,
        annotator_id: Optional[str] = None,
    ) -> AnnotationSetRecord:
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
            raise LookupError(f"Annotation set {annotation_id} not found.")

        if record.status not in (AnnotationSetStatus.DRAFT, AnnotationSetStatus.REVISION_REQUIRED):
            raise ValueError(f"Cannot edit annotation set with status '{record.status}'. Only 'draft' and 'revision_required' can be edited.")

        if not annotator_id or record.annotator_id != annotator_id:
            raise PermissionError(f"Annotator '{annotator_id}' is not authorized to edit set owned by '{record.annotator_id}'.")

        if payload.version:
            record.version = payload.version
        if payload.methodology_notes is not None:
            record.methodology_notes = payload.methodology_notes

        if payload.word_annotations is not None:
            for wa in payload.word_annotations:
                if wa.start_time_seconds is not None and wa.end_time_seconds is not None:
                    if wa.end_time_seconds <= wa.start_time_seconds:
                        raise ValueError(
                            f"Invalid timestamp bounds for token '{wa.word}' at index {wa.token_index}: "
                            f"start ({wa.start_time_seconds}) must be < end ({wa.end_time_seconds})"
                        )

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
        return record

    @classmethod
    async def submit_annotation_set(
        cls,
        db: AsyncSession,
        recording_id: uuid.UUID,
        annotation_id: uuid.UUID,
        annotator_id: Optional[str] = None,
    ) -> AnnotationSetRecord:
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
            raise LookupError(f"Annotation set {annotation_id} not found.")

        if record.status not in (AnnotationSetStatus.DRAFT, AnnotationSetStatus.REVISION_REQUIRED):
            raise ValueError(f"Annotation set is already in '{record.status}' status and cannot be submitted.")

        if not annotator_id or record.annotator_id != annotator_id:
            raise PermissionError(f"Annotator '{annotator_id}' is not authorized to submit set owned by '{record.annotator_id}'.")

        record.status = AnnotationSetStatus.SUBMITTED
        await db.commit()
        await db.refresh(record)
        return record

    @classmethod
    async def review_annotation_set(
        cls,
        db: AsyncSession,
        recording_id: uuid.UUID,
        annotation_id: uuid.UUID,
        action: AnnotationReviewAction,
    ) -> AnnotationSetRecord:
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
            raise LookupError(f"Annotation set {annotation_id} not found.")

        if action.action not in (
            AnnotationSetStatus.APPROVED,
            AnnotationSetStatus.REJECTED,
            AnnotationSetStatus.REVISION_REQUIRED,
        ):
            raise ValueError(f"Invalid review action '{action.action}'.")

        if action.reviewer_id == record.annotator_id:
            raise PermissionError("Self-approval or self-review is prohibited: reviewer_id cannot match annotator_id.")

        if record.status not in (AnnotationSetStatus.SUBMITTED, AnnotationSetStatus.UNDER_REVIEW):
            raise ValueError(f"Cannot review annotation set in '{record.status}' status. Must be 'submitted' or 'under_review'.")

        record.status = action.action
        record.reviewer_id = action.reviewer_id
        record.reviewer_notes = action.reviewer_notes

        await db.commit()
        await db.refresh(record)
        return record

    @classmethod
    async def compare_annotators(
        cls,
        db: AsyncSession,
        recording_id: uuid.UUID,
        annotator_a: Optional[str] = None,
        annotator_b: Optional[str] = None,
    ) -> InterAnnotatorComparisonReport:
        rec_result = await db.execute(select(Recording).where(Recording.id == recording_id))
        recording = rec_result.scalar_one_or_none()
        if not recording:
            raise LookupError(f"Recording {recording_id} not found.")

        if not os.path.isfile(recording.stored_path):
            raise FileNotFoundError("Audio file missing on disk.")

        audio_sha256 = calculate_file_sha256(recording.stored_path)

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
        all_sets = list(result.scalars().all())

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
            seen = {}
            for s in all_sets:
                if s.annotator_id not in seen:
                    seen[s.annotator_id] = s
                if len(seen) == 2:
                    break
            if len(seen) == 2:
                keys = list(seen.keys())
                set_a = seen[keys[0]]
                set_b = seen[keys[1]]

        if not set_a or not set_b:
            return InterAnnotatorComparisonReport(
                recording_id=recording_id,
                audio_sha256=audio_sha256,
                annotator_ids=[s.annotator_id for s in all_sets],
                status=InterAnnotatorAgreementStatus.NOT_ASSESSED,
                status_reason="Could not identify two distinct annotator sets matching criteria.",
            )

        return InterAnnotatorAgreementEngine.compare_sets(
            recording_id=recording_id,
            audio_sha256=audio_sha256,
            set_a=set_a,
            set_b=set_b,
        )
