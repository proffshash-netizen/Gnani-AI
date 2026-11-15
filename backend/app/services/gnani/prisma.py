"""
Gnani Prisma v3.0 — Speech-to-Text Integration Service.

Priority 1 for LUGIA audio analysis.
Processes consented, verified audio recordings into raw transcripts.

Official Gnani / Vachana.ai API Contract:
- Base URL: https://api.vachana.ai (or custom deployment endpoint)
- REST Endpoint: POST /stt/v3
- Auth Header: X-API-Key-ID: <api_key>
- Payload: multipart/form-data with fields:
    - audio_file: file bytes
    - model: "prisma-v3.0"
    - language_code: e.g. "en-IN", "hi-IN", or "indic-auto"
    - format: "transcribe" | "verbatim" | "codemix" | "transliterate"
- Expected Success Response:
    {
        "success": true,
        "request_id": str,
        "transcript": str,
        "model": "prisma-v3.0",
        "detected_language_code": str,
        "processing_time": float,
        "end_to_end_latency": float
    }
- Error Handling:
    - 401 / 403: GnaniAuthenticationError (MISSING_API_KEY, INVALID_API_KEY, SCOPE_NOT_ALLOWED)
    - 429: GnaniRateLimitError (RATE_LIMITED)
    - 422: GnaniAPIError (validation failure)
    - 5xx / other: GnaniAPIError
    - Timeout: GnaniTimeoutError
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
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


class PrismaTranscriptionError(Exception):
    """Raised when transcription validation or processing fails."""


@dataclass
class PrismaTranscriptionResult:
    """
    Validated result from Gnani Prisma v3.0 STT API.
    Preserves transcript text, model metadata, detected language, and provider response.
    Explicitly indicates timestamp and diarization limitations.
    """
    transcript: str
    model: str
    request_id: Optional[str] = None
    detected_language_code: Optional[str] = None
    processing_time: Optional[float] = None
    has_timestamps: bool = False
    has_diarization: bool = False
    raw_response: Optional[dict[str, Any]] = None


class PrismaService(GnaniBaseClient):
    """
    Client for Gnani Prisma v3.0 Speech-to-Text service.
    Enforces service enablement checks and official Vachana REST API contract.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        language: Optional[str] = None,
    ) -> None:
        effective_key = api_key or settings.gnani_prisma_api_key or settings.gnani_api_key
        effective_url = base_url or settings.gnani_prisma_endpoint or settings.gnani_api_base_url
        super().__init__(api_key=effective_key, base_url=effective_url)
        self.model = model or settings.gnani_prisma_model
        self.language = language or settings.gnani_prisma_language

    @property
    def is_enabled(self) -> bool:
        """Returns True only if Prisma v3.0 is explicitly enabled in configuration."""
        return settings.gnani_prisma_enabled

    def check_readiness(self) -> None:
        """Verifies that Prisma v3.0 is enabled and has valid configuration."""
        if not self.is_enabled:
            raise GnaniServiceDisabledError(
                "Gnani Prisma v3.0 is disabled. Enable it by setting GNANI_PRISMA_ENABLED=true in backend/.env."
            )
        if not self._api_key:
            raise GnaniConfigurationError("Prisma API key is missing from backend/.env.")
        if not self._base_url:
            raise GnaniConfigurationError("Prisma base URL / endpoint is missing from backend/.env.")

    async def transcribe(
        self,
        audio_path: str,
        mime_type: str = "audio/wav",
        language_code: Optional[str] = None,
        output_format: str = "transcribe",
    ) -> PrismaTranscriptionResult:
        """
        Executes genuine Prisma v3.0 transcription request against official Gnani API.

        Parameters
        ----------
        audio_path : str
            Absolute local path to verified audio recording.
        mime_type : str
            Verified MIME type (e.g. 'audio/wav', 'audio/mpeg').
        language_code : Optional[str]
            BCP-47 code or 'indic-auto'. Defaults to configured language (e.g. 'en-IN').
        output_format : str
            One of 'transcribe', 'verbatim', 'codemix', 'transliterate'.

        Returns
        -------
        PrismaTranscriptionResult
            Validated transcription object containing raw text and metadata.
        """
        self.check_readiness()

        path = Path(audio_path)
        if not path.is_file():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")

        lang = language_code or self.language or "en-IN"
        target_model = self.model or "prisma-v3.0"

        # Determine target endpoint path (relative to base_url)
        # Official endpoint: POST /stt/v3
        endpoint_url = "/stt/v3"

        headers = self.get_auth_headers()

        try:
            with open(path, "rb") as f:
                file_bytes = f.read()

            files = {
                "audio_file": (path.name, file_bytes, mime_type),
            }
            data = {
                "model": target_model,
                "language_code": lang,
                "format": output_format,
            }

            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(connect=10.0, read=120.0, write=60.0, pool=5.0),
            ) as client:
                response = await client.post(
                    endpoint_url,
                    headers=headers,
                    data=data,
                    files=files,
                )

        except httpx.TimeoutException as exc:
            logger.error("Timeout connecting to Gnani Prisma API at %s: %s", self._base_url, exc)
            raise GnaniTimeoutError(f"Gnani Prisma request timed out: {exc}") from exc
        except httpx.RequestError as exc:
            logger.error("Network error communicating with Gnani Prisma API: %s", exc)
            raise GnaniAPIError(f"Network error contacting Gnani Prisma: {exc}") from exc

        # ── Handle HTTP Status Codes & Error Responses ────────────────────────
        if response.status_code in (401, 403):
            detail = self._extract_error_detail(response)
            logger.warning("Gnani Prisma authentication failed (HTTP %s): %s", response.status_code, detail)
            raise GnaniAuthenticationError(f"Gnani Prisma authentication failed ({response.status_code}): {detail}")

        if response.status_code == 429:
            detail = self._extract_error_detail(response)
            logger.warning("Gnani Prisma rate limit reached (HTTP 429): %s", detail)
            raise GnaniRateLimitError(f"Gnani Prisma rate limit exceeded: {detail}")

        if response.status_code >= 400:
            detail = self._extract_error_detail(response)
            logger.error("Gnani Prisma API returned error (HTTP %s): %s", response.status_code, detail)
            raise GnaniAPIError(
                f"Gnani Prisma API error ({response.status_code}): {detail}",
                status_code=response.status_code,
                response_body=response.text,
            )

        # ── Parse and Validate JSON Payload ──────────────────────────────────
        try:
            payload = response.json()
        except Exception as exc:
            raise PrismaTranscriptionError(f"Malformed JSON in Gnani Prisma response: {exc}") from exc

        if not isinstance(payload, dict):
            raise PrismaTranscriptionError("Prisma response must be a JSON object.")

        # If envelope with success=false
        if payload.get("success") is False:
            err_info = payload.get("error", {})
            err_msg = err_info.get("message", "Unknown error in Prisma envelope")
            raise GnaniAPIError(f"Prisma returned failure envelope: {err_msg}", response_body=payload)

        # Transcript text validation
        transcript_text = payload.get("transcript")
        if transcript_text is None:
            # Check fallback field names
            transcript_text = payload.get("text") or payload.get("result")

        if transcript_text is None or not isinstance(transcript_text, str):
            raise PrismaTranscriptionError(
                f"Invalid or missing 'transcript' field in Prisma response payload: keys={list(payload.keys())}"
            )

        # Synchronous REST endpoint /stt/v3 does not provide speaker diarization or word timestamps
        # Document limitation explicitly per requirements
        return PrismaTranscriptionResult(
            transcript=transcript_text.strip(),
            model=payload.get("model", target_model),
            request_id=payload.get("request_id"),
            detected_language_code=payload.get("detected_language_code"),
            processing_time=payload.get("processing_time"),
            has_timestamps=False,
            has_diarization=False,
            raw_response=payload,
        )

    def _extract_error_detail(self, response: httpx.Response) -> str:
        """Safely extracts human-readable error messages from standard Gnani error structures."""
        try:
            body = response.json()
            if isinstance(body, dict):
                # Standard error envelope: {"error": {"message": ...}}
                if "error" in body and isinstance(body["error"], dict):
                    return body["error"].get("message", str(body["error"]))
                # Detail envelope: {"detail": {"message": ...}} or {"detail": [...]}
                if "detail" in body:
                    detail = body["detail"]
                    if isinstance(detail, dict):
                        return detail.get("message", str(detail))
                    return str(detail)
                return str(body)
        except Exception:
            pass
        return response.text[:200]
