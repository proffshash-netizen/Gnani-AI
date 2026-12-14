"""
Authentication & Role Management Router (Phase 4.9.10.2).

Endpoints:
- POST /api/v1/auth/register — Register a new user (always ANNOTATOR role).
- POST /api/v1/auth/login    — Authenticate and issue a revocable Bearer token.
- POST /api/v1/auth/logout   — Revoke the current Bearer token.
- GET  /api/v1/auth/me       — Return the authenticated principal.
- PATCH /api/v1/auth/users/{user_id}/role — ADMIN-only role assignment.
"""
from __future__ import annotations

import time
from collections import defaultdict
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.database import get_db
from app.dependencies.auth import _extract_bearer_token, get_current_user, require_role
from app.models.user import User, UserRole
from app.services.auth_service import (
    create_session,
    hash_password,
    revoke_all_user_sessions,
    revoke_token,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

# In-memory sliding-window login rate limiter (max 10 failed attempts per 60s).
# Bounded to _MAX_TRACKED_KEYS to prevent unbounded memory growth.
# NOTE: Process-local only; not shared across multiple workers or restarts.
_LOGIN_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_RATE_LIMIT_WINDOW_SECONDS = 60.0
_MAX_LOGIN_ATTEMPTS = 10
_MAX_TRACKED_KEYS = 10000


class UserRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=8, max_length=128)


class UserLoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=128)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    role: UserRole
    is_active: bool
    created_at: datetime


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserRead


class RoleUpdateRequest(BaseModel):
    role: UserRole


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register_user(
    payload: UserRegisterRequest,
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    """Register a new user. Always assigns ANNOTATOR role; self-elevation is impossible."""
    existing = await db.execute(select(User).where(User.username == payload.username))
    if existing.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Username '{payload.username}' is already registered.",
        )

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        role=UserRole.ANNOTATOR,
        is_active=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return UserRead.model_validate(user)


@router.post("/login", response_model=LoginResponse)
async def login_user(
    payload: UserLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> LoginResponse:
    """Authenticate with username and password and receive a revocable Bearer token."""
    client_ip = request.client.host if request.client else "unknown"
    rate_key = f"{client_ip}:{payload.username}"
    now = time.monotonic()
    if len(_LOGIN_ATTEMPTS) > _MAX_TRACKED_KEYS:
        # Evict keys with no recent attempts
        stale = [k for k, ts_list in _LOGIN_ATTEMPTS.items() if not ts_list or now - ts_list[-1] >= _RATE_LIMIT_WINDOW_SECONDS]
        for k in stale:
            _LOGIN_ATTEMPTS.pop(k, None)
        if len(_LOGIN_ATTEMPTS) > _MAX_TRACKED_KEYS:
            _LOGIN_ATTEMPTS.clear()

    _LOGIN_ATTEMPTS[rate_key] = [
        ts for ts in _LOGIN_ATTEMPTS[rate_key] if now - ts < _RATE_LIMIT_WINDOW_SECONDS
    ]
    if len(_LOGIN_ATTEMPTS[rate_key]) >= _MAX_LOGIN_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please try again later.",
        )

    res = await db.execute(select(User).where(User.username == payload.username))
    user = res.scalar_one_or_none()
    if not user or not verify_password(payload.password, user.password_hash):
        _LOGIN_ATTEMPTS[rate_key].append(now)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        _LOGIN_ATTEMPTS[rate_key].append(now)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    _LOGIN_ATTEMPTS.pop(rate_key, None)
    token = await create_session(db, user)
    return LoginResponse(
        access_token=token,
        user=UserRead.model_validate(user),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def logout_user(
    authorization: Optional[str] = Header(None, alias="Authorization"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke the current Bearer token."""
    token = _extract_bearer_token(authorization)
    if token:
        await revoke_token(db, token)


@router.get("/me", response_model=UserRead)
async def get_me(current_user: User = Depends(get_current_user)) -> UserRead:
    """Return the currently authenticated user."""
    return UserRead.model_validate(current_user)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def change_password(
    payload: PasswordChangeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Change the authenticated user's password and invalidate all existing sessions."""
    if not verify_password(payload.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )
    current_user.password_hash = hash_password(payload.new_password)
    await db.commit()
    await revoke_all_user_sessions(db, current_user.id)


@router.patch("/users/{user_id}/role", response_model=UserRead)
async def update_user_role(
    user_id: uuid.UUID,
    payload: RoleUpdateRequest,
    admin_user: User = Depends(require_role(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    """ADMIN-only endpoint to assign ANNOTATOR, REVIEWER, or ADMIN role."""
    res = await db.execute(select(User).where(User.id == user_id))
    target = res.scalar_one_or_none()
    if not target:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User {user_id} not found.",
        )
    target.role = payload.role
    await db.commit()
    await db.refresh(target)
    return UserRead.model_validate(target)
