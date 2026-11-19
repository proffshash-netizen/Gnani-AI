"""
Gnani Evon v3.3 — Reasoning Model Integration Interface.

Initially disabled by default. Kept modular and unactivated until
official Evon reasoning API contracts and credentials are confirmed.

CRITICAL SAFETY RULES:
1. No speculative or hallucinated API endpoints are invoked.
2. Evon output must conform strictly to the validated ConversationUnderstanding schema.
3. Model-generated claims or speaker self-attestations must NEVER be treated
   as independently verified facts.
4. If disabled or unconfigured, orchestrator explicitly falls back to
   UnavailableSemanticProvider, producing INSUFFICIENT_EVIDENCE.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, List, Optional

from app.config import settings
from app.services.gnani.client import (
    GnaniBaseClient,
    GnaniConfigurationError,
    GnaniServiceDisabledError,
)

if TYPE_CHECKING:
    from app.services.analysis.schemas import ConversationUnderstanding, SpeakerTurn

logger = logging.getLogger(__name__)


class EvonService(GnaniBaseClient):
    """
    Client interface for Gnani Evon v3.3 Indic Reasoning Model.
    Remains disabled by default.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        effective_key = api_key or settings.gnani_evon_api_key
        effective_url = base_url or settings.gnani_evon_endpoint or settings.gnani_api_base_url
        # Pass explicit api_key or empty string to avoid falling back to general gnani_api_key
        super().__init__(api_key=effective_key if effective_key else " ", base_url=effective_url)
        if not effective_key:
            self._api_key = ""
        self.model = model or settings.gnani_evon_model

    @property
    def is_enabled(self) -> bool:
        """Returns True only if Evon v3.3 is enabled in configuration."""
        return settings.gnani_evon_enabled

    def check_readiness(self) -> None:
        """Verifies that Evon v3.3 is enabled and configured."""
        if not self.is_enabled:
            raise GnaniServiceDisabledError(
                "Gnani Evon v3.3 is disabled. Set GNANI_EVON_ENABLED=true in backend/.env to activate."
            )
        if not self._api_key:
            raise GnaniConfigurationError("Evon API key is missing from backend/.env.")
        if not self._base_url:
            raise GnaniConfigurationError("Evon base URL / endpoint is missing from backend/.env.")

    async def analyze_reasoning(
        self,
        transcript_text: str,
        speaker_turns: Optional[List[SpeakerTurn]] = None,
        context_metadata: Optional[dict[str, Any]] = None,
    ) -> ConversationUnderstanding:
        """
        Submits conversational events and claims to Evon v3.3 for structured safety reasoning.
        Enforces schema validation on output.
        Guarded: Will not make speculative network calls while Evon endpoint docs are unconfirmed.
        """
        self.check_readiness()

        # NOTE: Evon v3.3 REST/LLM completion specifications are pending official documentation.
        # Do not invent endpoint format or synthetic outputs.
        raise NotImplementedError(
            "Evon v3.3 reasoning endpoint specifications are pending official documentation review. "
            "No speculative or hallucinated API calls are made."
        )
