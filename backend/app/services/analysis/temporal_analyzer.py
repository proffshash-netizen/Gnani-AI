"""
Temporal & Conversational Sequence Analyzer.

Analyzes the progression of conversation events over time:
- Escalation of pressure / urgency across turns.
- Shift in requested actions or amounts.
- Mutually contradictory statements made at different stages.
- Omissions and missing context.

All findings are documented as observable sequence evidence, NOT as proof of malice.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Set, Tuple

from app.services.analysis.schemas import (
    ConversationEvent,
    RequestedAction,
    UrgencyIndicator,
)


class TemporalAnalyzer:
    """
    Evaluates chronological order, shifts in claims, and escalating pressure patterns.
    """

    @staticmethod
    def analyze_event_sequence(
        events: List[ConversationEvent],
        actions: List[RequestedAction],
        urgency_markers: List[UrgencyIndicator],
    ) -> Tuple[List[str], List[str]]:
        """
        Analyzes sequence patterns.
        Returns:
            contradictions: List of temporal contradictions identified.
            escalations: List of chronological pressure escalations observed.
        """
        contradictions: List[str] = []
        escalations: List[str] = []

        if not events:
            return contradictions, escalations

        # 1. Sort chronological turns
        sorted_events = sorted(events, key=lambda e: e.turn_index)

        # 2. Check for shifting identity claims PER SPEAKER
        # Two different speakers claiming different orgs is NOT a contradiction.
        # Contradiction occurs when the SAME speaker shifts their claimed organisation.
        speaker_org_claims: Dict[str, Set[str]] = defaultdict(set)
        for ev in sorted_events:
            if ev.event_type == "identity_claim" and ev.summary:
                spk = ev.speaker_id or "unknown_speaker"
                speaker_org_claims[spk].add(ev.summary.strip().lower())

        for spk, orgs in speaker_org_claims.items():
            if len(orgs) > 1:
                contradictions.append(
                    f"Speaker '{spk}' identity claims varied over time across statements: {', '.join(sorted(orgs))}"
                )

        # 3. Detect urgency progression and escalations
        # Distinguish initial urgency statements from actual escalation over time.
        # An escalation occurs when pressure increases, tone shifts to punitive/legal threats,
        # or when pressure is introduced after an initially calm exchange.
        urgency_events = [ev for ev in sorted_events if "urgency" in ev.event_type.lower() or "pressure" in ev.event_type.lower()]
        if len(urgency_events) > 1:
            first_urgency = urgency_events[0]
            for subsequent in urgency_events[1:]:
                escalations.append(
                    f"Conversational pressure/urgency escalated from turn {first_urgency.turn_index} to turn {subsequent.turn_index} ('{subsequent.summary}')"
                )
        elif len(urgency_events) == 1:
            ev = urgency_events[0]
            if ev.turn_index > 0:
                # Urgent pressure introduced later in the conversation after non-urgent opening turns
                escalations.append(
                    f"Conversational pressure/urgency was introduced at turn {ev.turn_index} ('{ev.summary}') after non-urgent interaction."
                )

        # 4. Check for isolation pressure (asking not to consult family or bank)
        if UrgencyIndicator.ISOLATION_REQUEST in urgency_markers:
            escalations.append(
                "Request was accompanied by explicit instruction to isolate the user from third-party verification."
            )

        # 5. Check for shifting action requests (e.g., amount increases or destination changes)
        speaker_actions: Dict[str, List[RequestedAction]] = defaultdict(list)
        for act in actions:
            spk = act.speaker_id or "unknown_speaker"
            speaker_actions[spk].append(act)

        for spk, acts in speaker_actions.items():
            if len(acts) > 1:
                financial_amounts = [a.financial_amount for a in acts if a.financial_amount is not None]
                if len(financial_amounts) > 1 and len(set(financial_amounts)) > 1:
                    escalations.append(
                        f"Speaker '{spk}' changed requested financial amount across turns from "
                        f"{financial_amounts[0]} to {financial_amounts[-1]}."
                    )

        return contradictions, escalations
