# LUGIA — Android + Google Colab Migration: Phase A Architecture Compatibility Audit

**Date:** 2026-12-12  
**Scope:** Architecture audit and preparation phase for Android mobile client (Capacitor) and experimental Google Colab GPU worker integration.  
**Status:** Audit complete. No production code, migrations, or Android/Colab implementations were modified.

---

## 1. Existing Implementation Inventory

*(All items below are **Confirmed by source inspection** unless noted otherwise.)*

### Backend (`backend/`)
- **Entry Point & CORS:** `backend/main.py` — FastAPI `0.115.12` (`uvicorn[standard]==0.34.3`), `CORSMiddleware` configured with `settings.cors_origins` (`["http://localhost:5173"]` default), `allow_credentials=True`, `allow_methods=["*"]`, `allow_headers=["*"]`.
- **Routers (`/api/v1`):**
  - `backend/app/routers/health.py` (plus `/health` root)
  - `backend/app/routers/auth.py`
  - `backend/app/routers/recordings.py`
  - `backend/app/routers/annotations.py`
- **Configuration:** `backend/app/config.py` — Pydantic `BaseSettings` loading from `backend/api_key_area/gnani_credentials.env`, `backend/.env`, and `.env`.
- **Database & Migrations:**
  - `backend/app/database.py` — SQLAlchemy `2.0.41` async (`aiomysql` for MySQL, `pymysql` for Alembic).
  - `backend/alembic/versions/`:
    - `001_recordings_transcriptions.py`
    - `002_create_consents.py`
    - `952e453a8913_phase_4_9_4_persistent_analysis_and_.py`
    - `919e1f438057_phase_4_9_7_alignment_trust_gate.py`
    - `b7d1a2c3e4f5_phase_4_9_10_human_annotation_workbench.py`
    - `c8e2f4a1b9d0_phase_4_9_10_2_authenticated_identity_and_roles.py`
- **ORM Models (`backend/app/models/`):**
  - `recording.py` (`Recording`, `MySQLUUID`), `transcription.py`, `consent.py`, `analysis_run.py`, `diarization_run.py`, `alignment_run.py`, `evidence.py`, `annotation.py`, `user.py` (`User`, `UserRole`, `UserSession`).
- **Authentication & Authorization:**
  - `backend/app/services/auth_service.py` — `scrypt` password hashing (`n=16384, r=8, p=1, dklen=32`, 16-byte salt), `secrets.token_urlsafe(32)` opaque bearer tokens stored as SHA-256 `token_hash` in `user_sessions` (`SESSION_TTL_HOURS = 24`).
  - `backend/app/dependencies/auth.py` — Bearer token extraction and role dependencies.
- **Analysis & Processing Services:**
  - `backend/app/services/analysis/recording_analysis_service.py` — `RecordingAnalysisService` coordinates consent verification, audio path validation, idempotency, staged `AnalysisRun` persistence (`RUNNING` -> `COMPLETED`/`FAILED`), diarization, alignment, and evidence graph persistence.
  - `backend/app/services/analysis/orchestrator.py`, `decision_engine.py`, `evidence_builder.py`, `conversation_parser.py`, `temporal_analyzer.py`.
  - `backend/app/services/gnani/` — `client.py`, `prisma.py` (STT), `timbre.py` (TTS), `evon.py` (Reasoning).
  - `backend/app/services/diarization/` — `sidecar_client.py` (HTTP client to `http://localhost:8008` using `X-Sidecar-Token` header and `multipart/form-data`), `remote_provider.py`, `pyannote_provider.py` (`pyannote/speaker-diarization-3.1`, requires `HF_TOKEN`).
  - `backend/app/services/alignment/` — `ctc_provider.py` (`Wav2Vec2CtcAlignmentProvider` using `torchaudio` `WAV2VEC2_ASR_BASE_960H` and `torchaudio.functional.forced_align`; strictly English-only `{"en", "en-in", "en-us", "en-gb"}`), `trust_gate.py`, `evaluator.py`, `annotation_service.py`.

