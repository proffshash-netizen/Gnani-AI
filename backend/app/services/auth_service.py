"""
Authentication & Session Service (Phase 4.9.10.2).

Uses Python's standard-library scrypt for password hashing and
database-backed SHA-256 hashed opaque bearer tokens for revocable sessions.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.models.user import User, UserRole, UserSession


SESSION_TTL_HOURS = 24


def hash_password(password: str) -> str:
    """Hash a plaintext password using scrypt with a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt$16384$8$1${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash."""
    try:
        scheme, n_s, r_s, p_s, salt_hex, hash_hex = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    """Hash an opaque bearer token using SHA-256 for database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


async def create_session(db: AsyncSession, user: User) -> str:
    """Create a new revocable session for the user and return the raw bearer token."""
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_token(raw_token)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)
    session = UserSession(
        user_id=user.id,
        token_hash=token_hash,
        expires_at=expires_at,
    )
    db.add(session)
    await db.commit()
    return raw_token


async def get_user_by_token(db: AsyncSession, raw_token: str) -> Optional[User]:
    """Validate a raw bearer token and return the active User if valid, else None."""
    if not raw_token:
        return None
    token_hash = hash_token(raw_token)
    stmt = select(UserSession).where(UserSession.token_hash == token_hash)
    res = await db.execute(stmt)
    session = res.scalar_one_or_none()
    if not session:
        return None
    if session.revoked_at is not None:
        return None
    now = datetime.now(timezone.utc)
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        return None
    if not session.user or not session.user.is_active:
        return None
    return session.user


async def revoke_token(db: AsyncSession, raw_token: str) -> bool:
    """Revoke a session token."""
    token_hash = hash_token(raw_token)
    stmt = select(UserSession).where(UserSession.token_hash == token_hash)
    res = await db.execute(stmt)
    session = res.scalar_one_or_none()
    if not session:
        return False
    session.revoked_at = datetime.now(timezone.utc)
    await db.commit()
    return True


async def revoke_all_user_sessions(db: AsyncSession, user_id: object) -> int:
    """Revoke all active sessions for a user (e.g., on password change)."""
    now = datetime.now(timezone.utc)
    stmt = select(UserSession).where(
        UserSession.user_id == user_id,
        UserSession.revoked_at.is_(None),
    )
    res = await db.execute(stmt)
    sessions = res.scalars().all()
    for s in sessions:
        s.revoked_at = now
    await db.commit()
    return len(sessions)
