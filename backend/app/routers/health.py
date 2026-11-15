"""
Health-check router.

GET /health — returns service status and environment name.
This endpoint intentionally avoids exercising the database so it remains
available even before credentials are configured.
"""
from fastapi import APIRouter
from pydantic import BaseModel

from app.config import settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str
    environment: str


@router.get("/health", response_model=HealthResponse, summary="Service health check")
async def health_check() -> HealthResponse:
    """
    Returns HTTP 200 with service status.
    Does **not** probe the database — use a dedicated readiness endpoint for that
    when PostgreSQL credentials are configured.
    """
    return HealthResponse(status="ok", environment=settings.app_env)

