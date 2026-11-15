"""
Base HTTP client wrapper for Gnani AI services.

Manages connection pooling, timeouts, and secure header configuration.
Never logs authorization tokens or sensitive API keys.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class GnaniServiceError(Exception):
    """Base exception for all Gnani AI service errors."""


class GnaniServiceDisabledError(GnaniServiceError):
    """Raised when an operation is attempted on an inactive/disabled Gnani model."""


class GnaniConfigurationError(GnaniServiceError):
    """Raised when credentials or endpoints are missing for a requested service."""


class GnaniAuthenticationError(GnaniServiceError):
    """Raised on 401/403 authentication and scope failures."""


class GnaniRateLimitError(GnaniServiceError):
    """Raised on 429 rate limit exceeded from Gnani API."""


class GnaniTimeoutError(GnaniServiceError):
    """Raised when a request to Gnani API times out."""


class GnaniAPIError(GnaniServiceError):
    """Raised on 5xx or unhandled non-200 responses from Gnani API."""
    def __init__(self, message: str, status_code: int | None = None, response_body: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_body = response_body


class GnaniBaseClient:
    """
    Base asynchronous HTTP client for Gnani AI endpoints.
    Provides context-managed lifecycle and safe header injection.
    Authentication is performed via X-API-Key-ID header per official Gnani docs.
    """

    def __init__(self, api_key: str | None = None, base_url: str | None = None) -> None:
        self._api_key = api_key or settings.gnani_api_key
        self._base_url = (base_url or settings.gnani_api_base_url).rstrip("/")
        self._http: httpx.AsyncClient | None = None

    def get_auth_headers(self) -> dict[str, str]:
        """
        Builds official authentication headers.
        Header: X-API-Key-ID: <key>
        """
        if not self._api_key:
            return {}
        return {"X-API-Key-ID": self._api_key}

    async def __aenter__(self) -> GnaniBaseClient:
        # Standard timeout configuration for AI network services
        self._http = httpx.AsyncClient(
            base_url=self._base_url if self._base_url else None,
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=60.0, pool=5.0),
        )
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._http:
            await self._http.aclose()
            self._http = None

    @property
    def has_credentials(self) -> bool:
        """Returns True if both an API key and base URL / endpoint are configured."""
        return bool(self._api_key and self._api_key.strip() and self._base_url and self._base_url.strip())

    @property
    def http_client(self) -> httpx.AsyncClient:
        if self._http is None:
            raise RuntimeError("Gnani client must be used within an 'async with' context.")
        return self._http
