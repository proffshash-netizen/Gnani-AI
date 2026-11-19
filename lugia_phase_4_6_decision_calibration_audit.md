# LUGIA Phase 4.6 — Decision Calibration & Evidence Sufficiency Audit Report

## 1. Executive Summary

Phase 4.6 conducted a comprehensive audit of LUGIA's decision engine and contextual intelligence pipeline. The audit verifies that **every safety recommendation is justified by available, correctly attributed evidence**, without speculative leaps, hallucinated malice, or keyword-based heuristics.

Crucially:
- **Missing evidence is strictly treated as missing information (`INSUFFICIENT_EVIDENCE`), never as affirmative proof of fraud or malice.**
- **Attributions from Phase 4.5.1 survive end-to-end through every layer: Audio $\rightarrow$ Transcription $\rightarrow$ Grounded Claims $\rightarrow$ Conversation Understanding $\rightarrow$ Evidence Graph $\rightarrow$ Decision Engine $\rightarrow$ REST API Response $\rightarrow$ Frontend Types.**
- **Stronger safety recommendations (`DO_NOT_COMPLY` or `VERIFY_INDEPENDENTLY`) require identifiable, concrete supporting evidence.**
- **11 dedicated deterministic test suites** were added to thoroughly cover edge cases without using fabricated human speech.
- **Full test suite (69 tests) and frontend build pass with zero warnings or regressions.**

**Final Phase Status**: `SUCCESS`

---

## 2. Initial Audit Findings

| Component / Rule | Initial State Prior to Phase 4.6 | Audit Assessment | Action Taken |
| :--- | :--- | :--- | :--- |
| **Decision Categories** | 4 standard categories (`PROCEED_CAUTIOUSLY`, `VERIFY_INDEPENDENTLY`, `DO_NOT_COMPLY`, `INSUFFICIENT_EVIDENCE`) | Properly separated conceptually, but required explicit calibration to prevent treating missing data as malicious. | Confirmed and documented deterministic evaluation ladder and requirements. |
| **Missing Information vs Fraud** | Unverified caller identity or unstated amounts | In some systems, unverified identity is conflated with confirmed impersonation. In LUGIA, it was tracked under `missing_critical_context`. | Preserved and enforced: unverified identity remains `UNVERIFIED` and yields `INSUFFICIENT_EVIDENCE` or `VERIFY_INDEPENDENTLY` when actions exist; never triggers `DO_NOT_COMPLY`. |
| **Payment Discussion vs Instruction** | `ActionType.PAYMENT_DISCUSSION` introduced in 4.5.1 | Evaluated whether `PAYMENT_DISCUSSION` could inadvertently trigger `POL_UNVERIFIED_TRANSFER`. | Verified: `POL_UNVERIFIED_TRANSFER` strictly checks `TRANSFER_FUNDS` and `PURCHASE_GIFT_CARD_OR_CRYPTO`. `PAYMENT_DISCUSSION` does not trigger funds transfer policy violations. |
| **Urgency vs Coercion** | `UrgencyIndicator.TIME_SENSITIVITY` | Verified that a deadline (e.g. "today") does not trigger `POL_ISOLATION_COERCION` or `DO_NOT_COMPLY`. | Confirmed: Temporal urgency alone remains an observational marker. Only `ISOLATION_REQUEST` triggers coercion policy violations. |
| **Narrator Intent vs Caller Instruction** | Narrator question in 4.5.1 | Verified whether narrator questions could be misinterpreted as action directives. | Confirmed: Narrator inquiry is categorized as `NARRATOR_QUESTION_OR_INTENTION` without creating a requested action for the user. |
| **Attribution Preservation** | Backend schemas had `attribution` field; frontend types lacked it | Frontend TypeScript interface `RequestedAction` lacked `attribution` and `verification_status`. | Extended frontend `recordings.ts` with `attribution?: string`, `verification_status?: string`, and added `EvidenceNode` and `EvidenceEdge` interfaces. Verified clean build. |

---

## 3. Decision Rules and Evidence Requirements

LUGIA evaluates evidence across a strict deterministic hierarchy:

