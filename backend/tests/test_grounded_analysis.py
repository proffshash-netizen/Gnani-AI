"""
Tests for LUGIA Phase 4.5 Evidence-Grounded Conversation Analysis.

Covers Task 8 requirements:
- Explicit versus inferred claims.
- Missing financial amounts.
- Missing payment destination.
- Unverified claimed identity.
- Explicit urgency versus inferred pressure.
- Unsupported speaker attribution.
- Missing timestamps representation.
- Evidence provenance and grounding.
- Insufficient evidence decisions.
- Preservation of original transcript text.
- Repeated analysis requests (idempotency and consistency).
"""
from __future__ import annotations

import uuid
from decimal import Decimal
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.models.consent import Consent, ParticipantConsentStatus
from app.models.recording import Recording, RecordingStatus
from app.models.transcription import Transcription
from app.routers.recordings import analyze_recording_endpoint
from app.services.analysis.conversation_parser import (
    EvidenceGroundedConversationParser,
    EvidenceGroundedSemanticProvider,
)
from app.services.analysis.orchestrator import AnalysisOrchestrator
from app.services.analysis.schemas import (
    ActionType,
    DecisionCategory,
    EvidenceAttribution,
    EvidenceType,
    UrgencyIndicator,
    VerificationStatus,
)


SAMPLE_NARRATIVE = (
    "Hello, this is my voice recording for testing the Logia speech analysis system. "
    "I received a phone call today regarding a payment verification. "
    "The caller asked me to verify some details and said that the payment needed to be completed today. "
    "I want to understand exactly what was said and whether the requested action needs independent verification."
)


def test_evidence_grounded_parser_explicit_vs_inferred_claims():
    """Verify that every claim extracted contains exact quotes and flags explicit vs inferred."""
    understanding = EvidenceGroundedConversationParser.parse_transcript_evidence(SAMPLE_NARRATIVE)

    assert len(understanding.grounded_claims) > 0
    for claim in understanding.grounded_claims:
        assert claim.category in (
            "requested_action",
            "financial_context",
            "claimed_identity",
            "urgency_and_pressure",
            "verification_instructions",
            "missing_context",
            "context_framing",
        )
        assert claim.extracted_value is not None
        assert claim.supporting_transcript_excerpt in SAMPLE_NARRATIVE or claim.supporting_transcript_excerpt == ""
        assert isinstance(claim.is_explicit, bool)
        assert claim.evidence_source in ("prisma_v3_stt", "recording_metadata")


def test_missing_financial_context_detected_without_hallucinating():
    """Verify that missing amount, currency, recipient, and rail are explicitly recorded as missing."""
    understanding = EvidenceGroundedConversationParser.parse_transcript_evidence(SAMPLE_NARRATIVE)

    # Actions must record None for missing financial values and use PAYMENT_DISCUSSION
    assert len(understanding.requested_actions) == 1
    action = understanding.requested_actions[0]
    assert action.action_type == ActionType.PAYMENT_DISCUSSION
    assert action.attribution == EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT
    assert action.financial_amount is None
    assert action.financial_currency is None
    assert action.target_beneficiary_or_account is None

    # Missing context must highlight these gaps
    missing_str = " ".join(understanding.missing_critical_context)
    assert "amount is not specified" in missing_str
    assert "destination" in missing_str
    assert "method" in missing_str


def test_unverified_claimed_identity_is_not_treated_as_fact():
    """Verify that unstated/unverified caller identity is marked as NOT_PROVIDED, never certified."""
    understanding = EvidenceGroundedConversationParser.parse_transcript_evidence(SAMPLE_NARRATIVE)

    assert len(understanding.speaker_identities_claimed) == 1
    identity = understanding.speaker_identities_claimed[0]
    assert identity.verification_status == VerificationStatus.NOT_PROVIDED
    assert len(understanding.verified_identities) == 0


def test_explicit_urgency_vs_inferred_coercion():
    """Verify that 'today' deadline is recorded as time_sensitivity without labeling caller as malicious."""
    understanding = EvidenceGroundedConversationParser.parse_transcript_evidence(SAMPLE_NARRATIVE)

    assert UrgencyIndicator.TIME_SENSITIVITY in understanding.urgency_indicators
    # Isolation or legal threats must not be falsely inferred
    assert UrgencyIndicator.THREAT_OF_ARREST_OR_LEGAL not in understanding.urgency_indicators
    assert UrgencyIndicator.ISOLATION_REQUEST not in understanding.urgency_indicators


def test_unsupported_speaker_attribution_and_timestamps():
    """Verify that single-speaker narration notes absence of multi-speaker turns and word timestamps."""
    understanding = EvidenceGroundedConversationParser.parse_transcript_evidence(SAMPLE_NARRATIVE)

    missing_str = " ".join(understanding.missing_critical_context)
    assert "single-speaker retrospective narration" in missing_str
    assert "timestamps are unavailable" in missing_str


@pytest.mark.asyncio
async def test_orchestrator_decision_insufficient_evidence():
    """Verify that the incomplete context yields INSUFFICIENT_EVIDENCE rather than PROCEED_CAUTIOUSLY."""
    rec_id = uuid.uuid4()
    orchestrator = AnalysisOrchestrator(semantic_provider=EvidenceGroundedSemanticProvider())

    result = await orchestrator.analyze_recording(
        recording_id=rec_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text=SAMPLE_NARRATIVE,
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert "Critical conversational context is missing" in result.primary_reason
    assert len(result.action_summaries) == 1
    assert len(result.evidence_nodes) >= 10
    assert len(result.evidence_edges) >= 9


def test_evidence_attribution_distinctions():
    """Verify attribution distinguishes direct narrator statement from reported third-party and questions."""
    understanding = EvidenceGroundedConversationParser.parse_transcript_evidence(SAMPLE_NARRATIVE)

    attributions = {c.attribution for c in understanding.grounded_claims}
    assert EvidenceAttribution.DIRECT_NARRATOR_STATEMENT in attributions
    assert EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT in attributions
    assert EvidenceAttribution.NARRATOR_QUESTION_OR_INTENTION in attributions

    # Check that verification is attributed to narrator question/intention
    verify_claims = [c for c in understanding.grounded_claims if c.category == "verification_instructions"]
    assert len(verify_claims) == 1
    assert verify_claims[0].attribution == EvidenceAttribution.NARRATOR_QUESTION_OR_INTENTION
    assert "caller" not in verify_claims[0].extracted_value.lower() or "independent verification" in verify_claims[0].extracted_value.lower()


@pytest.mark.asyncio
async def test_live_recording_retrieval_and_repeated_analysis_consistency():
    """Verify live MySQL integration on recording 4853d6b2-1b9b-40fb-ab01-07e408e2400b and repeated consistency."""
    rec_id = uuid.UUID("4853d6b2-1b9b-40fb-ab01-07e408e2400b")
    engine = create_async_engine(settings.database_url, echo=False)
    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)

    async with session_factory() as session:
        # First call
        res1 = await analyze_recording_endpoint(recording_id=rec_id, db=session)
        # Second call
        res2 = await analyze_recording_endpoint(recording_id=rec_id, db=session)

        # Both calls must yield identical deterministic results
        assert res1.decision == res2.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
        assert res1.primary_reason == res2.primary_reason
        assert len(res1.action_summaries) == len(res2.action_summaries) == 1
        assert len(res1.evidence_nodes) == len(res2.evidence_nodes)
        assert res1.model_provider_used == res2.model_provider_used == "evidence_grounded_parser"

    await engine.dispose()
