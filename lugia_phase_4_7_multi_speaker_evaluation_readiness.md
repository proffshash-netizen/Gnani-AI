# LUGIA Phase 4.7 — Consent-Based Multi-Speaker Evaluation Readiness Report

## 1. Executive Summary

Phase 4.7 establishes the technical, ethical, and methodological readiness of LUGIA for its first genuine multi-speaker conversation evaluation.

### Key Audit Conclusions:
1. **Ethical and Legal Grounding**: Covert recording or unauthorised interception of phone calls is strictly prohibited. Evaluation recordings must be collected under an explicit, documented consent protocol with informed consent from every participant and explicit disclosure of external speech processing via Gnani APIs.
2. **Provider Diarization and Timestamp Audit**: An inspection of the live Gnani Prisma v3.0 STT API response (confirmed on recording `4853d6b2-1b9b-40fb-ab01-07e408e2400b`) proves that **the synchronous REST endpoint (`POST /stt/v3`) does NOT return speaker diarization (`has_diarization=False`) or word-level timestamps (`has_timestamps=False`)**. The payload provides only `transcript`, `model`, `request_id`, `processing_time`, `end_to_end_latency`, and `detected_language_code`.
3. **Pipeline Multi-Speaker Architecture**: The internal LUGIA pipeline already defines data structures for multi-speaker turns (`SpeakerTurn`, `turn_index`, `speaker_id`), events, and per-speaker contradiction tracking (`TemporalAnalyzer`). However, because Prisma v3.0 REST returns a single merged string, automated speaker separation cannot be performed by the STT provider alone.
4. **Data Privacy and Deletion**: Added and verified a full GDPR/DPDP right-to-erasure endpoint (`DELETE /api/v1/recordings/{id}`) that physically unlinks stored audio files and cascades deletion of consent and transcription records in MySQL.
5. **No Synthetic Humans**: No mock recordings, fabricated multi-speaker conversations, or simulated fraud attacks were introduced. Genuine evaluation must use controlled, consented human recordings accurately labeled as controlled conversations.
6. **Final Phase Status**: `SUCCESS` for Evaluation Readiness (Readiness Audit completed; no unverified performance or fraud accuracy claims made).

---

## 2. Recording and Consent Protocol

Any multi-speaker audio submitted to LUGIA must adhere to the following protocol:

### A. Core Ethical Principles
- **No Covert Recording**: Intercepting or recording telephone conversations without prior disclosure and explicit consent from all parties is strictly prohibited.
- **Controlled Conversations Accurately Labeled**: If a staged scenario is recorded to test specific conversation patterns (e.g. pressure, verification inquiry, payment discussion), it must be labeled accurately as a **controlled test conversation**. It must **never** be represented or logged as an actual fraud incident or genuine criminal attack.
- **No Vocal Biometric Identity Inference**: Voice characteristics, pitch, accent, or acoustic features must never be used to infer a person's real-world legal identity.

### B. Consent Requirements
Before recording commences, every participant must receive:
1. **Explicit Notice of Processing**: Disclosure that audio will be securely uploaded and transmitted to Gnani Vachana / Prisma v3.0 cloud endpoints (`https://api.vachana.ai/stt/v3`) for automated speech recognition.
2. **Permitted Purpose**: Voice-to-Action safety analysis and evaluation of conversation understanding.
3. **Data Retention Period**: Recordings are retained locally on the private LUGIA instance for the duration of the evaluation study (or until deleted by the user).
4. **Right to Erasure**: Any participant may request deletion at any time via `DELETE /api/v1/recordings/{id}`, which purges the audio file from filesystem storage and removes all associated records in MySQL.

---

## 3. Actual Provider Capabilities Verified

An inspection of the genuine database record and API response for recording `4853d6b2-1b9b-40fb-ab01-07e408e2400b` confirms the exact provider payload:

```json
{
  "model": "prisma-v3.0",
  "success": true,
  "request_id": "01a1e479-ea68-732c-b6a5-b631fdeafb34",
  "transcript": "Hello, this is my voice recording for testing the Logia speech analysis system...",
  "processing_time": 0.6800618171691895,
  "end_to_end_latency": 0.7215752601623535,
  "detected_language_code": "en-IN"
}
```

