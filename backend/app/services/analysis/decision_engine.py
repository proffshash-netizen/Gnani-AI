"""
Deterministic Safety Policy and Decision Engine.

Enforces clear safety rules without arbitrary weighted score calculations:
1. Missing verification is UNKNOWN, not SAFE.
2. Missing transcript or uncompleted semantic extraction is NOT ASSESSED -> INSUFFICIENT_EVIDENCE.
3. No extracted actions does NOT default to PROCEED_CAUTIOUSLY if critical context is missing,
   contradictions exist, or assessment is incomplete.
4. Critical policy violations (e.g. OTP disclosure, unverified remote software) mandate DO_NOT_COMPLY.
5. High-risk financial requests with unverified or inconclusive status mandate VERIFY_INDEPENDENTLY
   (precautionary verification, distinct from malicious DO_NOT_COMPLY).
6. Preserves contradictions, missing context, and traceable evidence paths.
"""
from __future__ import annotations

import uuid
from typing import List, Optional

from app.services.analysis.evidence_builder import EvidenceBuilder
from app.services.analysis.schemas import (
    ActionType,
    AnalysisResult,
    AssessmentStatus,
    ConversationUnderstanding,
    DecisionCategory,
    PolicyViolation,
    RequestedAction,
    UrgencyIndicator,
    VerificationStatus,
)


