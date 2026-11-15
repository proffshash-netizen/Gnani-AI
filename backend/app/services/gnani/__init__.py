"""
Gnani AI Service Architecture.

Exports modular services for the three Gnani models:
1. Prisma (PrismaService) — Speech-to-Text (Priority 1)
2. Timbre (TimbreService) — Text-to-Speech (Initially Disabled)
3. Evon (EvonService) — Reasoning Engine (Initially Disabled)

All services use lazy activation and verify feature flags before any operation.
"""
from app.services.gnani.client import GnaniBaseClient
from app.services.gnani.prisma import PrismaService
from app.services.gnani.timbre import TimbreService
from app.services.gnani.evon import EvonService

__all__ = [
    "GnaniBaseClient",
    "PrismaService",
    "TimbreService",
    "EvonService",
]
