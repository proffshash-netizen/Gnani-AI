from pathlib import Path
import uuid
import pytest
from httpx import AsyncClient

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.mark.asyncio
async def test_upload_rejected_without_uploader_confirmation(async_client: AsyncClient):
    valid_wav = (FIXTURES_DIR / "valid_sample.wav").read_bytes()
    files = {"file": ("test.wav", valid_wav, "audio/wav")}
    data = {
        "uploader_confirmed": "false",
        "participant_consent_status": "participant_attested",
    }
    response = await async_client.post("/api/v1/recordings/upload", files=files, data=data)
    assert response.status_code == 400
    assert "uploader_confirmed must be true" in response.json()["detail"]


@pytest.mark.asyncio
async def test_upload_rejected_on_spoofed_file(async_client: AsyncClient):
    files = {"file": ("malicious.wav", b"MZ\x90\x00not_audio", "audio/wav")}
    data = {
        "uploader_confirmed": "true",
        "participant_consent_status": "participant_attested",
    }
    response = await async_client.post("/api/v1/recordings/upload", files=files, data=data)
    assert response.status_code == 422
    assert "Audio validation failed" in response.json()["detail"]


@pytest.mark.asyncio
async def test_pending_consent_ineligible_for_analysis(async_client: AsyncClient, tmp_path, monkeypatch):
    """
    Verify that an upload with pending participant consent is stored for audit
    but explicitly flagged as ineligible for analysis pipelines.
    """
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path))

    from app.database import get_db
    class MockDb:
        def add(self, entity):
            if not getattr(entity, "id", None):
                entity.id = uuid.uuid4()
        async def flush(self):
            pass
        async def commit(self):
            pass
        async def refresh(self, entity):
            if not getattr(entity, "id", None):
                entity.id = uuid.uuid4()
        async def rollback(self):
            pass

    async def override_db():
        yield MockDb()

    from main import app
    app.dependency_overrides[get_db] = override_db

    try:
        valid_wav = (FIXTURES_DIR / "valid_sample.wav").read_bytes()
        files = {"file": ("test.wav", valid_wav, "audio/wav")}
        data = {
            "uploader_confirmed": "true",
            "participant_consent_status": "pending",
        }
        response = await async_client.post("/api/v1/recordings/upload", files=files, data=data)
        assert response.status_code == 201
        res_data = response.json()
        assert res_data["is_eligible_for_analysis"] is False
        assert "not proceed" in res_data["message"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_attested_consent_eligible_and_distinguished(async_client: AsyncClient, tmp_path, monkeypatch):
    """
    Verify that uploader-attested consent is recognized as attested, not independently verified.
    """
    monkeypatch.setattr("app.config.settings.upload_dir", str(tmp_path))

    from app.database import get_db
    class MockDb:
        def add(self, entity):
            if not getattr(entity, "id", None):
                entity.id = uuid.uuid4()
        async def flush(self):
            pass
        async def commit(self):
            pass
        async def refresh(self, entity):
            if not getattr(entity, "id", None):
                entity.id = uuid.uuid4()
        async def rollback(self):
            pass

    async def override_db():
        yield MockDb()

    from main import app
    app.dependency_overrides[get_db] = override_db

    try:
        valid_wav = (FIXTURES_DIR / "valid_sample.wav").read_bytes()
        files = {"file": ("test.wav", valid_wav, "audio/wav")}
        data = {
            "uploader_confirmed": "true",
            "participant_consent_status": "participant_attested",
        }
        response = await async_client.post("/api/v1/recordings/upload", files=files, data=data)
        assert response.status_code == 201
        res_data = response.json()
        assert res_data["participant_consent_status"] == "participant_attested"
        assert res_data["is_eligible_for_analysis"] is True
    finally:
        app.dependency_overrides.clear()
