"""
Core schemas for LUGIA Contextual Intelligence Architecture.

Guarantees:
- Meaning and context represented as structured entities, not arbitrary keyword matching.
- Distinguishes uploader claims from independently verified facts.
- Explicit uncertainty and missing information representations.
- Deterministic decision categories:
  - PROCEED_CAUTIOUSLY
  - VERIFY_INDEPENDENTLY
  - DO_NOT_COMPLY
  - INSUFFICIENT_EVIDENCE
"""
from __future__ import annotations

from decimal import Decimal
import enum
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class DecisionCategory(str, enum.Enum):
    """The four core LUGIA decision categories."""
    PROCEED_CAUTIOUSLY = "proceed_cautiously"
    VERIFY_INDEPENDENTLY = "verify_independently"
    DO_NOT_COMPLY = "do_not_comply"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class ActionType(str, enum.Enum):
    """
    Standardized, structured action categories.
    Distinguishes requested action mechanics (financial, credential, configuration, verification).
    """
    TRANSFER_FUNDS = "transfer_funds"
    DISCLOSE_CREDENTIAL_OR_OTP = "disclose_credential_or_otp"
    INSTALL_REMOTE_SOFTWARE = "install_remote_software"
    MODIFY_SECURITY_SETTINGS = "modify_security_settings"
    PURCHASE_GIFT_CARD_OR_CRYPTO = "purchase_gift_card_or_crypto"
    INDEPENDENT_VERIFICATION_REQUEST = "independent_verification_request"
    GENERAL_INQUIRY_OR_CONVERSATION = "general_inquiry_or_conversation"
    PAYMENT_DISCUSSION = "payment_discussion"  # Payment discussed or mentioned without explicit transfer instruction
    OTHER_ACTION = "other_action"
    UNKNOWN = "unknown"


class EvidenceAttribution(str, enum.Enum):
    """
    Identifies the precise epistemic and speaker attribution source for every claim and node:
    - DIRECT_NARRATOR_STATEMENT: The narrator speaks directly on their own behalf.
    - NARRATOR_REPORTED_THIRD_PARTY_STATEMENT: The narrator recounts what another party reportedly said.
    - NARRATOR_INTERPRETATION: The narrator's subjective interpretation or understanding.
    - NARRATOR_QUESTION_OR_INTENTION: Questions, inquiries, or intentions expressed by the narrator.
    - INDEPENDENTLY_VERIFIED_EXTERNAL_EVIDENCE: Out-of-band documentary or external confirmation.
    """
    DIRECT_NARRATOR_STATEMENT = "direct_narrator_statement"
    NARRATOR_REPORTED_THIRD_PARTY_STATEMENT = "narrator_reported_third_party_statement"
    NARRATOR_INTERPRETATION = "narrator_interpretation"
    NARRATOR_QUESTION_OR_INTENTION = "narrator_question_or_intention"
    INDEPENDENTLY_VERIFIED_EXTERNAL_EVIDENCE = "independently_verified_external_evidence"


class EvidenceType(str, enum.Enum):
    """Types of evidence tracked in the evidence graph."""
    AUDIO_RECORDING = "audio_recording"
    TRANSCRIPT_SEGMENT = "transcript_segment"
    SPEAKER_TURN = "speaker_turn"
    EXTRACTED_CLAIM = "extracted_claim"
    REQUESTED_ACTION = "requested_action"
    CONVERSATION_EVENT = "conversation_event"
    VERIFICATION_RESULT = "verification_result"
    SAFETY_POLICY = "safety_policy"
    GROUNDED_EVIDENCE = "grounded_evidence"


class VerificationStatus(str, enum.Enum):
    """
    Explicit verification status for identities, claims, and actions.
    Guarantees that unverified or self-reported claims are never treated as facts.
    """
    NOT_ASSESSED = "not_assessed"
    NOT_PROVIDED = "not_provided"
    PENDING = "pending"
    INCONCLUSIVE = "inconclusive"
    INDEPENDENTLY_VERIFIED = "independently_verified"
    FAILED = "failed"


class AssessmentStatus(str, enum.Enum):
    """
    Status of the semantic assessment pipeline.
    Explicitly distinguishes unavailable, failed, incomplete, and completed runs.
    """
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    INCOMPLETE = "incomplete"
    COMPLETED = "completed"


class UrgencyIndicator(str, enum.Enum):
    """Observable pressure markers (not assumed malicious intent)."""
    TIME_SENSITIVITY = "time_sensitivity"                # e.g., 'must act in next 10 minutes'
    THREAT_OF_ARREST_OR_LEGAL = "threat_of_legal_action"  # e.g., 'police warrant issued'
    THREAT_OF_ACCOUNT_FREEZE = "threat_of_account_freeze" # e.g., 'account will be permanently suspended'
    ISOLATION_REQUEST = "isolation_request"               # e.g., 'do not hang up or talk to bank'
    EMOTIONAL_COERCION = "emotional_coercion"             # e.g., 'emergency regarding a relative'
    NONE_OBSERVED = "none_observed"


class ClaimedIdentity(BaseModel):
    """
    Identity and organisation claimed by a speaker.
    Strictly isolated from verified identity evidence.
    """
    model_config = ConfigDict(from_attributes=True)

    claimed_name: Optional[str] = None
    claimed_organization: Optional[str] = None
    claimed_role: Optional[str] = None
    claimed_official_status: bool = False
    speaker_id: Optional[str] = None
    evidence_turn_index: Optional[int] = None
    verification_status: VerificationStatus = VerificationStatus.NOT_ASSESSED
    verification_source: Optional[str] = None


