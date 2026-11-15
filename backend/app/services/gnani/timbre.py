"""
Gnani Timbre v3.0 — Text-to-Speech Integration Service.

Initially disabled by default. Kept modular and optional.
Does not block or alter the core voice-to-action trust assessment pipeline.

Official Gnani / Vachana.ai API Contract:
- Base URL: https://api.vachana.ai
- REST Endpoint: POST /api/v1/tts/inference
- Auth Header: X-API-Key-ID: <api_key>
- Content-Type: application/json
- Payload:
    {
        "text": str,
        "voice": str,            # e.g. "Nalini", "default"
        "model": "timbre-v3.0",  # or "timbre-v2.5"
        "language": "hi-IN"      # e.g. "en-IN", "hi-IN", "ta-IN", etc.
    }
- Streaming (SSE) Endpoint: POST /api/v1/tts/sse
- WebSocket Endpoint: WSS /api/v1/tts
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

from app.config import settings
from app.services.gnani.client import (
    GnaniAPIError,
    GnaniAuthenticationError,
    GnaniBaseClient,
    GnaniConfigurationError,
    GnaniRateLimitError,
    GnaniServiceDisabledError,
    GnaniTimeoutError,
)

logger = logging.getLogger(__name__)


class TimbreService(GnaniBaseClient):
    """
    Client for Gnani Timbre v3.0 Text-to-Speech service.
    Remains disabled by default; strictly decoupled from safety analysis.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        voice: Optional[str] = None,
    ) -> None:
        effective_key = api_key or settings.gnani_timbre_api_key or settings.gnani_api_key
        effective_url = base_url or settings.gnani_timbre_endpoint or settings.gnani_api_base_url
        super().__init__(api_key=effective_key, base_url=effective_url)
        self.model = model or settings.gnani_timbre_model
        self.voice = voice or settings.gnani_timbre_voice

    @property
    def is_enabled(self) -> bool:
        """Returns True only if Timbre v3.0 is enabled in configuration."""
        return settings.gnani_timbre_enabled

    def check_readiness(self) -> None:
        """Verifies that Timbre v3.0 is enabled and configured."""
        if not self.is_enabled:
            raise GnaniServiceDisabledError(
                "Gnani Timbre v3.0 is disabled. Set GNANI_TIMBRE_ENABLED=true in backend/.env to activate."
            )
        if not self._api_key:
            raise GnaniConfigurationError("Timbre API key is missing from backend/.env.")
        if not self._base_url:
            raise GnaniConfigurationError("Timbre base URL / endpoint is missing from backend/.env.")

    async def synthesize_speech(
        self,
        text: str,
        language: str = "en-IN",
        voice: Optional[str] = None,
    ) -> bytes:
        """
        Synthesize audio speech from text using official Timbre REST endpoint.
        Guarded: Will not send text or make network requests while disabled.
        """
        self.check_readiness()

        if not text or not text.strip():
            raise ValueError("Text for synthesis must not be empty.")

        endpoint_url = "/api/v1/tts/inference"
        headers = self.get_auth_headers()
        headers["Content-Type"] = "application/json"

        payload = {
            "text": text,
            "voice": voice or self.voice or "default",
            "model": self.model or "timbre-v3.0",
            "language": language,
        }

        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=5.0),
            ) as client:
                response = await client.post(endpoint_url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise GnaniTimeoutError(f"Gnani Timbre request timed out: {exc}") from exc
        except httpx.RequestError as exc:
            raise GnaniAPIError(f"Network error contacting Gnani Timbre: {exc}") from exc

        if response.status_code in (401, 403):
            raise GnaniAuthenticationError(f"Gnani Timbre authentication failed: {response.text[:200]}")
        if response.status_code == 429:
            raise GnaniRateLimitError(f"Gnani Timbre rate limit exceeded: {response.text[:200]}")
        if response.status_code >= 400:
            raise GnaniAPIError(f"Gnani Timbre returned HTTP {response.status_code}: {response.text[:200]}")

        return response.content
