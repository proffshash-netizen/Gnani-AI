"""
Application configuration for LUGIA.

All settings are loaded from environment variables (or backend/.env).
Validates configuration integrity for all three Gnani AI services:
1. Gnani Prisma v3.0 (STT)
2. Gnani Timbre v3.0 (TTS)
3. Gnani Evon v3.3 (Reasoning)

No credentials are hard-coded or logged.
"""
from __future__ import annotations

from pathlib import Path
from typing import List

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Directory anchors for secure credential loading
BACKEND_DIR = Path(__file__).resolve().parent.parent
API_KEY_AREA_ENV = BACKEND_DIR / "api_key_area" / "gnani_credentials.env"
BACKEND_ENV = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(
            API_KEY_AREA_ENV,  # Dedicated credential area: backend/api_key_area/gnani_credentials.env
            BACKEND_ENV,       # Primary backend environment: backend/.env
            ".env",            # Fallback current directory .env
        ),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Database ──────────────────────────────────────────────────────────────
    database_url: str

    # ── Application ───────────────────────────────────────────────────────────
    app_env: str = "development"

    # ── File storage ─────────────────────────────────────────────────────────
    upload_dir: str = "./uploads"

    # ── CORS ─────────────────────────────────────────────────────────────────
    cors_origins: List[str] = ["http://localhost:5173"]

    # ── Gnani Core Credentials ───────────────────────────────────────────────
    gnani_api_key: str = ""
    gnani_api_base_url: str = ""

    # ── Gnani Service Toggles (from api_key_area/gnani_credentials.env) ────────
    gnani_stt_enabled: bool = False
    gnani_tts_enabled: bool = False

    # ── Gnani Prisma v3.0 (Speech-to-Text) ───────────────────────────────────
    gnani_prisma_enabled: bool = False
    gnani_prisma_model: str = "prisma-v3.0"
    gnani_prisma_language: str = "en-IN"
    gnani_prisma_api_key: str = ""
    gnani_prisma_endpoint: str = ""

    # ── Gnani Timbre v3.0 (Text-to-Speech) ───────────────────────────────────
    gnani_timbre_enabled: bool = False
    gnani_timbre_model: str = "timbre-v3.0"
    gnani_timbre_voice: str = "default"
    gnani_timbre_api_key: str = ""
    gnani_timbre_endpoint: str = ""

    # ── Gnani Evon v3.3 (Reasoning) ───────────────────────────────────────────
    gnani_evon_enabled: bool = False
    gnani_evon_model: str = "evon-v3.3"
    gnani_evon_api_key: str = ""
    gnani_evon_endpoint: str = ""

    # ── WSL2 Diarization Sidecar (Phase 4.9.2) ───────────────────────────────
    diarization_sidecar_enabled: bool = True
    diarization_sidecar_url: str = "http://localhost:8008"
    diarization_sidecar_token: str = ""
    diarization_sidecar_timeout_seconds: float = 180.0

    # ── Safe database URL representation (no credentials in repr) ────────────
    @property
    def safe_database_url(self) -> str:
        """Returns database URL with password masked for safe logging/inspection."""
        import re
        return re.sub(r"://([^:]+):([^@]+)@", r"://\1:***@", self.database_url)

    # ── Database URL validator ────────────────────────────────────────────────
    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("DATABASE_URL must not be empty.")
        # Ensure URL uses a supported async driver
        if not (v.startswith("mysql+aiomysql://") or v.startswith("mysql+pymysql://") or v.startswith("postgresql+asyncpg://") or v.startswith("sqlite+aiosqlite://")):
            raise ValueError(
                "DATABASE_URL must specify a supported async driver, e.g. "
                "'mysql+aiomysql://USER:PASSWORD@HOST:PORT/DB?charset=utf8mb4'."
            )
        return v

    # ── CORS Origins validator ────────────────────────────────────────────────
    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: object) -> List[str]:
        if isinstance(v, str):
            import json
            v = v.strip()
            if v.startswith("["):
                try:
                    parsed = json.loads(v)
                    if isinstance(parsed, list):
                        return [str(item).strip() for item in parsed if str(item).strip()]
                except json.JSONDecodeError:
                    pass
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        if isinstance(v, list):
            return [str(item).strip() for item in v if str(item).strip()]
        return ["http://localhost:5173"]

    # ── Gnani Configuration Validators ────────────────────────────────────────
    @model_validator(mode="after")
    def validate_gnani_configuration(self) -> Settings:
        """
        Ensures that if any Gnani service is enabled, its required credentials
        are provided either service-specifically or via global fallbacks.
        Synchronizes gnani_stt_enabled and gnani_tts_enabled flags from api_key_area.
        """
        # Synchronize STT toggle from api_key_area template
        if self.gnani_stt_enabled and not self.gnani_prisma_enabled:
            self.gnani_prisma_enabled = True

        # Synchronize TTS toggle from api_key_area template
        if self.gnani_tts_enabled and not self.gnani_timbre_enabled:
            self.gnani_timbre_enabled = True

        # Default base URL to official Vachana platform if key is configured but endpoint is unset
        if (self.gnani_prisma_enabled or self.gnani_timbre_enabled) and not self.gnani_api_base_url:
            self.gnani_api_base_url = "https://api.vachana.ai"

        # Validate Prisma
        if self.gnani_prisma_enabled:
            effective_key = self.gnani_prisma_api_key or self.gnani_api_key
            effective_url = self.gnani_prisma_endpoint or self.gnani_api_base_url
            if not effective_key:
                raise ValueError("GNANI_PRISMA_ENABLED is true, but neither GNANI_PRISMA_API_KEY nor GNANI_API_KEY is configured.")
            if not effective_url:
                raise ValueError("GNANI_PRISMA_ENABLED is true, but neither GNANI_PRISMA_ENDPOINT nor GNANI_API_BASE_URL is configured.")

        # Validate Timbre
        if self.gnani_timbre_enabled:
            effective_key = self.gnani_timbre_api_key or self.gnani_api_key
            effective_url = self.gnani_timbre_endpoint or self.gnani_api_base_url
            if not effective_key:
                raise ValueError("GNANI_TIMBRE_ENABLED is true, but neither GNANI_TIMBRE_API_KEY nor GNANI_API_KEY is configured.")
            if not effective_url:
                raise ValueError("GNANI_TIMBRE_ENABLED is true, but neither GNANI_TIMBRE_ENDPOINT nor GNANI_API_BASE_URL is configured.")

        # Validate Evon
        if self.gnani_evon_enabled:
            effective_key = self.gnani_evon_api_key or self.gnani_api_key
            effective_url = self.gnani_evon_endpoint or self.gnani_api_base_url
            if not effective_key:
                raise ValueError("GNANI_EVON_ENABLED is true, but neither GNANI_EVON_API_KEY nor GNANI_API_KEY is configured.")
            if not effective_url:
                raise ValueError("GNANI_EVON_ENABLED is true, but neither GNANI_EVON_ENDPOINT nor GNANI_API_BASE_URL is configured.")

        return self


settings = Settings()
