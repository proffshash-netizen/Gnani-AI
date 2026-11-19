"""
Decision Calibration & Evidence Sufficiency Audit Tests (Phase 4.6).

Isolated deterministic software fixtures to audit:
1. Explicit transfer instruction with sufficient supporting evidence (VERIFY_INDEPENDENTLY when unverified, PROCEED_CAUTIOUSLY when verified).
2. Payment discussion without a transfer instruction (INSUFFICIENT_EVIDENCE when context missing; PROCEED_CAUTIOUSLY when purely informational with no missing context).
3. Deadline without coercion (temporal urgency does not trigger coercion policy).
4. Missing caller identity (recorded as missing evidence / unverified claim, not malicious fraud).
5. Reported identity without independent verification (NOT_PROVIDED/UNVERIFIED tracked as unverified, not proof).
6. Missing beneficiary or payment destination (explicitly captured as missing evidence).
7. Narrator question mistaken for caller instruction (preserved as narrator intention, not caller directive).
8. Conflicting claims with different attribution (two speakers or narrator vs caller is not a contradiction; same speaker shifting is).
9. Incomplete external verification (INCONCLUSIVE or PENDING status triggers VERIFY_INDEPENDENTLY).
10. Insufficient evidence despite a successful transcription (transcription exists, but context/details are incomplete).
11. Evidence attribution preserved through API retrieval.

NOTE: All test fixtures in this suite are isolated deterministic software fixtures testing code paths,
strictly labeled as such, not real human recordings or fabricated AI model outputs.
"""
from __future__ import annotations

from decimal import Decimal
import uuid
from typing import Any, List, Optional
import pytest

from app.models.consent import ParticipantConsentStatus
from app.services.analysis.conversation_parser import (
    SemanticAnalysisProvider,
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
    EvidenceAttribution,
    GroundedClaim,
    IndependentVerificationRecord,
    PolicyViolation,
    RequestedAction,
    UrgencyIndicator,
    VerificationStatus,
)


class DeterministicCalibrationProvider(SemanticAnalysisProvider):
    """Synthetic test fixture provider providing controlled ConversationUnderstanding."""

    def __init__(self, understanding: ConversationUnderstanding, provider_id: str = "deterministic_calibration_fixture") -> None:
        self._understanding = understanding
        self._provider_name = provider_id

    @property
    def provider_name(self) -> str:
        return self._provider_name

    async def extract_conversation_understanding(
        self,
        transcript_text: str,
        speaker_turns: Optional[List[Any]] = None,
        context_metadata: Optional[dict[str, Any]] = None,
    ) -> ConversationUnderstanding:
        return self._understanding


# ── Test 1: Explicit Transfer Instruction with Sufficient Supporting Evidence ──

@pytest.mark.asyncio
async def test_explicit_transfer_instruction_with_verified_evidence():
    """
    Test 1: Explicit transfer instruction where all financial parameters are present
    and out-of-band independent verification is documented.
    Must calibrate to PROCEED_CAUTIOUSLY.
    """
    verification = IndependentVerificationRecord(
        verification_source="known_official_procurement_contract_v2",
        verified_subject_or_claim="Vendor invoice INV-9902 approved for Acme Supplies",
        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED,
        notes="Invoice confirmed against verified accounting ledger",
    )
    action = RequestedAction(
        action_type=ActionType.TRANSFER_FUNDS,
        description="Wire payment of $5,000 for verified vendor invoice INV-9902",
        target_beneficiary_or_account="Acme Supplies Ltd (Account 987654321)",
        financial_amount=Decimal("5000.00"),
        financial_currency="USD",
        stated_reason="Vendor invoice payment",
        is_irreversible=True,
        attribution=EvidenceAttribution.DIRECT_NARRATOR_STATEMENT,
        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED,
        verification_record=verification,
    )
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[action],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=[],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Verified vendor payment instruction.",
    )

    assert result.decision == DecisionCategory.PROCEED_CAUTIOUSLY
    assert len(result.policy_violations) == 0
    assert any("documented independent verification" in j for j in result.detailed_justifications)


# ── Test 2: Payment Discussion Without a Transfer Instruction ─────────────────

@pytest.mark.asyncio
async def test_payment_discussion_without_transfer_instruction_not_flagged_as_unverified_transfer():
    """
    Test 2: A conversation mentions or discusses payments (ActionType.PAYMENT_DISCUSSION)
    without an explicit directive to transfer funds.
    It must NOT trigger the POL_UNVERIFIED_TRANSFER policy violation.
    """
    action = RequestedAction(
        action_type=ActionType.PAYMENT_DISCUSSION,
        description="Discussion of general payment options for next year's subscription",
        target_beneficiary_or_account=None,
        financial_amount=None,
        financial_currency=None,
        stated_reason="Subscription inquiry",
        is_irreversible=False,
        attribution=EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT,
        verification_status=VerificationStatus.NOT_PROVIDED,
    )
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[action],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=[],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Payment discussion without transfer instruction.",
    )

    # Must NOT be DO_NOT_COMPLY, and must NOT trigger POL_UNVERIFIED_TRANSFER
    assert not any(p.policy_id == "POL_UNVERIFIED_TRANSFER" for p in result.policy_violations)
    assert result.decision != DecisionCategory.DO_NOT_COMPLY


