"""
Consent ORM model.

Stores explicit, audited consent records associated with a voice recording.
Compatible with MySQL 8.0:
- CHAR(36) UUIDs
- JSON column type (supported natively in MySQL 8.0)
- Foreign keys with ON DELETE CASCADE
- Explicit server-generated UTC timestamps for audit integrity.
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.database import Base
from app.models.recording import MySQLUUID


class ParticipantConsentStatus(str, enum.Enum):
    """
    Status of consent from recorded participants.
    Strictly preserves the distinction between self-reported uploader attestation
    and independently verified consent.
    """
    SOLE_SPEAKER = "sole_speaker"                         # Uploader is sole recorded speaker
    PARTICIPANT_ATTESTED = "participant_attested"         # Self-reported by uploader; NOT independently verified
    INDEPENDENTLY_VERIFIED = "independently_verified"     # Verified through independent documentation/signed proof
    PENDING_CONSENT = "pending"                           # Pending participant consent
    EXEMPT_OR_OTHER = "other"                             # Specialized or unverified basis


# Only clearly established consent statuses are authorized to proceed to analysis pipelines.
PROCESSING_ELIGIBLE_CONSENT_STATUSES: frozenset[ParticipantConsentStatus] = frozenset({
    ParticipantConsentStatus.SOLE_SPEAKER,
    ParticipantConsentStatus.INDEPENDENTLY_VERIFIED,
    ParticipantConsentStatus.PARTICIPANT_ATTESTED,
})


class Consent(Base):
    __tablename__ = "consents"

    id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(), primary_key=True, default=uuid.uuid4
    )
    recording_id: Mapped[uuid.UUID] = mapped_column(
        MySQLUUID(),
        ForeignKey("recordings.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )

    # Uploader's own attestation
    uploader_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )

    # Participant consent tracking
    participant_consent_status: Mapped[ParticipantConsentStatus] = mapped_column(
        Enum(
            ParticipantConsentStatus,
            name="participant_consent_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=ParticipantConsentStatus.PARTICIPANT_ATTESTED,
    )

    # Server-generated UTC timestamp when consent is officially registered
    consent_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )

    purpose: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="Personal Voice-to-Action Safety Analysis",
    )
    consent_statement: Mapped[Text] = mapped_column(
        Text,
        nullable=False,
        default="The uploader declares that all recorded participants have consented to recording and analysis.",
    )
    consenting_party: Mapped[str | None] = mapped_column(String(255), nullable=True)
    additional_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # Back-reference to Recording
    recording: Mapped["Recording"] = relationship(  # noqa: F821
        "Recording", back_populates="consent", passive_deletes=True
    )

    @property
    def is_eligible_for_analysis(self) -> bool:
        """
        True only when uploader confirmed AND participant status is processing eligible.
        """
        return (
            self.uploader_confirmed
            and self.participant_consent_status in PROCESSING_ELIGIBLE_CONSENT_STATUSES
        )

    def __repr__(self) -> str:
        return (
            f"<Consent id={self.id} recording_id={self.recording_id} "
            f"uploader_confirmed={self.uploader_confirmed} "
            f"status={self.participant_consent_status}>"
        )
