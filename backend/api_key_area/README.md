# Gnani API Credentials Configuration

This directory (`backend/api_key_area/`) is a dedicated, local-only storage area for your official Gnani AI credentials (supporting STT and TTS scopes).

## Instructions for Local Setup

1. **Enter Your API Key**:
   Open `backend/api_key_area/gnani_credentials.env` in your local editor.
   Add your newly issued Gnani API key:
   ```env
   GNANI_API_KEY=your_actual_gnani_api_key_here
   GNANI_STT_ENABLED=true
   GNANI_TTS_ENABLED=false
   ```

2. **Security & Privacy Rules**:
   - `gnani_credentials.env` is **strictly excluded** from version control in `.gitignore`.
   - Never commit or push `gnani_credentials.env` to GitHub or any public repository.
   - Do not share this key in chat logs, issues, or pull requests.
   - The backend loads this file directly from the filesystem using server-side environment loading.
   - The API key is **never** exposed via frontend routes, REST API endpoints, browser storage, or logging statements.
   - Only keep authorized credentials in this file.

## Configuration Fallback Behavior

- If `GNANI_STT_ENABLED=true` is set here, it enables `gnani_prisma_enabled` in the backend service.
- If `GNANI_TTS_ENABLED=true` is set here, it enables `gnani_timbre_enabled` in the backend service.
- The `GNANI_API_KEY` configured here provides the primary authentication key (`X-API-Key-ID`) for outbound Gnani calls (such as Prisma v3.0 STT).
- Existing variables in `backend/.env` remain functional and take precedence if explicitly specified.
