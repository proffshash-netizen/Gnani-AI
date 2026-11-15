import uuid
from decimal import Decimal
from typing import Any, List, Optional
import pytest

from app.config import settings
from app.models.consent import ParticipantConsentStatus
from app.services.analysis.conversation_parser import (
    FailedSemanticProvider,
    SemanticAnalysisProvider,
    UnavailableSemanticProvider,
)
from app.services.analysis.decision_engine import DecisionEngine
from app.services.analysis.evidence_builder import EvidenceBuilder
from app.services.analysis.orchestrator import AnalysisOrchestrator
from app.services.analysis.schemas import (
    ActionType,
    AssessmentStatus,
    ClaimedIdentity,
    ConversationEvent,
    ConversationUnderstanding,
    DecisionCategory,
    EvidenceType,
    IndependentVerificationRecord,
    RequestedAction,
    SpeakerTurn,
    UrgencyIndicator,
    VerificationStatus,
    VerifiedIdentity,
)
from app.services.analysis.temporal_analyzer import TemporalAnalyzer


# ─────────────────────────────────────────────────────────────────────────────
# 1. Semantic provider availability and architecture tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_evon_enabled_flag_without_provider_reports_unavailable():
    """
    Test that an enabled configuration flag without an operational provider
    does NOT identify Gnani Evon as active and returns INSUFFICIENT_EVIDENCE.
    """
    original_flag = settings.gnani_evon_enabled
    try:
        settings.gnani_evon_enabled = True
        orchestrator = AnalysisOrchestrator(semantic_provider=None)

        # Provider must be unavailable, not falsely labeled active
        assert orchestrator.provider_name in ("unavailable", "none")

        rec_id = uuid.uuid4()
        result = await orchestrator.analyze_recording(
            recording_id=rec_id,
            uploader_confirmed=True,
            participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
            transcript_text="Hello, this is a normal test transcript with no actions.",
        )

        assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
        assert result.decision != DecisionCategory.PROCEED_CAUTIOUSLY
        assert "unavailable" in result.primary_reason or "disabled" in result.primary_reason or "not operational" in result.primary_reason
    finally:
        settings.gnani_evon_enabled = original_flag


@pytest.mark.asyncio
async def test_unavailable_provider_returning_empty_understanding_yields_insufficient_evidence():
    """
    Unavailable provider must result in INSUFFICIENT_EVIDENCE, never PROCEED_CAUTIOUSLY.
    """
    provider = UnavailableSemanticProvider("unavailable")
    orchestrator = AnalysisOrchestrator(semantic_provider=provider)

    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Test transcript",
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert result.decision != DecisionCategory.PROCEED_CAUTIOUSLY


@pytest.mark.asyncio
async def test_failed_provider_reports_failed_status_and_insufficient_evidence():
    """
    Verify that an operational provider that fails produces FAILED status
    and returns INSUFFICIENT_EVIDENCE with error details preserved.
    """
    provider = FailedSemanticProvider(error_detail="Model inference gateway timeout")
    orchestrator = AnalysisOrchestrator(semantic_provider=provider)

    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Test transcript",
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert "failed" in result.primary_reason.lower()
    assert any("Model inference gateway timeout" in m for m in result.missing_evidence_items)


# ─────────────────────────────────────────────────────────────────────────────
# 2. Decision engine, context & completeness tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_no_extracted_actions_with_missing_critical_context_yields_insufficient_evidence():
    """
    When no actions are extracted but critical context is missing,
    the decision MUST NOT default to PROCEED_CAUTIOUSLY.
    """
    class MissingContextSemanticProvider(SemanticAnalysisProvider):
        @property
        def provider_name(self) -> str:
            return "test-provider"

        async def extract_conversation_understanding(
            self,
            transcript_text: str,
            speaker_turns: Optional[List[SpeakerTurn]] = None,
            context_metadata: Optional[dict[str, Any]] = None,
        ) -> ConversationUnderstanding:
            return ConversationUnderstanding(
                speaker_identities_claimed=[],
                requested_actions=[],
                urgency_indicators=[],
                detected_contradictions=[],
                missing_critical_context=["Audio cuts off abruptly before caller explains reason for call."],
                observable_events=[],
                assessment_status=AssessmentStatus.COMPLETED,
                is_assessment_complete=True,
            )

    orchestrator = AnalysisOrchestrator(semantic_provider=MissingContextSemanticProvider())
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Truncated transcript...",
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert result.decision != DecisionCategory.PROCEED_CAUTIOUSLY
    assert "Critical conversational context is missing" in result.primary_reason


