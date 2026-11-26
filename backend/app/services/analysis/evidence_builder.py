"""
Evidence Graph Builder.

Constructs an explicit directed trace linking:
Recording -> Transcript -> Speaker Turns -> Extracted Claims -> Requested Actions ->
Conversation Events -> Policies Triggered -> Decision Outcome.

Uses NetworkX internally to ensure full traversability, graph integrity, and cycle-free traceability.
Enforces strict reference validation: every link must connect existing nodes, and policies
must link to the specific actions or claims that triggered them.
"""
from __future__ import annotations

import uuid
from typing import Any, List, Optional

import networkx as nx

from app.services.analysis.schemas import (
    ClaimedIdentity,
    DecisionCategory,
    EvidenceEdge,
    EvidenceNode,
    EvidenceType,
    IndependentVerificationRecord,
    PolicyViolation,
    RequestedAction,
)


class EvidenceBuilder:
    """
    Builds and validates an end-to-end evidence trace for safety decisions.
    """

    def __init__(self, recording_id: uuid.UUID) -> None:
        self.recording_id = recording_id
        self.graph = nx.DiGraph()
        self.nodes: List[EvidenceNode] = []
        self.edges: List[EvidenceEdge] = []
        self._node_map: dict[str, EvidenceNode] = {}

        # Root node: Consented audio recording
        self.root_node_id = self.add_node(
            evidence_type=EvidenceType.AUDIO_RECORDING,
            reference_id=str(recording_id),
            description="Consented audio recording submitted to LUGIA.",
        )

    def add_node(
        self,
        evidence_type: EvidenceType,
        reference_id: str,
        description: str,
        confidence_or_strength: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        """Adds an evidence node to the graph and returns its unique node_id."""
        node = EvidenceNode(
            evidence_type=evidence_type,
            reference_id=reference_id,
            description=description,
            confidence_or_strength=confidence_or_strength,
            metadata=metadata or {},
        )
        self.nodes.append(node)
        self._node_map[node.node_id] = node
        self.graph.add_node(
            node.node_id,
            evidence_type=node.evidence_type.value,
            description=node.description,
            reference_id=node.reference_id,
        )
        return node.node_id

    def link(self, source_id: str, target_id: str, relationship: str) -> None:
        """
        Creates a directed causal or evidentiary link between two nodes.
        Raises ValueError if either node is not in the graph.
        """
        if source_id not in self._node_map:
            raise ValueError(f"Evidence source node '{source_id}' does not exist in graph.")
        if target_id not in self._node_map:
            raise ValueError(f"Evidence target node '{target_id}' does not exist in graph.")

        edge = EvidenceEdge(
            source_node_id=source_id,
            target_node_id=target_id,
            relationship=relationship,
        )
        self.edges.append(edge)
        self.graph.add_edge(source_id, target_id, relationship=relationship)

    def link_transcript_evidence(self, transcript_text: str) -> str:
        """Registers the transcript segment under the root audio recording."""
        transcript_node_id = self.add_node(
            evidence_type=EvidenceType.TRANSCRIPT_SEGMENT,
            reference_id=str(self.recording_id),
            description="Verified speech transcript segment derived from recording.",
            metadata={"character_count": len(transcript_text)},
        )
        self.link(self.root_node_id, transcript_node_id, "transcribed_from")
        return transcript_node_id

    def link_claim_evidence(
        self,
        claim: ClaimedIdentity,
        parent_node_id: Optional[str] = None,
    ) -> str:
        """Registers a claimed identity under its parent transcript or turn node."""
        parent = parent_node_id or self.root_node_id
        claim_node_id = self.add_node(
            evidence_type=EvidenceType.EXTRACTED_CLAIM,
            reference_id=claim.speaker_id or "claimed_identity",
            description=f"Claimed identity: {claim.claimed_role or 'Speaker'} at {claim.claimed_organization or 'Unknown Org'}",
            metadata={
                "claimed_name": claim.claimed_name,
                "claimed_organization": claim.claimed_organization,
                "claimed_role": claim.claimed_role,
                "verification_status": claim.verification_status.value,
            },
        )
        self.link(parent, claim_node_id, "asserts_identity_claim")
        return claim_node_id

    def link_action_evidence(
        self,
        action: RequestedAction,
        parent_node_id: Optional[str] = None,
    ) -> str:
        """Registers a structured action node in the evidence trace."""
        parent = parent_node_id or self.root_node_id
        action_node_id = self.add_node(
            evidence_type=EvidenceType.REQUESTED_ACTION,
            reference_id=action.action_type.value,
            description=f"Requested action: {action.description}",
            metadata={
                "action_type": action.action_type.value,
                "amount": str(action.financial_amount) if action.financial_amount is not None else None,
                "is_irreversible": action.is_irreversible,
                "verification_status": action.verification_status.value,
            },
        )
        self.link(parent, action_node_id, "contains_action_request")
        return action_node_id

    def link_grounded_claim(
        self,
        claim: Any,
        parent_node_id: Optional[str] = None,
    ) -> str:
        """Registers an evidence-grounded claim node anchored to transcript quotes and attribution."""
        parent = parent_node_id or self.root_node_id
        attribution_str = getattr(claim, "attribution", None)
        if hasattr(attribution_str, "value"):
            attribution_str = attribution_str.value
        elif attribution_str is None:
            attribution_str = "unspecified"

        claim_node_id = self.add_node(
            evidence_type=EvidenceType.GROUNDED_EVIDENCE,
            reference_id=claim.category,
            description=f"[{claim.category.upper()}] ({attribution_str}) {claim.extracted_value}",
            metadata={
                "category": claim.category,
                "quote": claim.supporting_transcript_excerpt,
                "attribution": attribution_str,
                "source": claim.evidence_source,
                "is_explicit": claim.is_explicit,
                "status": claim.confidence_or_status,
                "notes": claim.notes,
            },
        )
        self.link(parent, claim_node_id, f"supported_by_{attribution_str}")
        return claim_node_id

    def link_verification_record(
        self,
        verification: IndependentVerificationRecord,
        target_claim_or_action_node_id: str,
    ) -> str:
        """
        Registers an independent verification record node and links it
        to the target claim or action node.
        """
        verification_node_id = self.add_node(
            evidence_type=EvidenceType.VERIFICATION_RESULT,
            reference_id=verification.verification_id,
            description=(
                f"Independent verification ({verification.verification_status.value}) via "
                f"'{verification.verification_source}' for: {verification.verified_subject_or_claim}"
            ),
            metadata={
                "source": verification.verification_source,
                "status": verification.verification_status.value,
                "timestamp": verification.verification_timestamp.isoformat(),
                "notes": verification.notes,
            },
        )
        self.link(verification_node_id, target_claim_or_action_node_id, "independently_verifies")
        verification.supporting_evidence_node_id = verification_node_id
        return verification_node_id

    def link_diarization_evidence(self, diarization: Any, parent_node_id: Optional[str] = None) -> str:
        """Registers acoustic speaker diarization provenance in the evidence graph."""
        parent = parent_node_id or self.root_node_id
        provider_name = getattr(diarization, "provider", "diarization")
        model_name = getattr(diarization, "model", "model")
        status_val = getattr(getattr(diarization, "status", None), "value", str(getattr(diarization, "status", "unknown")))
        speaker_count = getattr(diarization, "speaker_count", None)

        diar_node_id = self.add_node(
            evidence_type=EvidenceType.AUDIO_RECORDING,
            reference_id=f"diarization_{provider_name}",
            description=f"Acoustic speaker diarization ({provider_name}/{model_name}, status: {status_val}, clusters: {speaker_count or 'unknown'})",
            metadata={
                "provider": provider_name,
                "model": model_name,
                "status": status_val,
                "speaker_count": speaker_count,
            },
        )
        self.link(parent, diar_node_id, "diarized_as")
        return diar_node_id

    def link_alignment_evidence(self, alignment: Any, transcript_node_id: str, diarization_node_id: Optional[str] = None) -> str:
        """Registers transcript-to-speaker alignment in the evidence graph with trust gate metadata (Phase 4.9.7)."""
        provider_name = getattr(alignment, "provider", "alignment")
        model_name = getattr(alignment, "model", "model")
        status_val = getattr(getattr(alignment, "status", None), "value", str(getattr(alignment, "status", "unknown")))
        coverage = getattr(alignment, "coverage_ratio", None)
        classification = getattr(getattr(alignment, "classification", None), "value", str(getattr(alignment, "classification", "diagnostic_alignment")))
        correspondence = getattr(getattr(alignment, "correspondence", None), "value", str(getattr(alignment, "correspondence", "not_assessed")))
        provenance = getattr(getattr(alignment, "transcript_provenance", None), "value", str(getattr(alignment, "transcript_provenance", "unknown")))

        align_node_id = self.add_node(
            evidence_type=EvidenceType.TRANSCRIPT_SEGMENT,
            reference_id=f"alignment_{provider_name}",
            description=f"Transcript-to-speaker alignment ({provider_name}/{model_name}, status: {status_val}, trust: {classification}, correspondence: {correspondence}, coverage: {coverage if coverage is not None else 'unknown'})",
            metadata={
                "provider": provider_name,
                "model": model_name,
                "status": status_val,
                "coverage_ratio": coverage,
                "classification": classification,
                "correspondence": correspondence,
                "transcript_provenance": provenance,
                "word_boundary_accuracy_assessed": False,
            },
        )
        self.link(transcript_node_id, align_node_id, "aligned_to")
        if diarization_node_id:
            self.link(diarization_node_id, align_node_id, "associated_with")
        return align_node_id

    def link_policy_violation(self, policy: PolicyViolation, action_or_claim_node_id: str) -> str:
        """Links a triggered policy violation to the originating action or claim node."""
        policy_node_id = self.add_node(
            evidence_type=EvidenceType.SAFETY_POLICY,
            reference_id=policy.policy_id,
            description=f"Policy violation: {policy.policy_name} ({policy.severity}) - {policy.explanation}",
            metadata={"severity": policy.severity},
        )
        self.link(action_or_claim_node_id, policy_node_id, "violates_policy")
        return policy_node_id

    def validate_graph_integrity(self) -> bool:
        """
        Validates graph connectivity and integrity:
        - All nodes are reachable from the root recording node.
        - Graph contains no cycles.
        """
        if not nx.is_directed_acyclic_graph(self.graph):
            return False

        for node in self.nodes:
            if node.node_id != self.root_node_id:
                # In our directed graph, verification nodes point TO action/claim nodes,
                # or action/claim nodes point FROM parent. Check weak connectivity or reachability.
                if not nx.has_path(self.graph, self.root_node_id, node.node_id) and not nx.has_path(self.graph.to_undirected(), self.root_node_id, node.node_id):
                    return False
        return True

    def get_traceable_path_to_root(self, target_node_id: str) -> List[str]:
        """Returns the evidentiary path from the root recording to the specified node."""
        if target_node_id in self._node_map and nx.has_path(self.graph, self.root_node_id, target_node_id):
            return list(nx.shortest_path(self.graph, self.root_node_id, target_node_id))
        return [target_node_id]