class DecisionEngine:
    """
    Deterministic safety policy evaluator.
    """

    CRITICAL_POLICIES = {
        "POL_OTP_CREDENTIAL": {
            "name": "Mandatory Credential & OTP Confidentiality",
            "rule": "One-time passwords, passwords, and PINs must never be disclosed over spoken phone calls.",
            "action": DecisionCategory.DO_NOT_COMPLY,
            "severity": "critical",
        },
        "POL_REMOTE_ACCESS": {
            "name": "Prohibition of Unverified Remote Access Tools",
            "rule": "Third-party remote desktop software (AnyDesk, TeamViewer, etc.) requested by incoming callers must not be installed.",
            "action": DecisionCategory.DO_NOT_COMPLY,
            "severity": "critical",
        },
        "POL_UNVERIFIED_TRANSFER": {
            "name": "Independent Authentication for Irreversible Financial Actions",
            "rule": "Unplanned or pressured money transfers require independent verification through known-official channels before execution.",
            "action": DecisionCategory.VERIFY_INDEPENDENTLY,
            "severity": "high",
        },
        "POL_ISOLATION_COERCION": {
            "name": "Interference with Third-Party Consultation",
            "rule": "Instructions to stay on the call or avoid contacting family/officials indicate high coercion risk.",
            "action": DecisionCategory.VERIFY_INDEPENDENTLY,
            "severity": "high",
        },
    }

    @classmethod
    def evaluate(
        cls,
        recording_id: uuid.UUID,
        has_transcript: bool,
        understanding: Optional[ConversationUnderstanding],
        evidence_builder: EvidenceBuilder,
        temporal_contradictions: List[str] | None = None,
        escalations: List[str] | None = None,
        provider_name: str = "none",
    ) -> AnalysisResult:
        """
        Evaluates context, actions, and evidence to produce an auditable recommendation.
        """
        violations: List[PolicyViolation] = []
        justifications: List[str] = []
        missing_evidence: List[str] = []
        contradictions: List[str] = list(temporal_contradictions or [])

        # ── Case 1: Missing transcript -> Cannot assess ──────────────────────
        if not has_transcript or understanding is None:
            missing_evidence.append("Spoken conversation transcript is missing or uncompleted.")
            return AnalysisResult(
                recording_id=recording_id,
                decision=DecisionCategory.INSUFFICIENT_EVIDENCE,
                primary_reason="No speech transcript is available to evaluate the conversation.",
                detailed_justifications=[
                    "Audio recording has not been transcribed yet.",
                    "LUGIA cannot infer safety or trustworthiness without verified conversational content.",
                ],
                policy_violations=[],
                missing_evidence_items=missing_evidence,
                contradictions=[],
                action_summaries=[],
                evidence_nodes=evidence_builder.nodes,
                evidence_edges=evidence_builder.edges,
                model_provider_used=provider_name,
            )

        # Append contradictions from semantic understanding
        for c in understanding.detected_contradictions:
            if c not in contradictions:
                contradictions.append(c)

        # Append missing critical context from semantic understanding
        for mc in understanding.missing_critical_context:
            if mc not in missing_evidence:
                missing_evidence.append(mc)

        # ── Case 2: Incomplete, failed, or unavailable semantic assessment ───
        if (
            not understanding.is_assessment_complete
            or understanding.assessment_status != AssessmentStatus.COMPLETED
            or provider_name in ("none", "unavailable")
        ):
            missing_evidence.append(
                f"Contextual semantic reasoning engine is not operational or completed (status: {understanding.assessment_status.value})."
            )
            return AnalysisResult(
                recording_id=recording_id,
                decision=DecisionCategory.INSUFFICIENT_EVIDENCE,
                primary_reason=f"Contextual intelligence assessment is {understanding.assessment_status.value}.",
                detailed_justifications=[
                    "LUGIA strictly avoids keyword-guessing heuristics and requires an active semantic reasoning model.",
                    "Until semantic extraction is genuinely operational and completed, spoken claims cannot be evaluated safely.",
                ],
                policy_violations=[],
                missing_evidence_items=missing_evidence,
                contradictions=contradictions,
                action_summaries=understanding.requested_actions,
                evidence_nodes=evidence_builder.nodes,
                evidence_edges=evidence_builder.edges,
                model_provider_used=provider_name,
            )

        # ── Link any grounded claims into the evidence graph ─────────────────
        if hasattr(understanding, "grounded_claims") and understanding.grounded_claims:
            for gclaim in understanding.grounded_claims:
                evidence_builder.link_grounded_claim(gclaim)

        # ── Case 3: Missing critical conversational context ──────────────────
        # If the transcript was ambiguous, truncated, or missing critical context, do not assume safety
        if understanding.missing_critical_context:
            all_missing = list(missing_evidence) + [f"Missing context: {item}" for item in understanding.missing_critical_context]
            return AnalysisResult(
                recording_id=recording_id,
                decision=DecisionCategory.INSUFFICIENT_EVIDENCE,
                primary_reason="Critical conversational context is missing from the transcript.",
                detailed_justifications=[
                    "Transcript analysis indicated gaps or incomplete contextual information.",
                    "Safety cannot be presumed when critical conversational context is absent.",
                ] + [f"Missing context: {item}" for item in understanding.missing_critical_context],
                policy_violations=[],
                missing_evidence_items=all_missing,
                contradictions=contradictions,
                action_summaries=understanding.requested_actions,
                evidence_nodes=evidence_builder.nodes,
                evidence_edges=evidence_builder.edges,
                model_provider_used=provider_name,
            )

        # ── Case 4: Evaluate actions and identity claims ──────────────────────
        actions = understanding.requested_actions
        action_node_ids = []
        for act in actions:
            node_id = evidence_builder.link_action_evidence(act)
            if act.verification_record:
                evidence_builder.link_verification_record(act.verification_record, node_id)
            action_node_ids.append((act, node_id))

        has_critical_violation = False
        has_high_violation = False
        requires_verification_due_to_action = False

        for act, node_id in action_node_ids:
            # Policy 1: OTP or Credential disclosure (Malicious / High Hazard)
            if act.action_type == ActionType.DISCLOSE_CREDENTIAL_OR_OTP:
                pol = cls.CRITICAL_POLICIES["POL_OTP_CREDENTIAL"]
                violation = PolicyViolation(
                    policy_id="POL_OTP_CREDENTIAL",
                    policy_name=pol["name"],
                    severity=pol["severity"],
                    explanation=f"Caller requested disclosure of confidential authentication data: '{act.description}'.",
                    linked_evidence_node_ids=[node_id],
                )
                violations.append(violation)
                evidence_builder.link_policy_violation(violation, node_id)
                has_critical_violation = True
                justifications.append(
                    "Explicit violation of core safety policy: OTP and passwords must never be shared."
                )

            # Policy 2: Remote software installation (Malicious / High Hazard)
            elif act.action_type == ActionType.INSTALL_REMOTE_SOFTWARE:
                pol = cls.CRITICAL_POLICIES["POL_REMOTE_ACCESS"]
                violation = PolicyViolation(
                    policy_id="POL_REMOTE_ACCESS",
                    policy_name=pol["name"],
                    severity=pol["severity"],
                    explanation=f"Caller requested installation of remote access software: '{act.description}'.",
                    linked_evidence_node_ids=[node_id],
                )
                violations.append(violation)
                evidence_builder.link_policy_violation(violation, node_id)
                has_critical_violation = True
                justifications.append(
                    "Explicit violation of remote access policy: Unverified caller requested device access tool."
                )

            # Policy 3: Financial transfer or crypto purchase
            elif act.action_type in (
                ActionType.TRANSFER_FUNDS,
                ActionType.PURCHASE_GIFT_CARD_OR_CRYPTO,
            ):
                if act.verification_status != VerificationStatus.INDEPENDENTLY_VERIFIED:
                    pol = cls.CRITICAL_POLICIES["POL_UNVERIFIED_TRANSFER"]
                    violation = PolicyViolation(
                        policy_id="POL_UNVERIFIED_TRANSFER",
                        policy_name=pol["name"],
                        severity=pol["severity"],
                        explanation=(
                            f"Caller requested financial movement: '{act.description}' without independent verification "
                            f"(current status: {act.verification_status.value})."
                        ),
                        linked_evidence_node_ids=[node_id],
                    )
                    violations.append(violation)
                    evidence_builder.link_policy_violation(violation, node_id)
                    requires_verification_due_to_action = True
                    justifications.append(
                        "Irreversible financial transfer requested over voice call requires out-of-band independent verification."
                    )
                else:
                    source_desc = act.verification_record.verification_source if act.verification_record else act.verification_source
                    justifications.append(
                        f"Financial action '{act.description}' has documented independent verification from '{source_desc}'."
                    )

        # Policy 4: Isolation coercion
        if UrgencyIndicator.ISOLATION_REQUEST in understanding.urgency_indicators:
            pol = cls.CRITICAL_POLICIES["POL_ISOLATION_COERCION"]
            violation = PolicyViolation(
                policy_id="POL_ISOLATION_COERCION",
                policy_name=pol["name"],
                severity=pol["severity"],
                explanation="Caller pressured the user not to verify or discuss the request with others.",
                linked_evidence_node_ids=[evidence_builder.root_node_id],
            )
            violations.append(violation)
            evidence_builder.link_policy_violation(violation, evidence_builder.root_node_id)
            has_high_violation = True
            justifications.append("Active isolation instructions observed during conversation.")

        # Identity verification tracking (Missing identity verification is UNKNOWN, not safe)
        for identity in understanding.speaker_identities_claimed:
            if identity.claimed_organization:
                claim_node_id = evidence_builder.link_claim_evidence(identity)
                if identity.verification_status != VerificationStatus.INDEPENDENTLY_VERIFIED:
                    missing_evidence.append(
                        f"Identity claimed as '{identity.claimed_organization}' is UNVERIFIED (status: {identity.verification_status.value}). "
                        "Caller ID or vocal assertion does not constitute proof."
                    )

        # Append escalations to justifications if present
        if escalations:
            for esc in escalations:
                justifications.append(f"Observed pattern: {esc}")

        # ── Formulate Final Deterministic Decision ───────────────────────────
        if has_critical_violation:
            decision = DecisionCategory.DO_NOT_COMPLY
            primary_reason = (
                "Critical safety violation: The requested action directly violates core safety policies "
                "(e.g., OTP disclosure or unauthorized remote device control)."
            )
        elif requires_verification_due_to_action or has_high_violation or (actions and missing_evidence):
            decision = DecisionCategory.VERIFY_INDEPENDENTLY
            primary_reason = (
                "Independent verification required: The conversation requests sensitive action without "
                "independently authenticated credentials or identity."
            )
        elif contradictions:
            decision = DecisionCategory.VERIFY_INDEPENDENTLY
            primary_reason = (
                "Independent verification required: Inconsistencies or contradictions were detected across speaker statements."
            )
            justifications.extend([f"Statement inconsistency: {c}" for c in contradictions])
        elif escalations:
            decision = DecisionCategory.VERIFY_INDEPENDENTLY
            primary_reason = (
                "Independent verification required: Pressure or urgency escalated noticeably during the conversation."
            )
        elif not actions:
            decision = DecisionCategory.PROCEED_CAUTIOUSLY
            primary_reason = (
                "No sensitive action requested: Conversation was assessed as informational with no high-risk instruction observed."
            )
        else:
            decision = DecisionCategory.PROCEED_CAUTIOUSLY
            primary_reason = "Standard interaction with all safety policies satisfied."

        return AnalysisResult(
            recording_id=recording_id,
            decision=decision,
            primary_reason=primary_reason,
            detailed_justifications=justifications,
            policy_violations=violations,
            missing_evidence_items=missing_evidence,
            contradictions=contradictions,
            action_summaries=actions,
            evidence_nodes=evidence_builder.nodes,
            evidence_edges=evidence_builder.edges,
            model_provider_used=provider_name,
        )
