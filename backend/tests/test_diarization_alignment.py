"""
Diarization, Transcript Alignment & Attribution Integrity Tests (Phase 4.8).

Tests:
1. Provider interface contract for DiarizationProvider and UnavailableDiarizationProvider.
2. Diarization schema validation: valid segment timestamps, invalid bounds rejected.
3. Pyannote provider feasibility check: reports UNAVAILABLE when dependencies or token are absent.
4. Transcript alignment schema validation: start < end, AlignedToken constraints.
5. Unavailable alignment provider returns UNALIGNED tokens with coverage 0.0.
6. Segment intersection alignment:
   - 0 diarization segments -> status UNALIGNED.
   - 1 homogeneous speaker -> status PARTIALLY_ALIGNED with turn synthesized.
   - Multiple competing speakers without acoustic timestamps -> status AMBIGUOUS (never guesses turns).
7. Speaker Attribution Integrity Engine:
   - Rejects attributing actions to specific speakers when alignment is AMBIGUOUS.
   - Rejects direct speaker instruction claims when transcript is UNALIGNED.
   - Allows narrator-reported third-party statement.
8. Evidence graph integration: registers diarization and alignment nodes with provenance edges.
9. Orchestrator accepts optional diarization and alignment results and builds valid graph.
"""
from __future__ import annotations

from pathlib import Path
import uuid
import pytest

from app.models.consent import ParticipantConsentStatus
from app.services.alignment.integrity import SpeakerAttributionIntegrityEngine
from app.services.alignment.provider import (
    SegmentIntersectionAlignmentProvider,
    UnavailableAlignmentProvider,
)
from app.services.alignment.schemas import AlignedToken, AlignmentResult, AlignmentStatus
from app.services.analysis.evidence_builder import EvidenceBuilder
from app.services.analysis.orchestrator import AnalysisOrchestrator
from app.services.analysis.schemas import (
    ActionType,
    DecisionCategory,
    EvidenceAttribution,
    EvidenceType,
    GroundedClaim,
    RequestedAction,
)
from app.services.diarization.provider import UnavailableDiarizationProvider
from app.services.diarization.pyannote_provider import PyannoteDiarizationProvider
from app.services.diarization.schemas import (
    DiarizationResult,
    DiarizationSegment,
    DiarizationStatus,
    SpeakerAttributionStatus,
)


# ── 1. Diarization Schemas & Validation ───────────────────────────────────────

def test_diarization_segment_valid_bounds():
    rec_id = uuid.uuid4()
    seg = DiarizationSegment(
        recording_id=rec_id,
        speaker_id="SPEAKER_00",
        start_time_seconds=1.5,
        end_time_seconds=4.2,
        duration_seconds=2.7,
        attribution_status=SpeakerAttributionStatus.CONFIRMED_LOCAL_SPEAKER,
    )
    assert seg.duration_seconds == 2.7
    assert seg.speaker_id == "SPEAKER_00"


def test_diarization_segment_rejects_negative_or_inverted_bounds():
    rec_id = uuid.uuid4()
    with pytest.raises(ValueError, match="Invalid temporal bounds"):
        DiarizationSegment(
            recording_id=rec_id,
            speaker_id="SPEAKER_00",
            start_time_seconds=5.0,
            end_time_seconds=2.0,  # Invalid: end < start
            duration_seconds=3.0,
        )


# ── 2. Diarization Provider Feasibility & Unavailability ──────────────────────

@pytest.mark.asyncio
async def test_unavailable_diarization_provider_contract():
    rec_id = uuid.uuid4()
    provider = UnavailableDiarizationProvider(reason="Testing unconfigured provider")
    assert not provider.is_operational

    result = await provider.diarize(recording_id=rec_id, audio_path=Path("dummy.wav"))
    assert result.status == DiarizationStatus.UNAVAILABLE
    assert result.speaker_count is None
    assert len(result.segments) == 0
    assert "Testing unconfigured provider" in result.error_detail