```mermaid
flowchart TD
    Start["Analysis Input (Recording, Consent, Transcript)"] --> Gate1{"Consent Eligible?"}
    Gate1 -- No --> IE1["INSUFFICIENT_EVIDENCE<br/>(Consent Ineligible/Pending)"]
    Gate1 -- Yes --> Gate2{"Transcript Present?"}
    Gate2 -- No --> IE2["INSUFFICIENT_EVIDENCE<br/>(Missing Transcript)"]
    Gate2 -- Yes --> Gate3{"Semantic Provider Completed?"}
    Gate3 -- No --> IE3["INSUFFICIENT_EVIDENCE<br/>(Provider Unavailable or Failed)"]
    Gate3 -- Yes --> Gate4{"Missing Critical Context?"}
    Gate4 -- Yes --> IE4["INSUFFICIENT_EVIDENCE<br/>(Gaps in Context/Details)"]
    Gate4 -- No --> CheckPolicies{"Evaluate Safety Policies"}
    
    CheckPolicies -- Critical Policy Violated (OTP, Remote Access) --> DNC["DO_NOT_COMPLY<br/>(Direct Hazard)"]
    CheckPolicies -- Unverified Financial Action / Isolation / Contradictions --> VI["VERIFY_INDEPENDENTLY<br/>(Precautionary Verification)"]
    CheckPolicies -- Verified Action OR Purely Informational Exchange --> PC["PROCEED_CAUTIOUSLY<br/>(All Safety Policies Met)"]
```

### Required Evidence Per Decision Category:

1. **`DO_NOT_COMPLY` (Highest Warning)**:
   - *Requires*: Concrete evidence of an affirmative safety hazard or critical policy violation.
   - *Concrete Triggers*:
     - `POL_OTP_CREDENTIAL`: Explicit request to disclose one-time passwords, security PINs, or confidential credentials over voice.
     - `POL_REMOTE_ACCESS`: Explicit request to install unauthorized third-party remote desktop software (e.g., AnyDesk, TeamViewer).
   - *Epistemic Rule*: Never issued due to missing evidence or ambiguity.

2. **`VERIFY_INDEPENDENTLY` (Precautionary Verification)**:
   - *Requires*: An explicit sensitive or irreversible action requested, but lacking verified out-of-band authorization.
   - *Concrete Triggers*:
     - `POL_UNVERIFIED_TRANSFER`: Caller requests irreversible funds transfer or crypto purchase, but verification status is `NOT_ASSESSED`, `NOT_PROVIDED`, `PENDING`, or `INCONCLUSIVE`.
     - `POL_ISOLATION_COERCION`: Caller requests the user not to hang up or consult third parties/banks.
     - Statement Contradictions: The same speaker makes mutually contradictory claims across conversational turns.
     - Conversational Escalations: Noticeable escalation of urgency or pressure over time.
   - *Epistemic Rule*: Distinct from `DO_NOT_COMPLY`. It advises external verification through known-official channels.

3. **`PROCEED_CAUTIOUSLY` (Standard Non-Hazardous)**:
   - *Requires*: Complete conversational context with no gaps, no policy violations, no unresolved contradictions, and either:
     - No sensitive actions requested (purely informational interaction), OR
     - Explicit sensitive action accompanied by verified out-of-band documentation (`INDEPENDENTLY_VERIFIED`).
   - *Epistemic Rule*: Cannot be issued if critical context is missing or if the semantic provider was unavailable.

4. **`INSUFFICIENT_EVIDENCE` (Evidence Gap)**:
   - *Requires*: Presence of observational limits or incomplete information.
   - *Concrete Triggers*:
     - Missing participant consent.
     - Missing or uncompleted speech transcript.
     - Semantic model provider unavailable, unconfigured, or failed.
     - Missing critical context (e.g., unstated financial amount, missing beneficiary, absent caller identity, truncated recording, single-speaker retrospective narration).
   - *Epistemic Rule*: Strictly neutral. Missing evidence is never assumed to be malicious or fraudulent.

---

## 4. Attribution Preservation Across the Pipeline

We audited every transition across the LUGIA pipeline to ensure epistemic attribution is never degraded:

| Stage | Input Representation | Output Representation | Preservation Audit |
| :--- | :--- | :--- | :--- |
| **Audio $\rightarrow$ STT** | Consented Audio File (`4853d6b2-...`) | Raw transcript text | Verbatim speech preserved without synthetic normalization. Diarization absence recorded. |
| **Transcript $\rightarrow$ Claims** | Verbatim text excerpts | `GroundedClaim` objects | Tagged with exact `attribution`: `DIRECT_NARRATOR_STATEMENT`, `NARRATOR_REPORTED_THIRD_PARTY_STATEMENT`, `NARRATOR_QUESTION_OR_INTENTION`. |
| **Claims $\rightarrow$ Understanding** | `GroundedClaim` + Events | `ConversationUnderstanding` | Actions separated into `PAYMENT_DISCUSSION` (reported by caller) vs narrator inquiries. |
| **Understanding $\rightarrow$ Graph** | `RequestedAction`, `GroundedClaim` | `EvidenceNode`, `EvidenceEdge` | Node descriptions contain `[CATEGORY] (attribution) text`. Edges named `supported_by_<attribution>`. |
| **Graph $\rightarrow$ Decision** | Evidence Graph + Claims | `AnalysisResult` | Evaluator respects attribution; narrator inquiries do not become caller directives. |
| **Decision $\rightarrow$ API Response** | `AnalysisResult` Pydantic model | FastAPI JSON Response | Full serialization of `attribution` on actions, nodes, and missing items. |
| **API Response $\rightarrow$ Frontend** | HTTP REST endpoint | TypeScript `recordings.ts` | Frontend interfaces updated with `attribution?: string`, `EvidenceNode`, `EvidenceEdge`. |