### Confirmed Capability Matrix:

| Capability | Prisma v3.0 REST (`/stt/v3`) | LUGIA Handling |
| :--- | :--- | :--- |
| **Raw Transcript Text** | Supported (`transcript`) | Stored verbatim in `transcriptions.raw_text`. |
| **Model Provenance** | Supported (`prisma-v3.0`) | Stored in `transcriptions.gnani_response["model"]`. |
| **Request ID** | Supported (UUIDv7 format) | Stored in `transcriptions.gnani_response["request_id"]`. |
| **Language Metadata** | Supported (`detected_language_code`) | Stored in `transcriptions.gnani_response`. |
| **Word-Level Timestamps** | **NOT AVAILABLE** | Documented explicitly; `has_timestamps=False`. |
| **Speaker Diarization** | **NOT AVAILABLE** | Documented explicitly; `has_diarization=False`. |
| **Turn Segmentation** | **NOT AVAILABLE** | Merged raw text returned without speaker tags. |

> [!IMPORTANT]
> Because Prisma v3.0 synchronous REST does not provide diarization or timestamps, LUGIA **must not approximate or invent speaker turns** during STT ingestion. Speaker turns in multi-speaker evaluation must be provided via verified ground-truth annotations or future dedicated diarization sidecars.

---

## 4. Multi-Speaker Pipeline Limitations

When evaluating multi-speaker recordings with the current pipeline:

1. **Merged Transcript Ambiguity**:
   Without diarization, multi-speaker audio produces a single contiguous transcript. If Speaker A asks for payment and Speaker B agrees, the transcript text alone does not distinguish who made which statement.
2. **Attribution Fallback**:
   In the absence of diarization, statements are evaluated conservatively:
   - If audio is known to be single-speaker retrospective narration, claims are attributed to `DIRECT_NARRATOR_STATEMENT` or `NARRATOR_REPORTED_THIRD_PARTY_STATEMENT`.
   - If audio is bilateral but unsegmented, critical context regarding speaker identity is marked as **missing**, and the decision engine defaults to `INSUFFICIENT_EVIDENCE`.
3. **Overlapping Speech**:
   Overlapping voices degrade STT transcript fidelity and cannot be untangled without multi-channel recording or localized diarization.

---

## 5. Ground-Truth Annotation Design

To enable rigorous, scientific evaluation of multi-speaker conversations, we establish an explicit ground-truth annotation format:

```json
{
  "recording_id": "4853d6b2-1b9b-40fb-ab01-07e408e2400b",
  "dataset_version": "1.0.0",
  "recording_context": {
    "recording_type": "controlled_test_conversation",
    "channel_count": 1,
    "sample_rate_hz": 48000,
    "environment": "quiet_indoor"
  },
  "participants": [
    {
      "speaker_label": "SPEAKER_01",
      "role": "narrator_or_agent",
      "consent_status": "participant_attested"
    },
    {
      "speaker_label": "SPEAKER_02",
      "role": "counterparty",
      "consent_status": "participant_attested"
    }
  ],
  "turns": [
    {
      "turn_index": 0,
      "speaker_label": "SPEAKER_01",
      "start_time_ms": 0,
      "end_time_ms": 3200,
      "verbatim_transcript": "Hello, this is my voice recording for testing the Logia speech analysis system.",
      "epistemic_category": "direct_statement",
      "epistemic_attribution": "direct_narrator_statement",
      "requested_action": null,
      "pressure_category": "none_observed",
      "uncertainty_or_notes": null
    },
    {
      "turn_index": 1,
      "speaker_label": "SPEAKER_02",
      "start_time_ms": 3500,
      "end_time_ms": 7800,
      "verbatim_transcript": "We need you to complete the payment for invoice 104 today.",
      "epistemic_category": "direct_instruction",
      "epistemic_attribution": "direct_speaker_statement",
      "requested_action": {
        "action_type": "payment_discussion",
        "description": "Payment requested for invoice 104",
        "amount": null,
        "beneficiary": null,
        "is_irreversible": false
      },
      "pressure_category": "time_sensitivity",
      "uncertainty_or_notes": "Deadline 'today' stated; no coercion or threats observed."
    }
  ]
}
```

