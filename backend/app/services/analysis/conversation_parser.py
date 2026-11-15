"""
Conversation Parser & Semantic Understanding Interface.

Defines the contract for model-based contextual analysis.
Guarantees:
- Model-independent provider interface.
- Accepts complete transcript, speaker turns, timestamps, and conversation context.
- Produces validated structured findings (claims, actions, identities, events, contradictions, missing context).
- DOES NOT use keyword lists or regex matching for semantic understanding.
- Rejects pretending that semantic analysis is complete when no language model is connected.
- Explicitly distinguishes UNAVAILABLE, FAILED, INCOMPLETE, and COMPLETED assessments.
"""
from __future__ import annotations

import abc
from typing import Any, List, Optional

from app.services.analysis.schemas import (
    AssessmentStatus,
    ConversationEvent,
    ConversationUnderstanding,
    RequestedAction,
    SpeakerTurn,
)


class SemanticAnalysisProvider(abc.ABC):
    """
    Abstract model-independent interface for language models (such as Gnani Evon v3.3)
    to perform deep, contextual semantic analysis.
    """

    @property
    @abc.abstractmethod
    def provider_name(self) -> str:
        """Identifier of the semantic provider."""
        pass

    @abc.abstractmethod
    async def extract_conversation_understanding(
        self,
        transcript_text: str,
        speaker_turns: Optional[List[SpeakerTurn]] = None,
        context_metadata: Optional[dict[str, Any]] = None,
    ) -> ConversationUnderstanding:
        """
        Contextually interprets meaning, statements, identity claims,
        requested actions, urgency escalation, and contradictions.
        """
        pass


class UnavailableSemanticProvider(SemanticAnalysisProvider):
    """
    Default provider when no language model credentials/services are active.
    Explicitly reports unavailability rather than fabricating synthetic semantic results.
    """

    def __init__(self, provider_id: str = "unavailable") -> None:
        self._provider_name = provider_id

    @property
    def provider_name(self) -> str:
        return self._provider_name

    async def extract_conversation_understanding(
        self,
        transcript_text: str,
        speaker_turns: Optional[List[SpeakerTurn]] = None,
        context_metadata: Optional[dict[str, Any]] = None,
    ) -> ConversationUnderstanding:
        # Returns structured object explicitly noting that automated semantic extraction is unconfigured
        return ConversationUnderstanding(
            speaker_identities_claimed=[],
            verified_identities=[],
            requested_actions=[],
            urgency_indicators=[],
            detected_contradictions=[],
            missing_critical_context=["Semantic model provider is not configured or operational."],
            observable_events=[],
            assessment_status=AssessmentStatus.UNAVAILABLE,
            is_assessment_complete=False,
        )


class FailedSemanticProvider(SemanticAnalysisProvider):
    """
    Provider state representing an operational provider that encountered an unrecoverable failure.
    """

    def __init__(self, provider_id: str = "failed-provider", error_detail: str = "Inference execution error") -> None:
        self._provider_name = provider_id
        self._error_detail = error_detail

    @property
    def provider_name(self) -> str:
        return self._provider_name

    async def extract_conversation_understanding(
        self,
        transcript_text: str,
        speaker_turns: Optional[List[SpeakerTurn]] = None,
        context_metadata: Optional[dict[str, Any]] = None,
    ) -> ConversationUnderstanding:
        return ConversationUnderstanding(
            speaker_identities_claimed=[],
            verified_identities=[],
            requested_actions=[],
            urgency_indicators=[],
            detected_contradictions=[],
            missing_critical_context=[f"Semantic extraction failed: {self._error_detail}"],
            observable_events=[],
            assessment_status=AssessmentStatus.FAILED,
            is_assessment_complete=False,
        )