@pytest.mark.asyncio
async def test_pyannote_provider_safely_reports_unavailable_without_token():
    rec_id = uuid.uuid4()
    provider = PyannoteDiarizationProvider(hf_token=None)
    # Regardless of whether torch/pyannote is in the env, missing token makes it unoperational
    assert not provider.is_operational

    result = await provider.diarize(recording_id=rec_id, audio_path=Path("dummy.wav"))
    assert result.status == DiarizationStatus.UNAVAILABLE
    assert "token" in result.error_detail.lower() or "not installed" in result.error_detail.lower()


# ── 3. Transcript Alignment Schemas & Validation ──────────────────────────────

def test_aligned_token_bounds_validation():
    with pytest.raises(ValueError, match="invalid time bounds"):
        AlignedToken(
            token="payment",
            normalized_token="payment",
            start_time_seconds=10.0,
            end_time_seconds=5.0,  # Invalid
        )


@pytest.mark.asyncio
async def test_unavailable_alignment_provider_marks_all_tokens_unaligned():
    rec_id = uuid.uuid4()
    provider = UnavailableAlignmentProvider()
    diar_result = DiarizationResult(
        recording_id=rec_id,
        provider="dummy",
        model="none",
        status=DiarizationStatus.UNAVAILABLE,
    )
    result = await provider.align_transcript_with_diarization(
        recording_id=rec_id,
        raw_transcript="Please verify payment today.",
        diarization=diar_result,
    )
    assert result.status == AlignmentStatus.UNAVAILABLE
    assert result.coverage_ratio == 0.0
    assert result.unaligned_token_count > 0
    assert all(t.alignment_status == AlignmentStatus.UNALIGNED for t in result.aligned_tokens)


# ── 4. Segment Intersection Alignment Logic ───────────────────────────────────

@pytest.mark.asyncio
async def test_segment_intersection_zero_diarization_segments_yields_unaligned():
    rec_id = uuid.uuid4()
    provider = SegmentIntersectionAlignmentProvider()
    diar = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="test",
        status=DiarizationStatus.COMPLETED,
        segments=[],
    )
    res = await provider.align_transcript_with_diarization(
        recording_id=rec_id,
        raw_transcript="Transfer $500 immediately.",
        diarization=diar,
    )
    assert res.status == AlignmentStatus.UNALIGNED
    assert res.coverage_ratio == 0.0


@pytest.mark.asyncio
async def test_segment_intersection_single_speaker_yields_partially_aligned():
    rec_id = uuid.uuid4()
    provider = SegmentIntersectionAlignmentProvider()
    diar = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="test",
        status=DiarizationStatus.COMPLETED,
        speaker_count=1,
        segments=[
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_00",
                start_time_seconds=0.5,
                end_time_seconds=12.0,
                duration_seconds=11.5,
            )
        ],
    )
    res = await provider.align_transcript_with_diarization(
        recording_id=rec_id,
        raw_transcript="This is my voice recording.",
        diarization=diar,
    )
    assert res.status == AlignmentStatus.PARTIALLY_ALIGNED
    assert res.coverage_ratio == 1.0
    assert len(res.synthesized_turns) == 1
    assert res.synthesized_turns[0].speaker_id == "SPEAKER_00"


@pytest.mark.asyncio
async def test_segment_intersection_multiple_speakers_marks_ambiguous_without_guessing():
    rec_id = uuid.uuid4()
    provider = SegmentIntersectionAlignmentProvider()
    diar = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="test",
        status=DiarizationStatus.COMPLETED,
        speaker_count=2,
        segments=[
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_00",
                start_time_seconds=0.0,
                end_time_seconds=4.0,
                duration_seconds=4.0,
            ),
            DiarizationSegment(
                recording_id=rec_id,
                speaker_id="SPEAKER_01",
                start_time_seconds=4.5,
                end_time_seconds=9.0,
                duration_seconds=4.5,
            ),
        ],
    )
    res = await provider.align_transcript_with_diarization(
        recording_id=rec_id,
        raw_transcript="Hello who is this? We are calling from the security department.",
        diarization=diar,
    )
    # LUGIA strictly does NOT guess turn assignments across multiple speakers
    # when word-level acoustic alignment is absent.
    assert res.status == AlignmentStatus.AMBIGUOUS
    assert res.ambiguous_token_count > 0
    assert len(res.synthesized_turns) == 0