### Frontend (`frontend/`)
- **Stack:** `frontend/package.json` — React `19.3.1`, React DOM `19.3.1`, `react-router-dom` `7.18.5`, `axios` `1.21.1`, Vite `8.3.6`, TypeScript `~7.0.2`.
- **Routing & Pages:** `frontend/src/App.tsx` uses `BrowserRouter` with routes `/`, `/upload` (`UploadPage.tsx`), `/recordings/:id` (`RecordingDetailPage.tsx`).
- **API Client & Auth:** `frontend/src/api/client.ts` injects `VITE_API_BASE_URL` at build time and attaches `Authorization: Bearer <token>` from `window.localStorage.getItem('lugia_auth_token')`.
- **Recordings & Audio:** `frontend/src/api/recordings.ts` & `frontend/src/components/AnnotationWorkbench.tsx`.

### Test Baseline
- `python -m pytest backend/tests/ -q --tb=short` (run during baseline check): **233 passed, 3 skipped, 1 failed** (`test_10_orchestrator_persists_ctc_alignment_run` failed because the WSL2 diarization sidecar at `localhost:8008` is not running: `All connection attempts failed`).

---

## 2. Reusable Components

- **Confirmed by source inspection:**
  - FastAPI backend, SQLAlchemy async models, MySQL + Alembic migration pipeline.
  - `RecordingAnalysisService`, `AnalysisOrchestrator`, `decision_engine.py`, `evidence_builder.py`, and `trust_gate.py` (backend remains the sole authority for consent, provenance, evidence, and safety decisions).
  - `PyannoteDiarizationProvider` (`pyannote/speaker-diarization-3.1`) and `Wav2Vec2CtcAlignmentProvider` (`torchaudio` `WAV2VEC2_ASR_BASE_960H`) logic can be packaged/reused in the Colab worker.
  - React/Vite frontend (`App.tsx`, `UploadPage.tsx`, `RecordingDetailPage.tsx`, `AnnotationWorkbench.tsx`, `api/client.ts`, `api/recordings.ts`).

---

## 3. Components Requiring Modification

- **Requires implementation:**
  - **Backend:** Add persistent `ai_jobs` table and worker/job REST endpoints (`/api/v1/jobs/...`) to decouple long-running GPU diarization/alignment from synchronous HTTP request lifecycles.
  - **Backend CORS:** Update `settings.cors_origins` to allow Capacitor Android origins (`capacitor://localhost`, `http://localhost`, or configured production origin).
  - **Frontend (`client.ts` / `App.tsx`):** Support configurable `VITE_API_BASE_URL` for mobile builds, handle Android-safe routing/assets, and integrate Capacitor Preferences/SecureStorage for tokens instead of raw `localStorage` where appropriate.
  - **Security (Phase 4.9.10.4):** Must be completed before public Android deployment (session lifecycle hardening, rate-limiter reliability, role administration audit, and frontend token/audio lifecycle audit).

---

## 4. Proposed Android Architecture

### Feasibility & Comparison: Capacitor vs. React Native
- **Capacitor (Recommended — Proposed design):**
  - **React/Vite Compatibility:** Wraps the existing `frontend/dist` Vite build directly in an Android WebView with zero UI rewrite.
  - **Routing & Assets:** `BrowserRouter` works with Capacitor's local server (`http://localhost` / `capacitor://localhost`); relative asset paths (`./`) or standard Vite bundling work out of the box.
  - **API Base URL:** Configured at build time via `VITE_API_BASE_URL` pointing to the HTTPS backend.
  - **Microphone & Audio:** Uses `@capacitor/core` + Android `RECORD_AUDIO` permission (or standard `MediaRecorder` / native audio plugin) and `multipart/form-data` upload.
  - **Authenticated Audio & Object URLs:** Existing `axios` Blob fetching with `Authorization: Bearer` header works in WebView; object URLs must be revoked on unmount/source change/logout.
  - **App Lifecycle & Interrupted Uploads:** Android may background/kill WebView during long uploads; requires foreground/background upload handling or resumable/retryable upload state.
  - **Secure Token Storage:** Migrate from `localStorage` to `@capacitor/preferences` or a Keystore-backed secure storage plugin.
  - **Build Prerequisites:** Node.js, `@capacitor/core`, `@capacitor/cli`, `@capacitor/android`, Android Studio, Android SDK, and JDK.