# ── Test 3: Deadline Without Coercion ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_deadline_without_coercion_does_not_trigger_coercion_policy():
    """
    Test 3: An ordinary temporal deadline (TIME_SENSITIVITY) is present without isolation
    or legal/arrest threats.
    Must NOT trigger POL_ISOLATION_COERCION or be labeled as malicious pressure.
    """
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[],
        urgency_indicators=[UrgencyIndicator.TIME_SENSITIVITY],
        detected_contradictions=[],
        missing_critical_context=[],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Filing is due by 5 PM today.",
    )

    assert not any(p.policy_id == "POL_ISOLATION_COERCION" for p in result.policy_violations)
    assert result.decision == DecisionCategory.PROCEED_CAUTIOUSLY


# ── Test 4: Missing Caller Identity ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_missing_caller_identity_is_missing_evidence_not_malicious_fraud():
    """
    Test 4: When the caller identity is completely unstated or missing,
    it must be recorded as missing evidence / missing context, not as confirmed fraud.
    """
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=["Caller identity and claiming organization are unstated in the recording."],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Caller identity is unstated.",
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert any("Caller identity" in m for m in result.missing_evidence_items)
    assert len(result.policy_violations) == 0  # No policy violations fabricated


# ── Test 5: Reported Identity Without Independent Verification ───────────────

@pytest.mark.asyncio
async def test_reported_identity_without_verification_remains_unverified():
    """
    Test 5: A caller claims to represent 'Apex Bank', but verification status is NOT_PROVIDED.
    The system must track it as UNVERIFIED without asserting that it is fraudulent impersonation.
    """
    identity = ClaimedIdentity(
        claimed_organization="Apex Bank",
        claimed_role="Representative",
        verification_status=VerificationStatus.NOT_PROVIDED,
    )
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[identity],
        requested_actions=[],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=[],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Calling from Apex Bank.",
    )

    # Missing evidence tracks the unverified identity
    assert any("Apex Bank" in m and "UNVERIFIED" in m for m in result.missing_evidence_items)
    # Does not accuse impersonation (no DO_NOT_COMPLY)
    assert result.decision != DecisionCategory.DO_NOT_COMPLY


# ── Test 6: Missing Beneficiary or Payment Destination ────────────────────────

@pytest.mark.asyncio
async def test_missing_beneficiary_recorded_as_missing_evidence():
    """
    Test 6: When a payment is discussed or instructed but the destination beneficiary is missing,
    the missing evidence item must explicitly reflect the absence of beneficiary details.
    """
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[
            RequestedAction(
                action_type=ActionType.PAYMENT_DISCUSSION,
                description="Payment discussion",
                target_beneficiary_or_account=None,
                financial_amount=None,
                attribution=EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT,
            )
        ],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=["Payment destination / recipient beneficiary is not specified."],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Payment discussion without beneficiary.",
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert any("recipient beneficiary is not specified" in m for m in result.missing_evidence_items)


# ── Test 7: Narrator Question Mistaken for Caller Instruction ─────────────────

@pytest.mark.asyncio
async def test_narrator_question_is_not_treated_as_caller_instruction():
    """
    Test 7: The narrator asks 'whether the requested action needs independent verification'.
    This is an inquiry from the narrator (NARRATOR_QUESTION_OR_INTENTION), NOT a caller instruction.
    It must not be mapped as an action request from a caller.
    """
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[],  # Narrator asking a question does NOT generate a requested action for user
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=[],
        grounded_claims=[
            GroundedClaim(
                category="verification_instructions",
                extracted_value="Narrator expresses personal intention to seek independent verification.",
                supporting_transcript_excerpt="whether the requested action needs independent verification",
                attribution=EvidenceAttribution.NARRATOR_QUESTION_OR_INTENTION,
                is_explicit=True,
            )
        ],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Narrator wondering about verification.",
    )

    # With no caller action requested and no missing context, this should evaluate calmly
    assert len(result.action_summaries) == 0
    assert result.decision == DecisionCategory.PROCEED_CAUTIOUSLY
    # Evidence graph must carry the node with narrator question attribution
    question_nodes = [n for n in result.evidence_nodes if "narrator_question_or_intention" in n.description]
    assert len(question_nodes) == 1