# ── 5. Speaker Attribution Integrity Engine ───────────────────────────────────

def test_integrity_engine_rejects_ambiguous_alignment_for_direct_action():
    rec_id = uuid.uuid4()
    action = RequestedAction(
        action_type=ActionType.TRANSFER_FUNDS,
        description="Wire money to safe account",
        speaker_id="SPEAKER_01",
        attribution=EvidenceAttribution.DIRECT_NARRATOR_STATEMENT,  # Claimed direct statement
    )
    alignment = AlignmentResult(
        recording_id=rec_id,
        provider="test",
        model="test",
        status=AlignmentStatus.AMBIGUOUS,
    )
    is_valid, level, reason = SpeakerAttributionIntegrityEngine.validate_action_speaker_attribution(
        action=action, alignment=alignment
    )
    assert not is_valid
    assert level == "ambiguous"
    assert "ambiguous" in reason.lower()


def test_integrity_engine_accepts_reported_third_party_speech_without_false_confirmation():
    action = RequestedAction(
        action_type=ActionType.PAYMENT_DISCUSSION,
        description="Caller requested payment today",
        speaker_id="caller",
        attribution=EvidenceAttribution.NARRATOR_REPORTED_THIRD_PARTY_STATEMENT,
    )
    is_valid, level, reason = SpeakerAttributionIntegrityEngine.validate_action_speaker_attribution(
        action=action, alignment=None
    )
    assert is_valid
    assert level == "reported"
    assert reason is None


# ── 6. Evidence Graph & Orchestrator Integration ─────────────────────────────

def test_evidence_builder_links_diarization_and_alignment():
    rec_id = uuid.uuid4()
    builder = EvidenceBuilder(recording_id=rec_id)

    diar = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="speaker-diarization-3.1",
        status=DiarizationStatus.COMPLETED,
        speaker_count=2,
    )
    diar_node = builder.link_diarization_evidence(diar)
    assert diar_node is not None

    align = AlignmentResult(
        recording_id=rec_id,
        provider="segment_intersection",
        model="v1.0",
        status=AlignmentStatus.PARTIALLY_ALIGNED,
        coverage_ratio=0.85,
    )
    transcript_node = builder.link_transcript_evidence("Sample transcript")
    align_node = builder.link_alignment_evidence(
        alignment=align,
        transcript_node_id=transcript_node,
        diarization_node_id=diar_node,
    )
    assert align_node is not None
    assert builder.validate_graph_integrity()


@pytest.mark.asyncio
async def test_orchestrator_integrates_diarization_and_alignment_cleanly():
    rec_id = uuid.uuid4()
    orchestrator = AnalysisOrchestrator()

    diar = DiarizationResult(
        recording_id=rec_id,
        provider="pyannote",
        model="v3.1",
        status=DiarizationStatus.COMPLETED,
        speaker_count=1,
    )
    align = AlignmentResult(
        recording_id=rec_id,
        provider="intersection",
        model="v1.0",
        status=AlignmentStatus.PARTIALLY_ALIGNED,
        coverage_ratio=1.0,
    )

    res = await orchestrator.analyze_recording(
        recording_id=rec_id,
        uploader_confirmed=True,
        participant_consent_status=ParticipantConsentStatus.SOLE_SPEAKER,
        transcript_text="Hello this is a test recording.",
        diarization_result=diar,
        alignment_result=align,
    )

    # Diarization and alignment evidence must appear in evidence nodes
    node_descriptions = [n.description for n in res.evidence_nodes]
    assert any("Acoustic speaker diarization" in desc for desc in node_descriptions)
    assert any("Transcript-to-speaker alignment" in desc for desc in node_descriptions)
    # Deterministic decision should evaluate safely
    assert res.decision in (DecisionCategory.INSUFFICIENT_EVIDENCE, DecisionCategory.PROCEED_CAUTIOUSLY)
