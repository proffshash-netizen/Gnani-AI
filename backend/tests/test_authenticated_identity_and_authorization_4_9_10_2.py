"""
Phase 4.9.10.2: Authenticated Annotator Identity, Reviewer Authorization & Role Enforcement Tests.
"""
from __future__ import annotations

import os
import uuid
import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from main import app
from app.config import settings
from app.database import get_db
from app.models.recording import Recording, RecordingStatus
from app.models.user import User, UserRole
from app.services.auth_service import create_session, hash_password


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
async def test_unauthenticated_requests_rejected_401(test_client, db_session, genuine_audio_path):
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

    assert (await test_client.get(f"/api/v1/recordings/{rec.id}/audio")).status_code == 401
    assert (await test_client.get(f"/api/v1/recordings/{rec.id}/annotations")).status_code == 401
    assert (await test_client.post(f"/api/v1/recordings/{rec.id}/annotations", json={"annotator_id": "x", "word_annotations": []})).status_code == 401
    assert (await test_client.get(f"/api/v1/recordings/{rec.id}/annotations/comparison")).status_code == 401


@pytest.mark.asyncio
async def test_register_login_logout_and_role_elevation_blocked(test_client, db_session):
    uname = f"ann_{uuid.uuid4().hex[:8]}"
    res_reg = await test_client.post("/api/v1/auth/register", json={"username": uname, "password": "StrongPassword123!"})
    assert res_reg.status_code == 201
    user_data = res_reg.json()
    assert user_data["role"] == "annotator"

    res_login = await test_client.post("/api/v1/auth/login", json={"username": uname, "password": "StrongPassword123!"})
    assert res_login.status_code == 200
    token = res_login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Annotator cannot elevate their own role
    res_elevate = await test_client.patch(
        f"/api/v1/auth/users/{user_data['id']}/role",
        json={"role": "admin"},
        headers=headers,
    )
    assert res_elevate.status_code == 403

    # Logout revokes token
    res_logout = await test_client.post("/api/v1/auth/logout", headers=headers)
    assert res_logout.status_code == 204
    assert (await test_client.get("/api/v1/auth/me", headers=headers)).status_code == 401

    # Cleanup
    await db_session.execute(delete(User).where(User.id == uuid.UUID(user_data["id"])))
    await db_session.commit()


@pytest.mark.asyncio
async def test_forged_identities_and_reviewer_role_enforced(test_client, db_session, genuine_audio_path):
    alice = User(id=uuid.uuid4(), username=f"alice_{uuid.uuid4().hex[:6]}", password_hash=hash_password("Pass1234!"), role=UserRole.ANNOTATOR)
    bob = User(id=uuid.uuid4(), username=f"bob_{uuid.uuid4().hex[:6]}", password_hash=hash_password("Pass1234!"), role=UserRole.ANNOTATOR)
    rev = User(id=uuid.uuid4(), username=f"rev_{uuid.uuid4().hex[:6]}", password_hash=hash_password("Pass1234!"), role=UserRole.REVIEWER)
    db_session.add_all([alice, bob, rev])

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

    alice_h = {"Authorization": f"Bearer {await create_session(db_session, alice)}"}
    bob_h = {"Authorization": f"Bearer {await create_session(db_session, bob)}"}
    rev_h = {"Authorization": f"Bearer {await create_session(db_session, rev)}"}

    # Forged annotator_id on create -> 403
    res_forge = await test_client.post(
        f"/api/v1/recordings/{rec.id}/annotations",
        json={"annotator_id": bob.username, "word_annotations": []},
        headers=alice_h,
    )
    assert res_forge.status_code == 403

    # Alice creates valid draft
    res_ok = await test_client.post(
        f"/api/v1/recordings/{rec.id}/annotations",
        json={
            "annotator_id": alice.username,
            "word_annotations": [{"token_index": 0, "word": "hi", "start_time_seconds": 0.1, "end_time_seconds": 0.3, "certainty": "verified"}],
        },
        headers=alice_h,
    )
    assert res_ok.status_code == 201
    anno_id = res_ok.json()["id"]

    # Bob cannot read Alice's draft
    assert (await test_client.get(f"/api/v1/recordings/{rec.id}/annotations/{anno_id}", headers=bob_h)).status_code == 403

    # Alice submits
    assert (await test_client.post(f"/api/v1/recordings/{rec.id}/annotations/{anno_id}/submit", headers=alice_h)).status_code == 200

    # Bob (ANNOTATOR role) cannot review -> 403
    assert (await test_client.post(
        f"/api/v1/recordings/{rec.id}/annotations/{anno_id}/review",
        json={"reviewer_id": bob.username, "action": "approved"},
        headers=bob_h,
    )).status_code == 403

    # Reviewer cannot forge reviewer_id -> 403
    assert (await test_client.post(
        f"/api/v1/recordings/{rec.id}/annotations/{anno_id}/review",
        json={"reviewer_id": bob.username, "action": "approved"},
        headers=rev_h,
    )).status_code == 403

    # Reviewer approves cleanly -> 200
    res_rev = await test_client.post(
        f"/api/v1/recordings/{rec.id}/annotations/{anno_id}/review",
        json={"reviewer_id": rev.username, "action": "approved"},
        headers=rev_h,
    )
    assert res_rev.status_code == 200
    assert res_rev.json()["status"] == "approved"
    assert res_rev.json()["reviewer_id"] == rev.username
