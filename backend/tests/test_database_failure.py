from pathlib import Path
import pytest
from httpx import AsyncClient

from app.database import get_db

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class SimulatedDatabaseError(Exception):
    pass


@pytest.mark.asyncio
async def test_file_cleanup_when_database_fails(async_client: AsyncClient, monkeypatch, tmp_path):
    """
    Test that if database transaction fails after audio is written to disk,
    the stored audio file is cleaned up and deleted immediately to prevent orphaned storage.
    """
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path))

    # Mock database session commit to simulate an unexpected DB failure
    async def mock_failing_db():
        class MockSession:
            def add(self, *args, **kwargs):
                pass
            async def flush(self):
                pass
            async def commit(self):
                raise SimulatedDatabaseError("Simulated DB connection drop")
            async def rollback(self):
                pass
            async def refresh(self, *args, **kwargs):
                pass
        yield MockSession()

    from main import app
    app.dependency_overrides[get_db] = mock_failing_db

    valid_wav = (FIXTURES_DIR / "valid_sample.wav").read_bytes()
    files = {"file": ("test.wav", valid_wav, "audio/wav")}
    data = {
        "uploader_confirmed": "true",
        "participant_consent_status": "participant_attested",
    }

    try:
        # httpx AsyncClient with ASGITransport raises unhandled server exceptions to the caller
        with pytest.raises(SimulatedDatabaseError):
            await async_client.post("/api/v1/recordings/upload", files=files, data=data)

        # CRITICAL VERIFICATION: No leftover file must remain in storage directory
        stored_files = list(tmp_path.glob("*"))
        assert len(stored_files) == 0, f"Expected 0 files, found orphaned files: {stored_files}"
    finally:
        app.dependency_overrides.clear()