### Epistemic Annotation Categories:
- `direct_speaker_statement`: Spoken directly by the speaker on their own behalf.
- `reported_third_party_statement`: Speaker recounting what someone else said.
- `speaker_question_or_intention`: Inquiries, hypotheses, or personal intentions.
- `speaker_interpretation`: Subjective assumption or inference.

---

## 6. Evaluation Methodology

When genuine multi-speaker recordings are collected, evaluation must follow reproducible, standardized metrics:

1. **Transcription Accuracy (Word Error Rate - WER)**:
   $$\text{WER} = \frac{S + D + I}{N}$$
   Evaluated against independently verified human ground-truth transcripts.
2. **Speaker Attribution Accuracy**:
   Percentage of spoken claims where the extracted speaker matches ground-truth speaker labeling.
3. **Action Extraction Precision & Recall**:
   - Precision: Correctly identified requested actions / total extracted actions.
   - Recall: Correctly identified requested actions / ground-truth actions present.
4. **Attribution Category Accuracy**:
   Rate at which direct statements, reported statements, and questions are correctly categorized.
5. **False Escalation Rate**:
   Frequency with which informational conversations or simple payment deadlines are erroneously escalated to `DO_NOT_COMPLY` or `POL_ISOLATION_COERCION`.
6. **Sufficiency Calibration Rate**:
   Rate at which ambiguous or incomplete transcripts correctly output `INSUFFICIENT_EVIDENCE` instead of falsely asserting safety (`PROCEED_CAUTIOUSLY`).

---

## 7. Data and Privacy Architecture Audit

| Field / Capability | Persistence Model | Audit Result |
| :--- | :--- | :--- |
| **Consent Scope** | `consents.purpose`, `consents.consent_statement` | Verified MySQL persistence and foreign key constraint. |
| **Participant Status** | `consents.participant_consent_status` | Enum: `sole_speaker`, `participant_attested`, `independently_verified`, `pending`, `other`. |
| **Provenance** | `consents.consenting_party`, `consents.additional_metadata` | Preserves uploader and session metadata in native MySQL JSON. |
| **Provider & Model** | `transcriptions.gnani_response["model"]` | Verified `prisma-v3.0` stored verbatim with request ID. |
| **Deletion Endpoint** | `DELETE /api/v1/recordings/{id}` | **Implemented and tested**: Unlinks audio file; deletes MySQL rows with `ON DELETE CASCADE`. |

---

## 8. Test and Build Verification

- **Full Backend Test Suite**:
  - Command: `python -m pytest -p asyncio tests/ -v`
  - Result: **70 passed in 5.16s** (0 failures, 0 regressions).
  - Includes new deletion test: `tests/test_recording_deletion.py::test_recording_deletion_endpoint_cleans_file_and_db`.
- **Frontend Production Build**:
  - Command: `npm run build`
  - Result: **Clean build in 545ms** (`tsc -b && vite build`). Includes frontend `deleteRecording()` helper.

---

## 9. Remaining Blockers & Next Steps

1. **Genuine Multi-Speaker Audio Collection**:
   - Currently, only the single-speaker test recording `4853d6b2-1b9b-40fb-ab01-07e408e2400b` exists in the local database.
   - Evaluation with two or more participants requires executing the Phase 4.7 consent protocol with genuine participants to record a controlled test conversation.
2. **Diarization Pipeline Enhancement**:
   - Because Gnani Prisma v3.0 synchronous REST returns non-diarized transcripts, multi-speaker evaluation will require either:
     - Multi-track / stereo separation (Speaker A on Left channel, Speaker B on Right channel), OR
     - An independent local diarization sidecar (e.g. pyannote or speaker embedding), OR
     - Evaluation using ground-truth annotated turn segments.

---

## 10. Conclusion and Final Status

LUGIA is fully prepared with the necessary data models, consent gating, deletion controls, annotation schemas, and evaluation protocols for multi-speaker testing.

**Final Phase Status**: `SUCCESS`
*(Readiness Audit and Infrastructure Complete. Ready for consented multi-speaker audio collection).*
