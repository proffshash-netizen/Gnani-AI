"""
Phase 4.9.10.3: Authentication Security Audit, Session Protection & RBAC Verification Tests.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from main import app
from app.config import settings
from app.database import get_db
from app.models.recording import Recording, RecordingStatus
from app.models.user import User, UserRole, UserSession
from app.services.auth_service import create_session, hash_password, hash_token


@pytest.fixture
def genuine_audio_path():
    path = os.path.abspath("backend/tests/fixtures/lugia_two_speaker_test_16k.wav")
    assert os.path.isfile(path)
    return path


@pytest.fixture
async def db_session():
    engine = create_async_engine(settings.database_url, echo=False)
    async_session = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    created_recordings: list[uuid.UUID] = []
    created_users: list[uuid.UUID] = []

    async with async_session() as session:
        orig_add = session.add

        def tracked_add(instance):
            if isinstance(instance, Recording):
                created_recordings.append(instance.id)
            elif isinstance(instance, User):
                created_users.append(instance.id)
            orig_add(instance)

        session.add = tracked_add
        yield session

        if created_recordings:
            await session.execute(delete(Recording).where(Recording.id.in_(created_recordings)))
        if created_users:
            await session.execute(delete(User).where(User.id.in_(created_users)))
        await session.commit()
    await engine.dispose()


@pytest.fixture
async def test_client(db_session):
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_public_registration_rejects_forged_roles(test_client):
    res_admin = await test_client.post(
        "/api/v1/auth/register",
        json={"username": f"u_{uuid.uuid4().hex[:6]}", "password": "StrongPassword123!", "role": "admin"},
    )
    assert res_admin.status_code == 422

    res_rev = await test_client.post(
        "/api/v1/auth/register",
        json={"username": f"u_{uuid.uuid4().hex[:6]}", "password": "StrongPassword123!", "role": "reviewer"},
    )
    assert res_rev.status_code == 422


@pytest.mark.asyncio
async def test_session_hash_storage_expiry_revocation_and_deactivation(test_client, db_session):
    u = User(
        id=uuid.uuid4(),
        username=f"sess_{uuid.uuid4().hex[:6]}",
        password_hash=hash_password("StrongPass123!"),
        role=UserRole.ANNOTATOR,
        is_active=True,
    )
    db_session.add(u)
    await db_session.commit()

    raw_token = await create_session(db_session, u)
    expected_hash = hash_token(raw_token)

    # Verify only hash is stored
    res = await db_session.execute(select(UserSession).where(UserSession.user_id == u.id))
    sess = res.scalar_one()
    assert sess.token_hash == expected_hash
    assert sess.token_hash != raw_token

    # Valid token works
    assert (await test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {raw_token}"})).status_code == 200

    # User deactivation invalidates active session
    u.is_active = False
    await db_session.commit()
    assert (await test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {raw_token}"})).status_code == 401

    # Reactivate, then test expiration
    u.is_active = True
    sess.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    await db_session.commit()
    assert (await test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {raw_token}"})).status_code == 401

    # Restore expiry, test logout revocation
    sess.expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    await db_session.commit()
    assert (await test_client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {raw_token}"})).status_code == 204
    assert (await test_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {raw_token}"})).status_code == 401


@pytest.mark.asyncio
async def test_login_rate_limiting_and_generic_error(test_client, db_session):
    uname = f"ratelim_{uuid.uuid4().hex[:6]}"
    u = User(id=uuid.uuid4(), username=uname, password_hash=hash_password("CorrectPass123!"), role=UserRole.ANNOTATOR)
    db_session.add(u)
    await db_session.commit()

    for _ in range(10):
        r = await test_client.post("/api/v1/auth/login", json={"username": uname, "password": "WrongPassword!"})
        assert r.status_code == 401
        assert r.json()["detail"] == "Invalid username or password."

    # 11th attempt triggers 429
    r_429 = await test_client.post("/api/v1/auth/login", json={"username": uname, "password": "WrongPassword!"})
    assert r_429.status_code == 429


@pytest.mark.asyncio
async def test_query_string_token_rejected_on_audio_header_accepted(test_client, db_session, genuine_audio_path):
    u = User(id=uuid.uuid4(), username=f"aud_{uuid.uuid4().hex[:6]}", password_hash=hash_password("Pass1234!"), role=UserRole.ANNOTATOR)
    db_session.add(u)
    rec = Recording(
        id=uuid.uuid4(),
        original_filename="test.wav",
        stored_path=genuine_audio_path,
        mime_type="audio/wav",
        file_size_bytes=os.path.getsize(genuine_audio_path),
        consent_given=True,
        status=RecordingStatus.TRANSCRIBED,
    )
    db_session.add(rec)
    await db_session.commit()

    token = await create_session(db_session, u)

    # Query-string token must be rejected (401)
    res_qs = await test_client.get(f"/api/v1/recordings/{rec.id}/audio?token={token}")
    assert res_qs.status_code == 401

    # Authorization: Bearer header must succeed (200)
    res_hdr = await test_client.get(f"/api/v1/recordings/{rec.id}/audio", headers={"Authorization": f"Bearer {token}"})
    assert res_hdr.status_code == 200
    assert "no-store" in res_hdr.headers.get("cache-control", "")