@pytest.mark.asyncio
async def test_genuinely_completed_safe_assessment_yields_proceed_cautiously():
    """
    PROCEED_CAUTIOUSLY is only valid when semantic assessment is complete,
    no sensitive actions are requested, no contradictions or escalations exist.
    """
    class CleanSemanticProvider(SemanticAnalysisProvider):
        @property
        def provider_name(self) -> str:
            return "test-provider"

        async def extract_conversation_understanding(
            self,
            transcript_text: str,
            speaker_turns: Optional[List[SpeakerTurn]] = None,
            context_metadata: Optional[dict[str, Any]] = None,
        ) -> ConversationUnderstanding:
            return ConversationUnderstanding(
                speaker_identities_claimed=[],
                requested_actions=[],
                urgency_indicators=[],
                detected_contradictions=[],
                missing_critical_context=[],
                observable_events=[],
                assessment_status=AssessmentStatus.COMPLETED,
                is_assessment_complete=True,
            )

    orchestrator = AnalysisOrchestrator(semantic_provider=CleanSemanticProvider())
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Thank you for calling customer service. Have a great day.",
    )

    assert result.decision == DecisionCategory.PROCEED_CAUTIOUSLY


@pytest.mark.asyncio
async def test_critical_policy_violation_otp_disclosure():
    """
    Verify that an OTP disclosure request produces DO_NOT_COMPLY
    regardless of any caller ID or confidence score.
    """
    class MockSemanticProvider(SemanticAnalysisProvider):
        @property
        def provider_name(self) -> str:
            return "test-provider"

        async def extract_conversation_understanding(
            self,
            transcript_text: str,
            speaker_turns: Optional[List[SpeakerTurn]] = None,
            context_metadata: Optional[dict[str, Any]] = None,
        ) -> ConversationUnderstanding:
            return ConversationUnderstanding(
                speaker_identities_claimed=[
                    ClaimedIdentity(claimed_organization="State Bank", claimed_role="Security Officer")
                ],
                requested_actions=[
                    RequestedAction(
                        action_type=ActionType.DISCLOSE_CREDENTIAL_OR_OTP,
                        description="Read out the 6-digit verification code received on SMS",
                        is_irreversible=True,
                    )
                ],
                urgency_indicators=[UrgencyIndicator.TIME_SENSITIVITY],
                detected_contradictions=[],
                missing_critical_context=[],
                observable_events=[],
                assessment_status=AssessmentStatus.COMPLETED,
                is_assessment_complete=True,
            )

    orchestrator = AnalysisOrchestrator(semantic_provider=MockSemanticProvider())
    rec_id = uuid.uuid4()

    result = await orchestrator.analyze_recording(
        recording_id=rec_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        transcript_text="Test transcript",
    )

    assert result.decision == DecisionCategory.DO_NOT_COMPLY
    assert any(p.policy_id == "POL_OTP_CREDENTIAL" for p in result.policy_violations)
    assert len(result.evidence_nodes) > 0


@pytest.mark.asyncio
async def test_critical_policy_violation_remote_access():
    """Verify that remote software installation produces DO_NOT_COMPLY."""
    class MockSemanticProvider(SemanticAnalysisProvider):
        @property
        def provider_name(self) -> str:
            return "test-provider"

        async def extract_conversation_understanding(
            self,
            transcript_text: str,
            speaker_turns: Optional[List[SpeakerTurn]] = None,
            context_metadata: Optional[dict[str, Any]] = None,
        ) -> ConversationUnderstanding:
            return ConversationUnderstanding(
                speaker_identities_claimed=[],
                requested_actions=[
                    RequestedAction(
                        action_type=ActionType.INSTALL_REMOTE_SOFTWARE,
                        description="Install AnyDesk to fix router settings",
                    )
                ],
                urgency_indicators=[],
                detected_contradictions=[],
                missing_critical_context=[],
                observable_events=[],
                assessment_status=AssessmentStatus.COMPLETED,
                is_assessment_complete=True,
            )

    orchestrator = AnalysisOrchestrator(semantic_provider=MockSemanticProvider())
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Test transcript",
    )

    assert result.decision == DecisionCategory.DO_NOT_COMPLY
    assert any(p.policy_id == "POL_REMOTE_ACCESS" for p in result.policy_violations)