class IndependentVerificationRecord(BaseModel):
    """
    Explicit record of an independent out-of-band verification.
    Guarantees provenance:
    - verification_source: external authority or artifact (e.g. 'known-official bank directory', 'signed lease agreement').
    - verification_timestamp: UTC timestamp when check occurred.
    - verified_subject_or_claim: exact statement, entity or action validated.
    - verification_status: clear outcome (INDEPENDENTLY_VERIFIED, FAILED, INCONCLUSIVE).
    - supporting_evidence_node_id: reference to evidence graph node.
    - notes: factual notes on the verification method.
    """
    model_config = ConfigDict(from_attributes=True)

    verification_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    verification_source: str
    verification_timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    verified_subject_or_claim: str
    verification_status: VerificationStatus
    supporting_evidence_node_id: Optional[str] = None
    notes: Optional[str] = None


class VerifiedIdentity(BaseModel):
    """
    Independently verified identity evidence backed by concrete verification artifacts.
    """
    model_config = ConfigDict(from_attributes=True)

    speaker_id: str
    verified_name: str
    verified_organization: str
    verification_record: IndependentVerificationRecord


class RequestedAction(BaseModel):
    """
    Structured representation of what a speaker is requesting the user do.
    """
    model_config = ConfigDict(from_attributes=True)

    action_type: ActionType
    description: str
    target_beneficiary_or_account: Optional[str] = None
    financial_amount: Optional[Decimal] = None
    financial_currency: Optional[str] = None
    stated_reason: Optional[str] = None
    is_irreversible: bool = False
    speaker_id: Optional[str] = None
    evidence_turn_index: Optional[int] = None
    attribution: EvidenceAttribution = EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT
    verification_status: VerificationStatus = VerificationStatus.NOT_ASSESSED
    verification_record: Optional[IndependentVerificationRecord] = None


class SpeakerTurn(BaseModel):
    """
    A single spoken turn within the transcript.
    """
    model_config = ConfigDict(from_attributes=True)

    turn_index: int
    speaker_id: str
    text: str
    start_time_ms: Optional[int] = None
    end_time_ms: Optional[int] = None


class ConversationEvent(BaseModel):
    """
    A discrete event in the conversational timeline with sequence tracking.
    """
    model_config = ConfigDict(from_attributes=True)

    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    turn_index: int
    timestamp_offset_ms: Optional[int] = None
    speaker_id: str
    event_type: str  # e.g., "identity_claim", "action_request", "urgency_escalation"
    summary: str
    supporting_quote: Optional[str] = None


class EvidenceNode(BaseModel):
    """A verified node in the evidence trace."""
    model_config = ConfigDict(from_attributes=True)

    node_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    evidence_type: EvidenceType
    reference_id: str
    description: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    confidence_or_strength: Optional[float] = None  # Described as signal strength, not proof
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvidenceEdge(BaseModel):
    """Directed link between evidence items."""
    source_node_id: str
    target_node_id: str
    relationship: str  # e.g., "supports", "contradicts", "triggers_policy", "derived_from"


class GroundedClaim(BaseModel):
    """
    Evidence-grounded claim extracted strictly from verbatim transcript statements.
    Ensures every claim is tied to an exact supporting quote and source provenance.
    """
    model_config = ConfigDict(from_attributes=True)

    category: str  # e.g., "requested_action", "financial_context", "claimed_identity", "urgency_and_pressure", "verification_instructions", "missing_context"
    extracted_value: str
    supporting_transcript_excerpt: str
    attribution: EvidenceAttribution = EvidenceAttribution.DIRECT_NARRATOR_STATEMENT
    evidence_source: str = "prisma_v3_stt"
    confidence_or_status: str = "observed_in_transcript"
    is_explicit: bool = True  # True if explicitly stated in text; False if inferred
    notes: Optional[str] = None


class ConversationUnderstanding(BaseModel):
    """
    Structured conversational interpretation produced by semantic models.
    """
    model_config = ConfigDict(from_attributes=True)

    speaker_identities_claimed: List[ClaimedIdentity] = Field(default_factory=list)
    verified_identities: List[VerifiedIdentity] = Field(default_factory=list)
    requested_actions: List[RequestedAction] = Field(default_factory=list)
    urgency_indicators: List[UrgencyIndicator] = Field(default_factory=list)
    detected_contradictions: List[str] = Field(default_factory=list)
    missing_critical_context: List[str] = Field(default_factory=list)
    observable_events: List[ConversationEvent] = Field(default_factory=list)
    grounded_claims: List[GroundedClaim] = Field(default_factory=list)
    assessment_status: AssessmentStatus = AssessmentStatus.INCOMPLETE
    is_assessment_complete: bool = False


class PolicyViolation(BaseModel):
    """A specific, explicit safety policy violation."""
    policy_id: str
    policy_name: str
    severity: str  # "critical", "high", "moderate", "advisory"
    explanation: str
    linked_evidence_node_ids: List[str] = Field(default_factory=list)


class AnalysisResult(BaseModel):
    """
    Complete, traceable outcome of the LUGIA Contextual Intelligence Pipeline.
    """
    model_config = ConfigDict(from_attributes=True)

    recording_id: uuid.UUID
    decision: DecisionCategory
    primary_reason: str
    detailed_justifications: List[str] = Field(default_factory=list)
    policy_violations: List[PolicyViolation] = Field(default_factory=list)
    missing_evidence_items: List[str] = Field(default_factory=list)
    contradictions: List[str] = Field(default_factory=list)
    action_summaries: List[RequestedAction] = Field(default_factory=list)
    evidence_nodes: List[EvidenceNode] = Field(default_factory=list)
    evidence_edges: List[EvidenceEdge] = Field(default_factory=list)
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    model_provider_used: str = "none"  # Explicitly reports provider (e.g. "evon-v3.3", "unavailable", "none")
