# LUGIA Phase 4.5.1 — Speaker Intent & Evidence Attribution Audit Report

## 1. Executive Summary

This audit strengthens the LUGIA conversation analysis engine for Phase 4.5.1 by introducing formal **evidence attribution distinctions** and correcting over-interpreted intent classifications.

Using the genuine persisted Prisma v3.0 transcription from recording `4853d6b2-1b9b-40fb-ab01-07e408e2400b`, the analysis pipeline previously extracted an explicit funds transfer command (`ActionType.TRANSFER_FUNDS`). In reality, the transcript is a single-speaker retrospective narration stating:
> *"I received a phone call today regarding a payment verification. The caller asked me to verify some details and said that the payment needed to be completed today. I want to understand exactly what was said and whether the requested action needs independent verification."*

This recording establishes a **reported discussion of a payment deadline**, not an independently verified bilateral call or an explicit instruction to transfer funds.

All 5 categories of epistemic attribution have now been formally implemented in the data schemas, parser, evidence builder, and decision engine. 58 unit and integration tests across the backend and the frontend production build pass with zero regressions.

---

## 2. Key Audit Findings & Corrections

### A. Over-Interpretation of Financial Action (`ActionType.TRANSFER_FUNDS` $\rightarrow$ `ActionType.PAYMENT_DISCUSSION`)
- **Previous behavior**: The parser mapped "payment needed to be completed today" directly to `ActionType.TRANSFER_FUNDS`.
- **Audit finding**: The caller did not explicitly instruct the narrator to initiate a transfer in the transcribed audio. The statement merely reports that the caller mentioned a payment deadline during a discussion.
- **Correction**: Introduced `ActionType.PAYMENT_DISCUSSION` (and fallback `ActionType.UNKNOWN`). The action is categorized under `ActionType.PAYMENT_DISCUSSION` with attribution `NARRATOR_REPORTED_THIRD_PARTY_STATEMENT`.

### B. Misattribution of Verification Statement
- **Previous behavior**: The statement *"whether the requested action needs independent verification"* risked being parsed as a caller-directed instruction or as satisfied verification.
- **Audit finding**: This sentence is a direct reflection of the **narrator's own intent and analytical question**, not a directive issued by the caller or an out-of-band completed verification.
- **Correction**: Extracted as `category="verification_instructions"` with `attribution=EvidenceAttribution.NARRATOR_QUESTION_OR_INTENTION`.

### C. Urgency vs. Threat / Coercion
- **Audit finding**: The phrase *"today"* represents a reported temporal deadline (`TIME_SENSITIVITY`).
- **Correction**: Preserved as temporal urgency reported by a third party (`NARRATOR_REPORTED_THIRD_PARTY_STATEMENT`), but strictly prevents labeling as coercion, threats, or harassment.

### D. Single-Speaker Retrospective Limitation
- **Audit finding**: The audio file contains only the narrator recounting an event after the fact. No caller audio is present, and no word-level timestamps or diarization are available from Prisma v3.0 STT.
- **Correction**: Recorded explicitly in the evidence graph as `MISSING_CONTEXT` under `DIRECT_NARRATOR_STATEMENT`, guaranteeing that the decision engine never treats narrator claims as independently verified facts.

---

## 3. Schema and Architectural Changes

### 1. `backend/app/services/analysis/schemas.py`
- Added `ActionType.PAYMENT_DISCUSSION = "payment_discussion"` and `ActionType.UNKNOWN = "unknown"`.
- Added `EvidenceAttribution` enum:
  - `DIRECT_NARRATOR_STATEMENT`
  - `NARRATOR_REPORTED_THIRD_PARTY_STATEMENT`
  - `NARRATOR_INTERPRETATION`
  - `NARRATOR_QUESTION_OR_INTENTION`
  - `INDEPENDENTLY_VERIFIED_EXTERNAL_EVIDENCE`
- Added `attribution: EvidenceAttribution` to `RequestedAction` and `GroundedClaim`.

### 2. `backend/app/services/analysis/conversation_parser.py`
- Updated `EvidenceGroundedConversationParser.parse_transcript_evidence()`:
  - Narrator recording preamble classified as `DIRECT_NARRATOR_STATEMENT` (`context_framing`).
  - Caller verification request and payment discussion classified as `NARRATOR_REPORTED_THIRD_PARTY_STATEMENT`.
  - Payment deadline today classified as temporal urgency under `NARRATOR_REPORTED_THIRD_PARTY_STATEMENT`.
  - Narrator seeking verification classified as `NARRATOR_QUESTION_OR_INTENTION`.
  - Unverified caller identity and single-speaker recording limits explicitly flagged.

