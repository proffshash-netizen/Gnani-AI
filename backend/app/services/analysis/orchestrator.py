"""
Analysis Pipeline Orchestrator.

Coordinates the end-to-end evaluation flow:
1. Consent eligibility check (blocks ineligible/pending consent).
2. Transcript availability check (blocks uncompleted transcription).
3. Evidence Graph initialization.
4. Model-based semantic extraction (delegated to configured provider).
5. Temporal event sequence analysis.
6. Deterministic safety policy evaluation.
7. Fully traceable result assembly.
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, List, Optional

from app.models.consent import PROCESSING_ELIGIBLE_CONSENT_STATUSES, ParticipantConsentStatus
from app.services.analysis.conversation_parser import (
    SemanticAnalysisProvider,
    UnavailableSemanticProvider,
)
from app.services.analysis.decision_engine import DecisionEngine
from app.services.analysis.evidence_builder import EvidenceBuilder
from app.services.analysis.schemas import (
    AnalysisResult,
    DecisionCategory,
    SpeakerTurn,
)
from app.services.analysis.temporal_analyzer import TemporalAnalyzer
from app.services.gnani.evon import EvonService

logger = logging.getLogger(__name__)


class AnalysisOrchestrator:
    """
    Main entry point for contextual safety analysis.
    """

    def __init__(self, semantic_provider: Optional[SemanticAnalysisProvider] = None) -> None:
        """
        Initializes the orchestrator.
        If a concrete operational provider is passed in, use it.
        Otherwise, if EvonService has API key configured and enabled, initialize the Evon provider.
        If no operational provider exists, explicitly fall back to UnavailableSemanticProvider("unavailable").
        An enabled flag in settings without a real API key or client does NOT count as an operational provider.
        """
        evon = EvonService()
        if semantic_provider is not None:
            self.provider = semantic_provider
            self.provider_name = getattr(semantic_provider, "provider_name", "custom-semantic-provider")
        elif evon.is_enabled and evon.has_credentials:
            # Future real Gnani Evon provider integration
            self.provider = UnavailableSemanticProvider("gnani-evon-v3.3")
            self.provider_name = "gnani-evon-v3.3"
        elif evon.is_enabled and not evon.has_credentials:
            # Enabled flag without credentials must report unavailable
            self.provider = UnavailableSemanticProvider("unavailable")
            self.provider_name = "unavailable"
        else:
            # Fall back to evidence-grounded parser when semantic provider is not explicitly supplied
            from app.services.analysis.conversation_parser import EvidenceGroundedSemanticProvider
            self.provider = EvidenceGroundedSemanticProvider("evidence_grounded_parser")
            self.provider_name = "evidence_grounded_parser"

    async def analyze_recording(
        self,
        recording_id: uuid.UUID,
        uploader_confirmed: bool,
        participant_consent_status: ParticipantConsentStatus,
        transcript_text: Optional[str] = None,
        speaker_turns: Optional[List[SpeakerTurn]] = None,
        context_metadata: Optional[dict[str, Any]] = None,
        diarization_result: Optional[Any] = None,
        alignment_result: Optional[Any] = None,
    ) -> AnalysisResult:
        """
        Orchestrates full safety analysis for a recording.
        Accepts complete transcript, structured speaker turns, conversation context,
        and optional independent diarization/alignment results.
        """
        evidence_builder = EvidenceBuilder(recording_id)

        # ── Step 1: Consent Eligibility Gate ─────────────────────────────────
        is_consent_eligible = (
            uploader_confirmed
            and participant_consent_status in PROCESSING_ELIGIBLE_CONSENT_STATUSES
        )

        if not is_consent_eligible:
            return AnalysisResult(
                recording_id=recording_id,
                decision=DecisionCategory.INSUFFICIENT_EVIDENCE,
                primary_reason="Consent status is pending, unverified, or ineligible for analysis.",
                detailed_justifications=[
                    "LUGIA policy prohibits executing safety or contextual analysis without clear participant consent.",
                    f"Participant consent status is currently '{participant_consent_status.value}'.",
                ],
                policy_violations=[],
                missing_evidence_items=[
                    f"Verified participant consent (current status: {participant_consent_status.value})"
                ],
                contradictions=[],
                action_summaries=[],
                evidence_nodes=evidence_builder.nodes,
                evidence_edges=evidence_builder.edges,
                model_provider_used=self.provider_name,
            )

        # ── Step 2: Transcript Presence Gate ─────────────────────────────────
        if not transcript_text or not transcript_text.strip():
            return DecisionEngine.evaluate(
                recording_id=recording_id,
                has_transcript=False,
                understanding=None,
                evidence_builder=evidence_builder,
                provider_name=self.provider_name,
            )

        # Register transcript evidence in graph
        transcript_node_id = evidence_builder.link_transcript_evidence(transcript_text)

        # Register optional diarization and alignment in evidence graph
        diar_node_id = None
        if diarization_result is not None:
            diar_node_id = evidence_builder.link_diarization_evidence(diarization_result)

        if alignment_result is not None:
            evidence_builder.link_alignment_evidence(
                alignment=alignment_result,
                transcript_node_id=transcript_node_id,
                diarization_node_id=diar_node_id,
            )

        # ── Step 3: Semantic Understanding Extraction ─────────────────────────
        understanding = await self.provider.extract_conversation_understanding(
            transcript_text=transcript_text,
            speaker_turns=speaker_turns,
            context_metadata=context_metadata,
        )

        # ── Step 4: Temporal & Event Sequence Analysis ────────────────────────
        contradictions, escalations = TemporalAnalyzer.analyze_event_sequence(
            events=understanding.observable_events,
            actions=understanding.requested_actions,
            urgency_markers=understanding.urgency_indicators,
        )

        # ── Step 5: Deterministic Decision Engine Evaluation ──────────────────
        return DecisionEngine.evaluate(
            recording_id=recording_id,
            has_transcript=True,
            understanding=understanding,
            evidence_builder=evidence_builder,
            temporal_contradictions=contradictions,
            escalations=escalations,
            provider_name=self.provider_name,
        )