- **React Native (Not Recommended):**
  - Would require rewriting all React DOM components, `react-router-dom`, CSS, and `axios` WebView Blob/audio logic into native views. Disruptive and violates the incremental migration goal.

---

## 5. Proposed Colab Worker Architecture

- **Proposed design:**
  - **Execution Model:** Manually started Google Colab notebook. The notebook runs a Python polling loop that makes **outbound authenticated HTTPS requests** to the LUGIA FastAPI backend.
  - **No Public Notebook Server:** Colab must **not** expose a public HTTP endpoint (e.g., via ngrok/cloudflare tunnel), and mobile clients must **never** connect directly to Colab.
  - **No Direct DB Access:** Colab must **never** have MySQL credentials or direct database access.
  - **Common Worker Interface:** Supports (1) existing WSL2 sidecar, (2) experimental Colab worker, and (3) future dedicated cloud worker via a unified job-claim / status-update / result-submission contract.
  - **Colab Environment & Dependencies (Confirmed by source inspection of `ctc_provider.py` & `pyannote_provider.py`):**
    - Python 3.10+ (Colab default), PyTorch + `torchaudio` (CUDA-enabled in Colab GPU runtime), `soundfile`, `numpy`, `pyannote.audio` (`pyannote/speaker-diarization-3.1`, requires `HF_TOKEN` for gated model access), `httpx`.
    - **Language/Alignment Limitation:** `Wav2Vec2CtcAlignmentProvider` is strictly English-only (`en`, `en-in`, `en-us`, `en-gb` via `WAV2VEC2_ASR_BASE_960H`). Tamil, Romanized Tamil, and code-switched audio will not align reliably with this model (**Confirmed by source inspection**).
    - **GPU Benchmarks:** **Not assessed** (no recordings uploaded or benchmarked on Colab during this audit).

---

## 6. Worker API Contracts

*(All endpoints below are **Proposed design** and **Require implementation**; all must enforce authenticated worker/user authorization and least privilege.)*

1. `POST /api/v1/recordings/{recording_id}/jobs` — User/backend creates an analysis job (checks consent first, computes/verifies audio SHA-256, sets idempotency key).
2. `POST /api/v1/worker/jobs/claim` — Authenticated worker (`X-Worker-Token` or worker bearer token) claims an eligible `PENDING` job, receiving a time-limited `lease_id` and `lease_expires_at`.
3. `GET /api/v1/worker/jobs/{job_id}/audio` — Worker downloads authorized audio bytes only if it holds the active lease; response includes `X-Audio-SHA256` for integrity verification.
4. `POST /api/v1/worker/jobs/{job_id}/status` — Worker sends heartbeat / stage updates (`DIARIZING`, `ALIGNING`) and extends lease if needed.
5. `POST /api/v1/worker/jobs/{job_id}/result` — Worker submits diarization segments, alignment metrics, `audio_sha256`, `worker_version`, and `model_metadata`. Backend validates lease, idempotency, and SHA-256, then runs `AnalysisOrchestrator` / `decision_engine` server-side.
6. `GET /api/v1/recordings/{recording_id}/jobs/{job_id}` — Authenticated client polls analysis progress.

---

## 7. Proposed Database Schema

*(**Proposed design** — do not add Alembic migrations until reviewed.)*

