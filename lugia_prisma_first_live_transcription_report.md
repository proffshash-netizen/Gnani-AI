# LUGIA — Phase 4.4: First Live Prisma STT Verification Report

**Verification Date & Time:** 2026-11-16 18:41 IST (13:11 UTC)  
**API Platform:** Gnani Vachana Platform (`https://api.vachana.ai`)  
**Endpoint:** `POST https://api.vachana.ai/stt/v3`  
**Model:** `prisma-v3.0`  
**Authentication Header:** `X-API-Key-ID: [MASKED]`  
**Overall Outcome Status:** **`SUCCESS`**

---

## 1. Recording Metadata & Audio Provenance

The authentic local audio recording was discovered in the Downloads directory:
- **Source Path:** `C:\Users\shash\Downloads\lugia_test_audio.aac`
- **Stored Working Path:** `C:\Users\shash\OneDrive\Documents\Gnani AI\Gnani-AI\backend\uploads\4853d6b21b9b40fbab0107e408e2400b.aac`
- **File Format / Container:** AAC (ADTS stream, verified via `mutagen.aac.AAC`)
- **File Size:** 547,740 bytes (~534.9 KB)
- **Duration:** 22.62 seconds
- **Sampling Rate:** 48,000 Hz
- **Channels:** 2 (Stereo)
- **Bitrate:** ~191.1 kbps
- **Provenance:** Genuine conversational voice recording recorded locally by user. Not a synthetic fixture or TTS generated audio.

---

## 2. Consent Status Verification

- **Participant Consent Status:** `sole_speaker`
- **Uploader Attestation:** Explicitly recorded (`uploader_confirmed: True`)
- **Purpose:** Live Prisma STT Verification
- **Recorded Statement:** *"Uploader confirmed sole speaker consent for live transcription verification."*
- **Audit Timestamp:** Server UTC registered timestamp
- **Pipeline Authorization:** Authorized for processing (`is_eligible_for_analysis: True`)

---

## 3. API Contract & Submission Verification

- **Target URL:** `https://api.vachana.ai/stt/v3`
- **Method:** `POST`
- **Authentication:** `X-API-Key-ID: [MASKED]`
- **Payload Format:** `multipart/form-data`
  - `audio_file`: binary stream of `lugia_test_audio.aac`
  - `model`: `"prisma-v3.0"`
  - `language_code`: `"en-IN"`
  - `format`: `"transcribe"`
- **Live Transmission:** Exactly **one authenticated request** was dispatched. No synthetic responses or mock layers were used.

---

## 4. Actual Request Outcome & Returned Response

- **HTTP Status Code:** `200 OK`
- **Request ID:** `01a1e479-ea68-732c-b6a5-b631fdeafb34`
- **Cloud Processing Time:** 0.680 seconds
- **Detected Language:** `en-IN`
- **Model Identified by Gateway:** `prisma-v3.0`
- **Exact Verbatim Transcript Returned:**
  > *"Hello, this is my voice recording for testing the Logia speech analysis system. I received a phone call today regarding a payment verification. The caller asked me to verify some details and said that the payment needed to be completed today. I want to understand exactly what was said and whether the requested action needs independent verification."*
- **Transcript Validation:** Passed. Complete text was returned verbatim without nulls, truncation, or synthetic replacements.
- **Timestamp & Diarization Representations:** Explicitly reported as `has_timestamps: False` and `has_diarization: False` (accurate representation of the synchronous `/stt/v3` REST endpoint limitations).

---

## 5. Database Persistence & API Retrieval

- **Persisted Entity:** MySQL 8.0 `recordings` & `transcriptions` tables
  - **Recording UUID:** `4853d6b2-1b9b-40fb-ab01-07e408e2400b`
  - **Recording Status Transition:** `PENDING` $\rightarrow$ `TRANSCRIBED`
  - **Transcription Record:** Foreign-key linked to `recording_id`, storing raw text and complete Gnani JSON response payload.
- **API Retrieval Verification:** Verified via `app.routers.recordings.get_recording(rec_id)`. The recording metadata, linked consent, and transcription payload were cleanly retrieved.
- **Idempotency Verification:** Verified via `transcribe_recording_endpoint`. Repeated requests on the existing transcribed recording return the existing record without issuing redundant external cloud requests.

---

## 6. Analysis Safeguard Invariants Verified

- **Decoupled Intelligence:** Successful transcription did **NOT** mark contextual analysis as complete.
- **Evaluated via AnalysisOrchestrator:**
  - **Decision Category:** `INSUFFICIENT_EVIDENCE`
  - **Model Provider Used:** `unavailable`
- **Safety Principle Preserved:** A transcription is raw observational evidence. It does not certify caller legitimacy, absence of fraud, or execution safety.

---

## 7. Full Regression Suite Status

- **50 / 50 test cases passed** across the full backend suite.

---

## 8. Summary Status

**FINAL STATUS:** **`SUCCESS`**

The Gnani Prisma v3.0 STT integration is fully functional, verified against a live speech recording with zero security leaks or API contract divergence.
