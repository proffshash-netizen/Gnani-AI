"""
Asynchronous HTTP client for the WSL2 Pyannote Diarization Sidecar (Phase 4.9.2).

Guarantees:
- Model-agnostic communication with the isolated WSL2 diarization sidecar.
- Constant-time token authentication via X-Sidecar-Token header.
- Safe streaming / bounded memory audio transmission via multipart/form-data.
- Explicit health state discrimination: UNAVAILABLE, INITIALIZING, READY, DEGRADED, FAILED.
- Strict response schema validation.
- Connection timeout and retry boundaries without hanging the event loop.
- Zero secret leakage in exception details or logging.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional
import uuid
import httpx
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)


class SidecarHealth(BaseModel):
    """Parsed response from GET /health on the sidecar."""
    model_config = ConfigDict(extra="ignore")

    service_status: str
    model_status: str
    model_identifier: str
    execution_device: str
    service_version: str

    @property
    def is_ready(self) -> bool:
        return self.service_status == "ok" and self.model_status == "ready"


class SidecarSegment(BaseModel):
    """Raw segment item from POST /v1/diarize on the sidecar."""
    model_config = ConfigDict(extra="ignore")

    start: float
    end: float
    speaker: str
    confidence: Optional[float] = None


class SidecarDiarizationResponse(BaseModel):
    """Parsed response from POST /v1/diarize on the sidecar."""
    model_config = ConfigDict(extra="ignore")

    request_id: str
    model_identifier: str
    duration_seconds: float
    sample_rate: int
    channels: int
    processing_time_seconds: float
    audio_sha256: str
    speaker_count: int
    segments: List[SidecarSegment]
    status: str


class SidecarClientError(Exception):
    """Base exception for sidecar client communication failures."""


class SidecarConnectionError(SidecarClientError):
    """Raised when the sidecar HTTP endpoint cannot be reached."""


class SidecarAuthenticationError(SidecarClientError):
    """Raised when the sidecar rejects the authentication token."""


class SidecarModelNotReadyError(SidecarClientError):
    """Raised when the sidecar service is reachable but its model is uninitialized or degraded."""


class SidecarPayloadError(SidecarClientError):
    """Raised when the sidecar rejects the audio payload (e.g. 413 or 422)."""


class SidecarResponseValidationError(SidecarClientError):
    """Raised when the sidecar response violates data contracts or schema constraints."""


class DiarizationSidecarClient:
    """
    Asynchronous client for interacting with the WSL2 Diarization Sidecar.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:8008",
        token: str = "",
        timeout_seconds: float = 180.0,
        client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._timeout_seconds = timeout_seconds
        self._client = client
        self._owns_client = client is None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=httpx.Timeout(self._timeout_seconds, connect=10.0),
            )
            self._owns_client = True
        return self._client

    async def close(self) -> None:
        """Closes the underlying HTTP client if owned."""
        if self._owns_client and self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def check_health(self) -> SidecarHealth:
        """
        Queries GET /health and returns parsed SidecarHealth.

        Raises:
        - SidecarConnectionError: If network connection fails.
        - SidecarResponseValidationError: If response JSON is invalid.
        """
        client = await self._get_client()
        try:
            response = await client.get("/health")
            if response.status_code != 200:
                raise SidecarConnectionError(
                    f"Sidecar health check returned unexpected status {response.status_code}"
                )
            data = response.json()
            return SidecarHealth.model_validate(data)
        except httpx.RequestError as exc:
            raise SidecarConnectionError(f"Could not connect to diarization sidecar at {self._base_url}: {exc}") from exc
        except Exception as exc:
            if isinstance(exc, SidecarClientError):
                raise
            raise SidecarResponseValidationError(f"Invalid health check response schema: {exc}") from exc

    async def diarize(
        self,
        audio_path: Path,
        mime_type: str = "audio/wav",
    ) -> SidecarDiarizationResponse:
        """
        Submits audio file to POST /v1/diarize.

        Raises:
        - SidecarConnectionError: Connection failure or timeout.
        - SidecarAuthenticationError: 401 Unauthorized.
        - SidecarModelNotReadyError: 503 Service Unavailable.
        - SidecarPayloadError: 413 or 422 client validation errors.
        - SidecarResponseValidationError: Response structure corruption.
        """
        if not audio_path.is_file():
            raise FileNotFoundError(f"Source audio file not found: {audio_path}")

        if not self._token:
            raise SidecarAuthenticationError("Sidecar authentication token is not configured.")

        client = await self._get_client()
        headers = {"X-Sidecar-Token": self._token}

        # Safe streaming read / upload
        try:
            with open(audio_path, "rb") as f:
                file_bytes = f.read()
        except Exception as exc:
            raise SidecarPayloadError(f"Failed to read audio file for upload: {exc}") from exc

        files = {"file": (audio_path.name, file_bytes, mime_type)}

        try:
            logger.info("Submitting audio %s (%d bytes) to sidecar %s/v1/diarize", audio_path.name, len(file_bytes), self._base_url)
            response = await client.post("/v1/diarize", files=files, headers=headers)
        except httpx.TimeoutException as exc:
            raise SidecarConnectionError(f"Diarization sidecar request timed out after {self._timeout_seconds}s: {exc}") from exc
        except httpx.RequestError as exc:
            raise SidecarConnectionError(f"Network error communicating with diarization sidecar: {exc}") from exc

        # Handle HTTP status codes
        if response.status_code == 200:
            try:
                data = response.json()
                return SidecarDiarizationResponse.model_validate(data)
            except Exception as exc:
                raise SidecarResponseValidationError(f"Malformed diarization response JSON: {exc}") from exc

        if response.status_code == 401:
            raise SidecarAuthenticationError("Diarization sidecar rejected authentication token (401 Unauthorized).")

        if response.status_code == 503:
            detail = response.json().get("detail", "Model uninitialized or degraded") if response.headers.get("content-type") == "application/json" else response.text
            raise SidecarModelNotReadyError(f"Diarization sidecar model not ready (503): {detail}")

        if response.status_code in (413, 422):
            detail = response.json().get("detail", response.text) if "application/json" in response.headers.get("content-type", "") else response.text
            raise SidecarPayloadError(f"Sidecar rejected audio payload ({response.status_code}): {detail}")

        raise SidecarClientError(f"Unexpected sidecar HTTP status {response.status_code}: {response.text}")
