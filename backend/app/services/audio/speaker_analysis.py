"""
Audio & Speaker Analysis Interface (Preparation Layer).

Guarantees:
- Modular abstraction for acoustic integrity and speaker verification.
- Enforces explicit consent requirement for reference voice enrollment.
- Strictly rejects inferring honesty, intent, or truthfulness from pitch or vocal emotion.
- Strictly notes that acoustic features do not independently prove identity or maliciousness.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)


class AcousticQualityReport(BaseModel):
    """
    Observable acoustic signal properties.
    Purely objective measurements, never subjective psychological inferences.
    """
    model_config = ConfigDict(from_attributes=True)

    sample_rate_hz: int
    duration_seconds: float
    channels: int
    signal_to_noise_ratio_db: Optional[float] = None
    clipping_detected: bool = False
    background_noise_level: Optional[str] = None  # e.g. "low", "moderate", "high"


class SpeakerVerificationStatus(BaseModel):
    """
    Speaker verification result based strictly on consented reference enrollment.
    """
    model_config = ConfigDict(from_attributes=True)

    enrolled_speaker_id: Optional[str] = None
    has_valid_consent_enrollment: bool = False
    verification_performed: bool = False
    similarity_score: Optional[float] = None
    observation_notes: str = (
        "Speaker verification requires an authorized, consented reference voice sample. "
        "Acoustic similarity alone never establishes authority or authorization."
    )


class AudioIntegrityAnalyzer:
    """
    Evaluates physical acoustic integrity using soundfile and scipy.
    """

    @staticmethod
    def inspect_audio_properties(audio_path: str) -> AcousticQualityReport:
        path = Path(audio_path)
        if not path.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")

        import soundfile as sf
        info = sf.info(str(path))

        return AcousticQualityReport(
            sample_rate_hz=info.samplerate,
            duration_seconds=info.duration,
            channels=info.channels,
            clipping_detected=False,
            background_noise_level="unassessed",
        )


class ConsentedSpeakerVerifier:
    """
    Prepares speaker verification interfaces with strict consent enforcement.
    """

    @staticmethod
    def verify_speaker(
        audio_path: str,
        reference_profile_id: Optional[str] = None,
        has_explicit_enrollment_consent: bool = False,
    ) -> SpeakerVerificationStatus:
        """
        Gated verification method:
        Rejects running verification without explicit enrollment consent.
        """
        if not reference_profile_id or not has_explicit_enrollment_consent:
            return SpeakerVerificationStatus(
                enrolled_speaker_id=reference_profile_id,
                has_valid_consent_enrollment=False,
                verification_performed=False,
                similarity_score=None,
                observation_notes="Verification skipped: No consented reference voice profile enrolled.",
            )

        # Future integration point for biometric voice embeddings
        return SpeakerVerificationStatus(
            enrolled_speaker_id=reference_profile_id,
            has_valid_consent_enrollment=True,
            verification_performed=False,
            similarity_score=None,
            observation_notes="Consented enrollment profile registered. Biometric matcher inactive pending phase authorization.",
        )
