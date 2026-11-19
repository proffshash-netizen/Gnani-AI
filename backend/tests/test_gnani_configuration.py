import pytest
from app.config import Settings
from app.services.gnani.client import GnaniServiceDisabledError
from app.services.gnani.prisma import PrismaService
from app.services.gnani.timbre import TimbreService
from app.services.gnani.evon import EvonService


def test_gnani_services_disabled_by_default(monkeypatch):
    """Verify that all three Gnani AI services initialize as disabled by default."""
    from app.config import settings
    monkeypatch.setattr(settings, "gnani_prisma_enabled", False)
    monkeypatch.setattr(settings, "gnani_timbre_enabled", False)
    monkeypatch.setattr(settings, "gnani_evon_enabled", False)

    prisma = PrismaService()
    timbre = TimbreService()
    evon = EvonService()

    assert prisma.is_enabled is False
    assert timbre.is_enabled is False
    assert evon.is_enabled is False

    with pytest.raises(GnaniServiceDisabledError):
        prisma.check_readiness()

    with pytest.raises(GnaniServiceDisabledError):
        timbre.check_readiness()

    with pytest.raises(GnaniServiceDisabledError):
        evon.check_readiness()


def test_gnani_config_validation_enforces_keys_when_enabled():
    """
    Verify that pydantic-settings raises a ValidationError if a service
    is enabled without the necessary credentials or endpoints.
    """
    from pydantic import ValidationError

    # Enabling Prisma without API key must fail validation
    with pytest.raises(ValidationError) as excinfo:
        Settings(
            database_url="postgresql+asyncpg://u:p@localhost:5432/db",
            gnani_prisma_enabled=True,
            gnani_api_key="",
            gnani_api_base_url="",
        )
    assert "GNANI_PRISMA_ENABLED is true, but neither GNANI_PRISMA_API_KEY nor GNANI_API_KEY is configured" in str(excinfo.value)
