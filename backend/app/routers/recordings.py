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

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status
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
from app.schemas.recording import AnalysisRead, RecordingRead, RecordingUploadResponse
from app.services.analysis.orchestrator import AnalysisOrchestrator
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
    summary="Evaluate contextual safety intelligence for a recording",
)
async def analyze_recording_endpoint(
    recording_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> AnalysisResult:
    """
    Evaluates contextual intelligence, policy constraints, and evidence for a recording.
    Guarantees:
    - Never uses keyword matching.
    - Evaluates explicit safety policies.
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