Add an `ai_jobs` table:
- `id` (`MySQLUUID`, PK) — Job UUID
- `recording_id` (`MySQLUUID`, FK -> `recordings.id`, indexed)
- `analysis_run_id` (`MySQLUUID`, FK -> `analysis_runs.id`, nullable)
- `input_audio_sha256` (`String(64)`, nullable=False)
- `stage` (`Enum`: `queued`, `diarizing`, `aligning`, `completed`, `failed`)
- `status` (`Enum`: `pending`, `leased`, `running`, `completed`, `failed`, `expired`)
- `worker_id` (`String(100)`, nullable)
- `lease_expires_at` (`DateTime(timezone=True)`, nullable)
- `retry_count` (`Integer`, default=0)
- `idempotency_key` (`String(128)`, unique, nullable)
- `model_metadata` (`JSON`, nullable)
- `error_code` (`String(64)`, nullable), `error_message` (`Text`, nullable)
- `created_at`, `updated_at`, `completed_at` (`DateTime(timezone=True)`)

---

## 8. Security and Privacy Requirements

- **Phase 4.9.10.4 Dependency:** Phase 4.9.10.4 (Session Lifecycle, Role Administration & Deployment Security Audit) has **not yet been executed** and must be completed before public Android deployment.
- **Consent Disclosure:** Explicit user consent disclosure is required before audio is dispatched to an external/experimental Google Colab worker.
- **Provenance & Trust Gate:** Preserve `Recording` SHA-256, `TranscriptProvenance`, `AlignmentTrustGate`, and `EvidenceNodeRecord` provenance. Speaker clusters (`SPEAKER_00`, etc.) must **never** be treated as verified identities, and alignment coverage must **never** be represented as accuracy.
- **Colab Temp-File Cleanup:** Colab worker must download audio to a temporary file, verify SHA-256, process, and immediately `unlink()` the temporary audio file in a `finally:` block.

---

## 9. Colab Operational Limitations

- **Session Termination & Idle Timeout:** Colab notebooks terminate on idle timeout or max session duration (typically 90m idle / 12h max on free tier).
- **GPU Availability & Quota:** Free/Pro GPU allocation is non-deterministic and subject to usage quotas.
- **Runtime Disconnection & Recovery:** Disconnections drop in-memory state; lease expiry (`lease_expires_at`) on the backend allows expired jobs to be re-queued (`PENDING`) for another worker or the WSL2 sidecar.
- **No Permanent Endpoint or Storage:** No permanent URL, no persistent local disk across runtime resets.

---

## 10. Deployment Requirements

- HTTPS/TLS termination in front of FastAPI for both Android clients and Colab outbound polling.
- Explicit `CORS_ORIGINS` configuration for Capacitor (`capacitor://localhost`, `http://localhost`).
- Dedicated worker authentication secret (`WORKER_TOKEN`) separate from user session tokens and `HF_TOKEN`.
- MySQL reachable by FastAPI only (never exposed to Colab or mobile clients).

---

## 11. Migration Stages and Dependencies

1. **Stage 1 (Prerequisite):** Complete Phase 4.9.10.4 Security Audit.
2. **Stage 2 (Backend Job Queue):** Implement `ai_jobs` migration, worker endpoints, and lease/retry logic.
3. **Stage 3 (Colab Worker):** Build manually-started Colab notebook polling `/api/v1/worker/jobs/*`.
4. **Stage 4 (Android Shell):** Initialize Capacitor in `frontend/`, configure `VITE_API_BASE_URL`, secure token storage, and audio permissions.

---

## 12. Testing Strategy

- **Backend:** Unit & integration tests for job claiming, lease expiry, SHA-256 mismatch rejection, idempotency, and worker auth.
- **Frontend/Android:** Verify `npm --prefix frontend run build`, Capacitor Android sync, Blob audio playback, and object URL revocation.
- **Colab:** Dry-run with synthetic/non-sensitive test audio only; verify temp file deletion.

---

## 13. Risks and Unresolved Decisions

- **Unresolved:** Production hosting target for FastAPI + MySQL (required for Colab and Android to reach the backend over HTTPS).
- **Risk:** `Wav2Vec2CtcAlignmentProvider` English-only limitation on Tamil/code-switched recordings.
- **Risk:** Android backgrounding interrupting large audio uploads.
- **Risk:** Colab GPU quota exhaustion during testing.
