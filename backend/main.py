"""
LUGIA Backend — FastAPI application entry point.

All functional endpoints are versioned under /api/v1/.
Local audio files are stored securely and NOT served publicly.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routers import annotations, auth, health, recordings


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup actions
    yield
    # Shutdown actions


app = FastAPI(
    title="LUGIA API",
    description="Personal Voice-to-Action Safety Assistant — Backend Service",
    version="0.1.0",
    lifespan=lifespan,
)

# ── CORS ──────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Versioned Routers (/api/v1) ───────────────────────────────────────────────
app.include_router(health.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(recordings.router, prefix="/api/v1")
app.include_router(annotations.router, prefix="/api/v1")

# Convenience root health check
@app.get("/health", include_in_schema=False)
async def root_health():
    return {"status": "ok", "environment": settings.app_env, "version": "v1"}