### 3. `backend/app/services/analysis/evidence_builder.py`
- Updated `link_grounded_claim()`:
  - Emits node descriptions incorporating the exact attribution: `f"[{claim.category.upper()}] ({claim.attribution.value}) {claim.extracted_value}"`.
  - Links edges using epistemically explicit relationship identifiers: `f"supported_by_{claim.attribution.value}"`.

### 4. `backend/app/services/analysis/decision_engine.py`
- Confirmed evaluation logic preserves `INSUFFICIENT_EVIDENCE` with comprehensive itemization of missing facts (missing amount, recipient beneficiary, payment rail, and verified caller identity).

---

## 4. Live Verification Against Recording `4853d6b2-1b9b-40fb-ab01-07e408e2400b`

Live execution using the persisted transcript from MySQL yielded:

- **Recommendation**: `INSUFFICIENT_EVIDENCE`
- **Primary Reason**: *"Critical conversational context is missing from the transcript."*
- **Requested Actions Extracted**:
  - `ActionType.PAYMENT_DISCUSSION`
  - Attribution: `NARRATOR_REPORTED_THIRD_PARTY_STATEMENT`
  - Description: *"Discussion of payment needing completion today, reported by narrator."*
- **Evidence Graph Nodes (12 nodes)**:
  1. `[audio_recording]` Consented audio recording submitted to LUGIA.
  2. `[transcript_segment]` Verified speech transcript segment derived from recording.
  3. `[grounded_evidence]` `[REQUESTED_ACTION] (narrator_reported_third_party_statement)` Narrator reports that incoming caller asked to verify unknown details.
  4. `[grounded_evidence]` `[REQUESTED_ACTION] (narrator_reported_third_party_statement)` Narrator reports caller discussed a payment requiring completion today.
  5. `[grounded_evidence]` `[FINANCIAL_CONTEXT] (direct_narrator_statement)` MISSING: Exact financial amount is not specified in the transcript.
  6. `[grounded_evidence]` `[FINANCIAL_CONTEXT] (direct_narrator_statement)` MISSING: Payment destination, account number, or beneficiary is not specified.
  7. `[grounded_evidence]` `[FINANCIAL_CONTEXT] (direct_narrator_statement)` MISSING: Payment mechanism / method is not specified.
  8. `[grounded_evidence]` `[CLAIMED_IDENTITY] (narrator_reported_third_party_statement)` UNVERIFIED / NOT_PROVIDED: Caller did not state their name or represented organisation.
  9. `[grounded_evidence]` `[URGENCY_AND_PRESSURE] (narrator_reported_third_party_statement)` Reported deadline: Caller stated payment needed to be completed today.
  10. `[grounded_evidence]` `[VERIFICATION_INSTRUCTIONS] (narrator_question_or_intention)` Narrator expresses personal intention to understand call and seek independent verification.
  11. `[grounded_evidence]` `[CONTEXT_FRAMING] (direct_narrator_statement)` Direct statement from narrator establishing context of recording as a speech analysis test.
  12. `[grounded_evidence]` `[MISSING_CONTEXT] (direct_narrator_statement)` Single-speaker retrospective narration; original incoming call audio not directly recorded.
- **Evidence Graph Edges (11 edges)**:
  - `transcribed_from`
  - `supported_by_narrator_reported_third_party_statement` (4 edges)
  - `supported_by_direct_narrator_statement` (5 edges)
  - `supported_by_narrator_question_or_intention` (1 edge)

---

## 5. Test Suite and Build Status

- **Unit and Integration Tests (`pytest`)**:
  - `tests/test_grounded_analysis.py`: **8 passed in 0.15s**
  - Full backend test suite: **58 passed in 4.87s** (0 regressions, 0 warnings)
- **Frontend Build (`npm run build`)**:
  - TypeScript compilation and Vite packaging: **Clean build in 336ms**

---

## 6. Conclusion & Status

Phase 4.5.1 is complete. The system now enforces rigorous epistemic boundaries between direct narrator speech, hearsay/reported statements, questions/intentions, and verified external facts.