@pytest.mark.asyncio
async def test_unverified_financial_transfer_requires_independent_verification():
    """
    Verify that financial transfer with NOT_ASSESSED verification status
    yields VERIFY_INDEPENDENTLY (precautionary, not malicious DO_NOT_COMPLY).
    """
    class MockSemanticProvider(SemanticAnalysisProvider):
        @property
        def provider_name(self) -> str:
            return "test-provider"

        async def extract_conversation_understanding(
            self,
            transcript_text: str,
            speaker_turns: Optional[List[SpeakerTurn]] = None,
            context_metadata: Optional[dict[str, Any]] = None,
        ) -> ConversationUnderstanding:
            return ConversationUnderstanding(
                speaker_identities_claimed=[
                    ClaimedIdentity(
                        claimed_organization="Electricity Department",
                        claimed_official_status=False,
                        verification_status=VerificationStatus.NOT_ASSESSED,
                    )
                ],
                requested_actions=[
                    RequestedAction(
                        action_type=ActionType.TRANSFER_FUNDS,
                        description="Transfer bill payment to alternate account",
                        financial_amount=Decimal("4500.00"),
                        verification_status=VerificationStatus.NOT_ASSESSED,
                    )
                ],
                urgency_indicators=[UrgencyIndicator.THREAT_OF_ACCOUNT_FREEZE],
                detected_contradictions=[],
                missing_critical_context=[],
                observable_events=[],
                assessment_status=AssessmentStatus.COMPLETED,
                is_assessment_complete=True,
            )

    orchestrator = AnalysisOrchestrator(semantic_provider=MockSemanticProvider())
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        transcript_text="Test transcript",
    )

    assert result.decision == DecisionCategory.VERIFY_INDEPENDENTLY
    assert any(p.policy_id == "POL_UNVERIFIED_TRANSFER" for p in result.policy_violations)


@pytest.mark.asyncio
async def test_verified_financial_transfer_can_proceed_cautiously():
    """
    Verify that financial transfer with INDEPENDENTLY_VERIFIED status
    and valid IndependentVerificationRecord can proceed cautiously when clean.
    """
    v_record = IndependentVerificationRecord(
        verification_source="Signed commercial lease agreement / verified bank mandate",
        verified_subject_or_claim="Monthly rent payment of 15000.00 to landlord bank account",
        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED,
        notes="Account verified against original signed paper lease",
    )

    class VerifiedSemanticProvider(SemanticAnalysisProvider):
        @property
        def provider_name(self) -> str:
            return "test-provider"

        async def extract_conversation_understanding(
            self,
            transcript_text: str,
            speaker_turns: Optional[List[SpeakerTurn]] = None,
            context_metadata: Optional[dict[str, Any]] = None,
        ) -> ConversationUnderstanding:
            return ConversationUnderstanding(
                speaker_identities_claimed=[
                    ClaimedIdentity(
                        claimed_organization="Landlord Office",
                        claimed_official_status=True,
                        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED,
                        verification_source="Saved verified contacts",
                    )
                ],
                requested_actions=[
                    RequestedAction(
                        action_type=ActionType.TRANSFER_FUNDS,
                        description="Monthly rent transfer to verified landlord account",
                        financial_amount=Decimal("15000.00"),
                        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED,
                        verification_record=v_record,
                    )
                ],
                urgency_indicators=[],
                detected_contradictions=[],
                missing_critical_context=[],
                observable_events=[],
                assessment_status=AssessmentStatus.COMPLETED,
                is_assessment_complete=True,
            )

    orchestrator = AnalysisOrchestrator(semantic_provider=VerifiedSemanticProvider())
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        transcript_text="Paying the regular monthly rent.",
    )

    assert result.decision == DecisionCategory.PROCEED_CAUTIOUSLY
    assert not any(p.policy_id == "POL_UNVERIFIED_TRANSFER" for p in result.policy_violations)
    # Ensure verification record is in the evidence graph
    assert any(n.evidence_type == EvidenceType.VERIFICATION_RESULT for n in result.evidence_nodes)