# ── Test 8: Conflicting Claims with Different Attribution ─────────────────────

@pytest.mark.asyncio
async def test_claims_from_different_speakers_or_narrator_are_not_contradictions():
    """
    Test 8: Two different speakers or narrator vs reported third party claiming different things
    does NOT constitute an internal temporal contradiction.
    """
    events = [
        ConversationEvent(
            turn_index=0,
            speaker_id="narrator",
            event_type="identity_claim",
            summary="Personal Account Holder",
        ),
        ConversationEvent(
            turn_index=1,
            speaker_id="caller",
            event_type="identity_claim",
            summary="Metro Logistics",
        ),
    ]
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=[],
        observable_events=events,
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Two different speakers.",
    )

    assert len(result.contradictions) == 0
    assert result.decision == DecisionCategory.PROCEED_CAUTIOUSLY


# ── Test 9: Incomplete External Verification ──────────────────────────────────

@pytest.mark.asyncio
async def test_incomplete_external_verification_triggers_verify_independently():
    """
    Test 9: A financial transfer has an associated verification record whose status is
    INCONCLUSIVE or PENDING.
    Must trigger VERIFY_INDEPENDENTLY rather than being accepted as verified.
    """
    verification = IndependentVerificationRecord(
        verification_source="supplier_directory_lookup",
        verified_subject_or_claim="Supplier bank details",
        verification_status=VerificationStatus.INCONCLUSIVE,
        notes="Directory listing could not confirm bank account number match",
    )
    action = RequestedAction(
        action_type=ActionType.TRANSFER_FUNDS,
        description="Wire $2,000 to supplier account",
        target_beneficiary_or_account="Supplier LLC",
        financial_amount=Decimal("2000.00"),
        financial_currency="USD",
        is_irreversible=True,
        attribution=EvidenceAttribution.DIRECT_NARRATOR_STATEMENT,
        verification_status=VerificationStatus.INCONCLUSIVE,
        verification_record=verification,
    )
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[action],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=[],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Inconclusive verification.",
    )

    assert result.decision == DecisionCategory.VERIFY_INDEPENDENTLY
    assert any(p.policy_id == "POL_UNVERIFIED_TRANSFER" for p in result.policy_violations)


# ── Test 10: Insufficient Evidence Despite Successful Transcription ───────────

@pytest.mark.asyncio
async def test_insufficient_evidence_despite_successful_transcription():
    """
    Test 10: A valid, successful transcription was produced, but it lacks critical
    transaction details or conversation context.
    The system MUST return INSUFFICIENT_EVIDENCE, not assume safety.
    """
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=[
            "Audio recording is truncated before any context or request is stated.",
            "Caller identity is missing.",
        ],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Hello? Yes, I can hear you. Wait, let me...",
    )

    assert result.decision == DecisionCategory.INSUFFICIENT_EVIDENCE
    assert "Critical conversational context is missing" in result.primary_reason
    assert len(result.missing_evidence_items) >= 2


# ── Test 11: Evidence Attribution Preserved Through API Retrieval ──────────────

@pytest.mark.asyncio
async def test_evidence_attribution_preserved_through_api_retrieval():
    """
    Test 11: Verify that EvidenceAttribution propagates intact through the orchestrator,
    evidence graph, action summaries, and is fully accessible to the API response model.
    """
    claim = GroundedClaim(
        category="requested_action",
        extracted_value="Caller asked to confirm details",
        supporting_transcript_excerpt="verify details",
        attribution=EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT,
        is_explicit=True,
    )
    action = RequestedAction(
        action_type=ActionType.PAYMENT_DISCUSSION,
        description="Payment discussion reported by narrator",
        attribution=EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT,
    )
    understanding = ConversationUnderstanding(
        speaker_identities_claimed=[],
        requested_actions=[action],
        urgency_indicators=[],
        detected_contradictions=[],
        missing_critical_context=["Financial payment amount is not specified."],
        grounded_claims=[claim],
        observable_events=[],
        assessment_status=AssessmentStatus.COMPLETED,
        is_assessment_complete=True,
    )

    orchestrator = AnalysisOrchestrator(semantic_provider=DeterministicCalibrationProvider(understanding))
    result = await orchestrator.analyze_recording(
        recording_id=uuid.uuid4(),
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Deterministic fixture: Verify details.",
    )

    # Attribution on action summaries
    assert len(result.action_summaries) == 1
    assert result.action_summaries[0].attribution == EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT

    # Attribution on graph nodes & edges
    node_attributions = [n.description for n in result.evidence_nodes if "narrator_reported_third_party_statement" in n.description]
    assert len(node_attributions) >= 1

    edge_relationships = [e.relationship for e in result.evidence_edges if "narrator_reported_third_party_statement" in e.relationship]
    assert len(edge_relationships) >= 1
