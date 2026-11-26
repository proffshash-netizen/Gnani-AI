"""
Central Recording Analysis Workflow Service (Phase 4.9.4).

Coordinates the complete contextual safety analysis workflow with staged database persistence:
1. Recording & consent retrieval from database.
2. Consent verification check before audio leaves backend.
3. Audio path validation and existence check.
4. Existing transcription retrieval.
5. Client-supplied idempotency key handling:
   - Returns existing completed analysis run if duplicate key supplied.
6. Staged Persistence:
   - AnalysisRun created with status RUNNING before model execution.
   - Diarization and Alignment invoked outside of active database transactions.
   - Durable transaction commits AnalysisRun (COMPLETED/FAILED), DiarizationRun, DiarizationSegmentRecords,
     AlignmentRun, EvidenceNodeRecords, and EvidenceEdgeRecords.
7. Assembling integrated response (Transcription + Diarization + Alignment + Analysis) with analysis_run_id.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any, Optional
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models.alignment_run import AlignmentRun
from app.models.analysis_run import AnalysisRun, AnalysisRunStatus
from app.models.consent import (
    PROCESSING_ELIGIBLE_CONSENT_STATUSES,
    ParticipantConsentStatus,
)
from app.models.diarization_run import DiarizationRun, DiarizationSegmentRecord
from app.models.evidence import EvidenceEdgeRecord, EvidenceNodeRecord
from app.models.recording import Recording
from app.schemas.recording import IntegratedAnalysisResponse
from app.services.alignment.ctc_provider import Wav2Vec2CtcAlignmentProvider
from app.services.alignment.provider import (
    SegmentIntersectionAlignmentProvider,
    TranscriptAlignmentProvider,
    UnavailableAlignmentProvider,
)
from app.services.alignment.schemas import AlignmentResult, AlignmentStatus
from app.services.analysis.orchestrator import AnalysisOrchestrator
from app.services.analysis.schemas import (
    AnalysisResult,
    DecisionCategory,
    EvidenceAttribution,
)
from app.services.diarization.provider import (
    DiarizationProvider,
    UnavailableDiarizationProvider,
)
from app.services.diarization.remote_provider import RemotePyannoteDiarizationProvider
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationStatus,
    SpeakerAttributionStatus,
)

logger = logging.getLogger(__name__)


class RecordingAnalysisService:
    """
    Central coordinator for recording analysis, diarization, alignment, policy evaluation,
    and durable database persistence.
    """

    def __init__(
        self,
        diarization_provider: Optional[DiarizationProvider] = None,
        alignment_provider: Optional[TranscriptAlignmentProvider] = None,
        orchestrator: Optional[AnalysisOrchestrator] = None,
    ) -> None:
        # 1. Resolve Diarization Provider
        if diarization_provider is not None:
            self._diarization_provider = diarization_provider
        elif settings.diarization_sidecar_enabled and settings.diarization_sidecar_token:
            self._diarization_provider = RemotePyannoteDiarizationProvider(
                base_url=settings.diarization_sidecar_url,
                token=settings.diarization_sidecar_token,
                timeout_seconds=settings.diarization_sidecar_timeout_seconds,
            )
        else:
            self._diarization_provider = UnavailableDiarizationProvider(
                reason="Diarization sidecar is disabled or authentication token is unconfigured."
            )

        # 2. Resolve Alignment Provider
        if alignment_provider is not None:
            self._alignment_provider = alignment_provider
        else:
            try:
                self._alignment_provider = Wav2Vec2CtcAlignmentProvider()
            except Exception as exc:
                logger.warning("Falling back to SegmentIntersectionAlignmentProvider: %s", exc)
                self._alignment_provider = SegmentIntersectionAlignmentProvider()

        # 3. Resolve Orchestrator
        self._orchestrator = orchestrator if orchestrator is not None else AnalysisOrchestrator()

    async def execute_analysis_workflow(
        self,
        recording_id: uuid.UUID,
        db: AsyncSession,
        idempotency_key: Optional[str] = None,
    ) -> IntegratedAnalysisResponse:
        """
        Executes the full automated analysis workflow for a given recording with staged persistence:
        - Checks idempotency_key for deduplication.
        - Creates initial AnalysisRun in RUNNING state.
        - Retrieves recording, consent, and transcription from DB.
        - Enforces consent gates before any audio processing.
        - Invokes diarization and alignment outside open database transaction.
        - Persists runs, segments, and evidence graph nodes/edges atomically.
        """
        start_time = time.perf_counter()

        # ── Step 0: Check Idempotency ─────────────────────────────────────────
        if idempotency_key:
            stmt = select(AnalysisRun).where(AnalysisRun.idempotency_key == idempotency_key)
            existing_run_res = await db.execute(stmt)
            existing_run = existing_run_res.scalar_one_or_none()
            if existing_run:
                logger.info("Found existing AnalysisRun %s matching idempotency_key %s", existing_run.id, idempotency_key)
                if existing_run.result_snapshot:
                    snapshot_dict = dict(existing_run.result_snapshot)
                    snapshot_dict["analysis_run_id"] = existing_run.id
                    return IntegratedAnalysisResponse(**snapshot_dict)

        # ── Step 1: Check Recording Existence First ──────────────────────────
        stmt = (
            select(Recording)
            .where(Recording.id == recording_id)
            .options(
                selectinload(Recording.consent),
                selectinload(Recording.transcription),
            )
        )
        result = await db.execute(stmt)
        recording = result.scalar_one_or_none()

        if not recording:
            logger.error("Recording %s not found for analysis workflow", recording_id)
            raise ValueError(f"Recording {recording_id} not found")

        # ── Step 2: Create Initial RUNNING AnalysisRun record ─────────────────
        analysis_run = AnalysisRun(
            recording_id=recording_id,
            status=AnalysisRunStatus.RUNNING,
            idempotency_key=idempotency_key,
        )
        db.add(analysis_run)
        try:
            await db.commit()
            await db.refresh(analysis_run)
        except IntegrityError:
            await db.rollback()
            if idempotency_key:
                stmt = select(AnalysisRun).where(AnalysisRun.idempotency_key == idempotency_key)
                existing_run_res = await db.execute(stmt)
                existing_run = existing_run_res.scalar_one_or_none()
                if existing_run and existing_run.result_snapshot:
                    snapshot_dict = dict(existing_run.result_snapshot)
                    snapshot_dict["analysis_run_id"] = existing_run.id
                    return IntegratedAnalysisResponse(**snapshot_dict)
            raise

        analysis_run_id = analysis_run.id

        # ── Step 3: Consent Gate Check ────────────────────────────────────────
        uploader_confirmed = False
        participant_status = ParticipantConsentStatus.PENDING_CONSENT

        if recording.consent:
            uploader_confirmed = recording.consent.uploader_confirmed
            participant_status = recording.consent.participant_consent_status

        consent_eligible = (
            uploader_confirmed
            and (participant_status in PROCESSING_ELIGIBLE_CONSENT_STATUSES)
        )

        # Extract transcription if available
        raw_transcript: Optional[str] = None
        transcription_data = None
        if recording.transcription:
            raw_transcript = recording.transcription.raw_text
            transcription_data = {
                "id": str(recording.transcription.id),
                "recording_id": str(recording.transcription.recording_id),
                "raw_text": recording.transcription.raw_text,
                "created_at": recording.transcription.created_at.isoformat() if recording.transcription.created_at else None,
            }

        # Resolve Audio Path
        audio_path = Path(recording.stored_path)
        if not audio_path.is_absolute():
            audio_path = Path(settings.upload_dir) / audio_path

        # ── Step 4: Diarization Invocation (Without active DB transaction) ────
        diarization_result: Optional[DiarizationResult] = None
        if not consent_eligible:
            logger.info("Recording %s ineligible for diarization (consent gated)", recording_id)
            diarization_result = None
        elif not audio_path.is_file():
            logger.warning("Audio path for recording %s does not exist on disk: %s", recording_id, audio_path)
            diarization_result = DiarizationResult(
                recording_id=recording.id,
                provider=self._diarization_provider.provider_name,
                model=self._diarization_provider.model_name,
                status=DiarizationStatus.FAILED,
                error_detail=f"Source audio file not present on disk: {audio_path}",
            )
        else:
            try:
                logger.info("Executing diarization for recording %s via %s", recording.id, self._diarization_provider.provider_name)
                diarization_result = await self._diarization_provider.diarize(
                    recording_id=recording.id,
                    audio_path=audio_path,
                    mime_type=recording.mime_type,
                )
            except Exception as exc:
                logger.error("Diarization provider invocation failed for %s: %s", recording_id, exc)
                diarization_result = DiarizationResult(
                    recording_id=recording.id,
                    provider=self._diarization_provider.provider_name,
                    model=self._diarization_provider.model_name,
                    status=DiarizationStatus.FAILED,
                    error_detail=f"Diarization provider error: {type(exc).__name__}: {exc}",
                )

        # ── Step 5: Alignment Execution & Trust Gate (Phase 4.9.7) ───────────
        alignment_result: Optional[AlignmentResult] = None
        from app.services.alignment.schemas import (
            AlignmentClassification,
            TranscriptAudioCorrespondence,
            TranscriptProvenance,
        )
        from app.services.alignment.trust_gate import AlignmentTrustGate

        # Establish transcript provenance
        transcript_provenance = TranscriptProvenance.UNKNOWN
        if recording.transcription:
            if recording.transcription.gnani_response and recording.transcription.gnani_response.get("success"):
                transcript_provenance = TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING
            elif recording.transcription.gnani_response:
                transcript_provenance = TranscriptProvenance.GNANI_PRISMA_SAME_RECORDING
            else:
                transcript_provenance = TranscriptProvenance.IMPORTED_TRANSCRIPT

        # Evaluate correspondence using trust gate
        correspondence, corr_reason = AlignmentTrustGate.evaluate_correspondence(
            recording_id=recording.id,
            raw_transcript=raw_transcript or "",
            provenance=transcript_provenance,
            db_recording_id=recording.id,
            db_transcription_id=recording.transcription.id if recording.transcription else None,
            db_raw_transcript=recording.transcription.raw_text if recording.transcription else None,
            transcription_id=recording.transcription.id if recording.transcription else None,
        )

        lang_supported = True
        align_config = {}
        if recording.transcription and recording.transcription.gnani_response:
            detected_lang = recording.transcription.gnani_response.get("detected_language_code")
            if detected_lang:
                align_config["language"] = detected_lang
                is_sup, _ = self._alignment_provider.validate_language_support(detected_lang)
                if not is_sup:
                    lang_supported = False

        if raw_transcript and diarization_result and diarization_result.status == DiarizationStatus.COMPLETED:
            try:
                alignment_result = await self._alignment_provider.align_transcript_with_diarization(
                    recording_id=recording.id,
                    raw_transcript=raw_transcript,
                    diarization=diarization_result,
                    audio_path=audio_path,
                    config=align_config,
                )
            except Exception as exc:
                logger.warning("Transcript alignment failed for recording %s: %s", recording_id, exc)
                alignment_result = AlignmentResult(
                    recording_id=recording.id,
                    diarization_id=diarization_result.id,
                    provider=self._alignment_provider.provider_name,
                    model=self._alignment_provider.model_name,
                    status=AlignmentStatus.FAILED,
                    error_detail=f"Alignment error: {exc}",
                )
        elif raw_transcript and diarization_result:
            alignment_result = AlignmentResult(
                recording_id=recording.id,
                diarization_id=diarization_result.id if diarization_result else None,
                provider="alignment_engine",
                model="none",
                status=AlignmentStatus.UNAVAILABLE,
                error_detail="Alignment requires completed speaker diarization.",
            )

        if alignment_result:
            alignment_result.transcription_id = recording.transcription.id if recording.transcription else None
            # Apply trust gate to classify alignment
            alignment_result = AlignmentTrustGate.apply_trust_gate(
                alignment_result=alignment_result,
                provenance=transcript_provenance,
                correspondence=correspondence,
                diarization=diarization_result,
                language_supported=lang_supported,
                rejection_reason=corr_reason if correspondence == TranscriptAudioCorrespondence.CONTRADICTORY_PROVENANCE else None,
            )

        # ── Step 6: Orchestration & Policy Evaluation ─────────────────────────
        analysis_result = await self._orchestrator.analyze_recording(
            recording_id=recording.id,
            uploader_confirmed=uploader_confirmed,
            participant_consent_status=participant_status,
            transcript_text=raw_transcript,
            diarization_result=diarization_result,
            alignment_result=alignment_result,
        )

        duration_ms = int((time.perf_counter() - start_time) * 1000)

        # ── Step 7: Staged Persistence Transaction ────────────────────────────
        import json

        def _json_serialize_fallback(obj: Any) -> Any:
            if isinstance(obj, (datetime, uuid.UUID)):
                return str(obj)
            if hasattr(obj, "value"):
                return obj.value
            if hasattr(obj, "model_dump"):
                return obj.model_dump()
            return str(obj)

        diarization_data = json.loads(json.dumps(diarization_result.model_dump(), default=_json_serialize_fallback)) if diarization_result else None
        alignment_data = json.loads(json.dumps(alignment_result.model_dump(), default=_json_serialize_fallback)) if alignment_result else None

        raw_snapshot = {
            "recording_id": str(analysis_result.recording_id),
            "analysis_run_id": str(analysis_run_id),
            "decision": analysis_result.decision.value if hasattr(analysis_result.decision, "value") else analysis_result.decision,
            "primary_reason": analysis_result.primary_reason,
            "detailed_justifications": analysis_result.detailed_justifications,
            "policy_violations": [v.model_dump() if hasattr(v, "model_dump") else v for v in analysis_result.policy_violations],
            "missing_evidence_items": [m.model_dump() if hasattr(m, "model_dump") else m for m in analysis_result.missing_evidence_items],
            "contradictions": [c.model_dump() if hasattr(c, "model_dump") else c for c in analysis_result.contradictions],
            "action_summaries": [a.model_dump() if hasattr(a, "model_dump") else a for a in analysis_result.action_summaries],
            "evidence_nodes": [n.model_dump() if hasattr(n, "model_dump") else n for n in analysis_result.evidence_nodes],
            "evidence_edges": [e.model_dump() if hasattr(e, "model_dump") else e for e in analysis_result.evidence_edges],
            "evaluated_at": analysis_result.evaluated_at.isoformat() if hasattr(analysis_result.evaluated_at, "isoformat") else str(analysis_result.evaluated_at),
            "model_provider_used": analysis_result.model_provider_used,
            "transcription": transcription_data,
            "diarization": diarization_data,
            "alignment": alignment_data,
        }
        # Serialize to JSON-safe dictionary
        response_dict = json.loads(json.dumps(raw_snapshot, default=_json_serialize_fallback))

        try:
            # Re-fetch analysis run or update
            stmt = select(AnalysisRun).where(AnalysisRun.id == analysis_run_id)
            run_query = await db.execute(stmt)
            run_obj = run_query.scalar_one()

            run_obj.status = AnalysisRunStatus.COMPLETED
            run_obj.decision = analysis_result.decision
            run_obj.explanation = analysis_result.primary_reason
            run_obj.summary = "\n".join(analysis_result.detailed_justifications) if analysis_result.detailed_justifications else analysis_result.primary_reason
            run_obj.duration_ms = duration_ms
            run_obj.completed_at = datetime.now(timezone.utc)
            run_obj.result_snapshot = response_dict

            # Persist Diarization Run & Segments
            if diarization_result:
                speaker_cnt = diarization_result.speaker_count if diarization_result.speaker_count is not None else 0
                exec_ms = diarization_result.execution_time_ms if hasattr(diarization_result, "execution_time_ms") else None
                if exec_ms is None and getattr(diarization_result, "processing_time_seconds", None) is not None:
                    exec_ms = int(diarization_result.processing_time_seconds * 1000)

                has_overlap_val = getattr(diarization_result, "has_overlapping_speech", False)
                if not has_overlap_val and hasattr(diarization_result, "has_overlap"):
                    has_overlap_val = getattr(diarization_result, "has_overlap")

                d_run = DiarizationRun(
                    analysis_run_id=analysis_run_id,
                    provider=diarization_result.provider,
                    status=diarization_result.status,
                    speaker_count=speaker_cnt,
                    has_overlap=bool(has_overlap_val),
                    execution_time_ms=exec_ms,
                    model_version=diarization_result.model,
                    error_detail=diarization_result.error_detail,
                )
                db.add(d_run)
                await db.flush()

                # Add segments
                for idx, seg in enumerate(diarization_result.segments):
                    safe_end = seg.end_time_seconds
                    if safe_end <= seg.start_time_seconds:
                        safe_end = seg.start_time_seconds + 0.001

                    attr_status = SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER
                    if seg.attribution_status:
                        try:
                            attr_status = SpeakerAttributionStatus(seg.attribution_status)
                        except (ValueError, TypeError):
                            attr_status = SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER

                    is_ov = getattr(seg, "is_overlapping", None)
                    if is_ov is None:
                        is_ov = getattr(seg, "is_overlap", False)

                    seg_rec = DiarizationSegmentRecord(
                        diarization_run_id=d_run.id,
                        segment_index=idx,
                        speaker_id=seg.speaker_id,
                        start_time=seg.start_time_seconds,
                        end_time=safe_end,
                        confidence=seg.confidence,
                        is_overlapping=bool(is_ov),
                        attribution_status=attr_status,
                    )
                    db.add(seg_rec)

            # Persist Alignment Run (Upgraded with Phase 4.9.7 Provenance & Trust Gate)
            if alignment_result:
                aligned_cnt = len(alignment_result.aligned_tokens) if alignment_result.aligned_tokens else 0
                unaligned_cnt = getattr(alignment_result, "unaligned_token_count", 0)
                ambig_cnt = getattr(alignment_result, "ambiguous_token_count", 0)

                a_run = AlignmentRun(
                    analysis_run_id=analysis_run_id,
                    status=alignment_result.status,
                    transcript_provenance=alignment_result.transcript_provenance,
                    correspondence=alignment_result.correspondence,
                    classification=alignment_result.classification,
                    word_boundary_accuracy_assessed=alignment_result.word_boundary_accuracy_assessed,
                    aligned_token_count=aligned_cnt,
                    unaligned_token_count=unaligned_cnt,
                    overlap_token_count=ambig_cnt,
                    alignment_method=alignment_result.model or "word_timestamp_overlap",
                    error_detail=alignment_result.error_detail,
                )
                db.add(a_run)

            # Persist Evidence Nodes & Edges
            for node in analysis_result.evidence_nodes:
                attr_val = EvidenceAttribution.DIRECT_NARRATOR_STATEMENT
                if hasattr(node, "attribution") and node.attribution:
                    try:
                        attr_val = EvidenceAttribution(node.attribution)
                    except (ValueError, TypeError):
                        attr_val = EvidenceAttribution.DIRECT_NARRATOR_STATEMENT

                e_node = EvidenceNodeRecord(
                    analysis_run_id=analysis_run_id,
                    node_key=node.node_id if hasattr(node, "node_id") else str(getattr(node, "id", "node")),
                    node_type=node.node_type if hasattr(node, "node_type") else "claim",
                    label=node.content if hasattr(node, "content") else (node.label if hasattr(node, "label") else "evidence"),
                    description=getattr(node, "description", None),
                    attribution=attr_val,
                    confidence=float(getattr(node, "confidence", 1.0)),
                    extra_properties=getattr(node, "metadata", None) or {},
                )
                db.add(e_node)

            for edge in analysis_result.evidence_edges:
                e_edge = EvidenceEdgeRecord(
                    analysis_run_id=analysis_run_id,
                    source_key=edge.source_id if hasattr(edge, "source_id") else edge.source_node_id,
                    target_key=edge.target_id if hasattr(edge, "target_id") else edge.target_node_id,
                    relation_type=edge.relation_type if hasattr(edge, "relation_type") else "relates_to",
                    weight=float(getattr(edge, "weight", 1.0)),
                    rationale=getattr(edge, "rationale", None),
                )
                db.add(e_edge)

            await db.commit()
            logger.info("Successfully persisted AnalysisRun %s and sub-records", analysis_run_id)

        except Exception as exc:
            logger.error("Failed to commit persistence records for AnalysisRun %s: %s", analysis_run_id, exc)
            await db.rollback()
            try:
                stmt = select(AnalysisRun).where(AnalysisRun.id == analysis_run_id)
                res = await db.execute(stmt)
                failed_run = res.scalar_one_or_none()
                if failed_run:
                    failed_run.status = AnalysisRunStatus.FAILED
                    failed_run.error_detail = f"Persistence failure: {exc}"
                    failed_run.completed_at = datetime.now(timezone.utc)
                    await db.commit()
            except Exception as inner_exc:
                logger.error("Failed to mark run as failed: %s", inner_exc)

        # ── Step 8: Return Integrated Response ────────────────────────────────
        return IntegratedAnalysisResponse(
            recording_id=analysis_result.recording_id,
            analysis_run_id=analysis_run_id,
            decision=analysis_result.decision,
            primary_reason=analysis_result.primary_reason,
            detailed_justifications=analysis_result.detailed_justifications,
            policy_violations=analysis_result.policy_violations,
            missing_evidence_items=analysis_result.missing_evidence_items,
            contradictions=analysis_result.contradictions,
            action_summaries=analysis_result.action_summaries,
            evidence_nodes=analysis_result.evidence_nodes,
            evidence_edges=analysis_result.evidence_edges,
            evaluated_at=analysis_result.evaluated_at,
            model_provider_used=analysis_result.model_provider_used,
            transcription=transcription_data,
            diarization=diarization_data,
            alignment=alignment_data,
        )