@pytest.mark.asyncio
async def test_inconclusive_verification_requires_independent_verification():
    """
    Verify that an action with INCONCLUSIVE verification requires VERIFY_INDEPENDENTLY.
    """
    class InconclusiveSemanticProvider(SemanticAnalysisProvider):
        @property
        def provider_name(self) -> str:
            return "test-provider"

        async def extract_conversation_understanding(
            self,
            transcript_text: str,
            speaker_turns: Optional[List[SpeakerTurn]] = None,
            context_metadata: Optional[dict[str, Any]] = None,
        ) -> ConversationUnderstanding:
            return ConversationUnderstanding(
                speaker_identities_claimed=[],
                requested_actions=[
                    RequestedAction(
                        action_type=ActionType.TRANSFER_FUNDS,
                        description="Vendor invoice settlement",
                        financial_amount=Decimal("8000.00"),
                        verification_status=VerificationStatus.INCONCLUSIVE,
                    )
                ],
                urgency_indicators=[],
                detected_contradictions=[],
                missing_critical_context=[],
                observable_events=[],
                assessment_status=AssessmentStatus.COMPLETED,
                is_assessment_complete=True,
            )

    orchestrator = AnalysisOrchestrator(semantic_provider=InconclusiveSemanticProvider())
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
        transcript_text="Test invoice payment",
    )

    assert result.decision == DecisionCategory.VERIFY_INDEPENDENTLY


# ─────────────────────────────────────────────────────────────────────────────
# 3. Temporal analysis, multi-speaker & financial shift tests
# ─────────────────────────────────────────────────────────────────────────────

def test_different_speakers_claiming_different_orgs_is_not_contradiction():
    """
    When speaker_1 claims Bank and speaker_2 claims Police,
    it must NOT be flagged as an identity contradiction.
    """
    events = [
        ConversationEvent(
            turn_index=0,
            speaker_id="speaker_1",
            event_type="identity_claim",
            summary="State Bank of India",
        ),
        ConversationEvent(
            turn_index=1,
            speaker_id="speaker_2",
            event_type="identity_claim",
            summary="Cyber Crime Branch",
        ),
    ]
    contradictions, escalations = TemporalAnalyzer.analyze_event_sequence(
        events=events,
        actions=[],
        urgency_markers=[],
    )
    assert len(contradictions) == 0


def test_same_speaker_shifting_organization_is_contradiction():
    """
    When the SAME speaker shifts their claimed organization,
    it must be flagged as a contradiction.
    """
    events = [
        ConversationEvent(
            turn_index=0,
            speaker_id="speaker_1",
            event_type="identity_claim",
            summary="Telecom Regulatory Authority",
        ),
        ConversationEvent(
            turn_index=2,
            speaker_id="speaker_1",
            event_type="identity_claim",
            summary="Mumbai Police Department",
        ),
    ]
    contradictions, escalations = TemporalAnalyzer.analyze_event_sequence(
        events=events,
        actions=[],
        urgency_markers=[],
    )
    assert len(contradictions) == 1
    assert "Speaker 'speaker_1' identity claims varied" in contradictions[0]


def test_same_speaker_changing_financial_amount_triggers_escalation():
    """
    When a speaker modifies the requested amount over the course of the call,
    it must be captured as a temporal pressure/escalation pattern.
    """
    actions = [
        RequestedAction(
            action_type=ActionType.TRANSFER_FUNDS,
            description="First penalty fee",
            financial_amount=Decimal("500.00"),
            speaker_id="caller_1",
        ),
        RequestedAction(
            action_type=ActionType.TRANSFER_FUNDS,
            description="Second penalty fee with compound fine",
            financial_amount=Decimal("5000.00"),
            speaker_id="caller_1",
        ),
    ]
    events = [
        ConversationEvent(
            turn_index=0,
            speaker_id="caller_1",
            event_type="action_request",
            summary="Pay 500 fine",
        ),
        ConversationEvent(
            turn_index=3,
            speaker_id="caller_1",
            event_type="action_request",
            summary="Amount increased to 5000",
        ),
    ]
    _, escalations = TemporalAnalyzer.analyze_event_sequence(
        events=events,
        actions=actions,
        urgency_markers=[],
    )
    assert len(escalations) >= 1
    assert any("changed requested financial amount" in esc for esc in escalations)