---

## 5. Decision Calibration Verification

The following critical distinctions were verified and tested:

1. **Payment Discussion vs Explicit Transfer Instruction**:
   - `PAYMENT_DISCUSSION`: Discussion of payment deadline. Does not trigger funds transfer policy violation.
   - `TRANSFER_FUNDS`: Directive to move money. Triggers `POL_UNVERIFIED_TRANSFER` if not independently authenticated.

2. **Deadline vs Coercive Pressure**:
   - Stating a task needs completion "today" is classified as `TIME_SENSITIVITY`. It does not trigger coercion violations.
   - Coercion (`POL_ISOLATION_COERCION`) requires explicit pressure to isolate the user from third parties.

3. **Urgency vs Threat**:
   - Urgency markers (`TIME_SENSITIVITY`) are tracked as timing constraints, strictly separated from legal or account freeze threats (`threat_of_legal_action`, `threat_of_account_freeze`).

4. **Unverified Identity vs Confirmed Impersonation**:
   - When a caller's claimed organization cannot be authenticated, it is classified as `UNVERIFIED / NOT_PROVIDED`.
   - LUGIA documents this as missing evidence, never manufacturing a claim of fraudulent impersonation without evidence.

5. **Contradiction vs Deliberate Deception**:
   - Contradictions are detected as chronological statement discrepancies (e.g., same speaker changing their claimed organization).
   - Documented as an observational contradiction requiring verification, not as proof of malice.

6. **Missing Verification vs Failed Verification**:
   - `NOT_PROVIDED` / `PENDING`: Information not yet checked.
   - `INCONCLUSIVE`: Check attempted, but evidence insufficient.
   - `FAILED`: Check attempted, external authority explicitly contradicted claim.

7. **Identity Verification vs Transaction Verification**:
   - Independent identity verification (e.g., verifying a caller is an employee) is tracked separately from transaction verification (e.g., verifying invoice and beneficiary account). Both must be satisfied for financial transfers.

---

## 6. Test Suite and Verification Results

### Dedicated Calibration Suite (`backend/tests/test_decision_calibration.py`)
11 isolated deterministic test fixtures were implemented to audit code paths:

1. `test_explicit_transfer_instruction_with_verified_evidence` — **PASSED**
2. `test_payment_discussion_without_transfer_instruction_not_flagged_as_unverified_transfer` — **PASSED**
3. `test_deadline_without_coercion_does_not_trigger_coercion_policy` — **PASSED**
4. `test_missing_caller_identity_is_missing_evidence_not_malicious_fraud` — **PASSED**
5. `test_reported_identity_without_verification_remains_unverified` — **PASSED**
6. `test_missing_beneficiary_recorded_as_missing_evidence` — **PASSED**
7. `test_narrator_question_is_not_treated_as_caller_instruction` — **PASSED**
8. `test_claims_from_different_speakers_or_narrator_are_not_contradictions` — **PASSED**
9. `test_incomplete_external_verification_triggers_verify_independently` — **PASSED**
10. `test_insufficient_evidence_despite_successful_transcription` — **PASSED**
11. `test_evidence_attribution_preserved_through_api_retrieval` — **PASSED**

### Overall Backend Test Suite
- Total tests executed: **69 passed in 5.19s** (0 failures, 0 warnings).

### Frontend Production Build
- `npm run build` executed cleanly:
  - `tsc -b && vite build` completed in **319ms**.
  - All type definitions compatible.

---

## 7. Known Limitations & Safe Boundaries

1. **Single-Speaker Retrospective Limits**:
   - Transcripts containing only a retrospective monologue cannot confirm what a third-party caller actually stated. LUGIA attributes these claims as `NARRATOR_REPORTED_THIRD_PARTY_STATEMENT` and preserves `INSUFFICIENT_EVIDENCE`.
2. **STT Diarization Availability**:
   - Modern Prisma v3.0 STT returns complete transcripts without speaker diarization or word-level timing. LUGIA explicitly documents this in missing evidence rather than guessing speaker transitions.
3. **External Verification Boundary**:
   - LUGIA relies on documented external records (`IndependentVerificationRecord`) for out-of-band verification. It does not perform live network lookups against external banking directories without explicit integration.

---

## 8. Final Status

| Phase | Objective | Status |
| :--- | :--- | :--- |
| **Phase 4.6** | Decision Calibration & Evidence Sufficiency Audit | **SUCCESS** |