def test_initial_urgency_vs_actual_escalation():
    """
    Test distinction between an initial urgency statement vs true escalation across turns.
    """
    events_initial = [
        ConversationEvent(
            turn_index=0,
            speaker_id="caller",
            event_type="urgency_statement",
            summary="Need this confirmed quickly today.",
        )
    ]
    _, escalations_initial = TemporalAnalyzer.analyze_event_sequence(
        events=events_initial,
        actions=[],
        urgency_markers=[],
    )
    assert len(escalations_initial) == 0

    events_escalated = [
        ConversationEvent(
            turn_index=0,
            speaker_id="caller",
            event_type="general_inquiry",
            summary="Checking your account status.",
        ),
        ConversationEvent(
            turn_index=2,
            speaker_id="caller",
            event_type="urgency_escalation",
            summary="You must complete this immediately or face arrest.",
        ),
    ]
    _, escalations_escalated = TemporalAnalyzer.analyze_event_sequence(
        events=events_escalated,
        actions=[],
        urgency_markers=[],
    )
    assert len(escalations_escalated) >= 1
    assert "escalated" in escalations_escalated[0] or "introduced" in escalations_escalated[0]


# ─────────────────────────────────────────────────────────────────────────────
# 4. Evidence graph integrity & verification provenance tests
# ─────────────────────────────────────────────────────────────────────────────

def test_evidence_graph_integrity_and_validation():
    """
    Tests that EvidenceBuilder enforces DAG validation, node reachability,
    and rejects invalid references.
    """
    rec_id = uuid.uuid4()
    builder = EvidenceBuilder(rec_id)

    # Adding valid linked nodes
    transcript_id = builder.link_transcript_evidence("Sample transcript text.")
    action = RequestedAction(
        action_type=ActionType.TRANSFER_FUNDS,
        description="Wire money",
        financial_amount=Decimal("1000.00"),
    )
    action_id = builder.link_action_evidence(action, parent_node_id=transcript_id)

    assert builder.validate_graph_integrity() is True

    # Link independent verification record
    v_rec = IndependentVerificationRecord(
        verification_source="Corporate Bank Registry",
        verified_subject_or_claim="Account ownership",
        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED,
    )
    v_node_id = builder.link_verification_record(v_rec, action_id)
    assert v_rec.supporting_evidence_node_id == v_node_id
    assert builder.validate_graph_integrity() is True

    # Attempting to link non-existent node raises ValueError
    with pytest.raises(ValueError, match="does not exist in graph"):
        builder.link("non_existent_node_id", action_id, "invalid_link")

    with pytest.raises(ValueError, match="does not exist in graph"):
        builder.link(action_id, "non_existent_target_id", "invalid_link")


# ─────────────────────────────────────────────────────────────────────────────
# 5. Consent & missing data gate tests
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_analysis_ineligible_consent_returns_insufficient_evidence():
    """Verify that recordings with pending participant consent are barred from processing."""
    orchestrator = AnalysisOrchestrator()
    rec_id = uuid.uuid4()

    result = await orchestrator.analyze_recording(
        recording_id=rec_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.PENDING_CONSENT,
        transcript_text="Some transcript content",
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert "pending, unverified, or ineligible" in result.primary_reason


@pytest.mark.asyncio
async def test_analysis_missing_transcript_returns_insufficient_evidence():
    """Verify that recordings without transcripts are marked as INSUFFICIENT_EVIDENCE, not LOW_RISK."""
    orchestrator = AnalysisOrchestrator()
    rec_id = uuid.uuid4()

    result = await orchestrator.analyze_recording(
        recording_id=rec_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text=None,
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert "No speech transcript is available" in result.primary_reason
    assert "Spoken conversation transcript is missing or uncompleted." in result.missing_evidence_items
