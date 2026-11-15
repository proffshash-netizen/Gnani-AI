# LUGIA — Personal Voice-to-Action Safety Assistant

LUGIA analyses real, consented voice recordings, identifies spoken claims and
requested actions, tracks conversation events, evaluates available evidence and
applies safety policies to recommend whether the user should proceed cautiously,
verify independently, refuse or treat the situation as insufficient evidence.

---

## Repository Layout

```
LUGIA/
├── .gitignore
├── .env.example              # Template — copy to backend/.env and fill in values
├── README.md
├── frontend/                 # React + Vite + TypeScript
│   ├── .env.local            # VITE_API_BASE_URL=http://localhost:8000/api/v1
│   ├── src/
│   │   ├── api/              # Axios API client & typed endpoints
│   │   ├── pages/            # UploadPage (with Consent), RecordingDetailPage
│   │   └── App.tsx           # React Router
└── backend/                  # Python + FastAPI
    ├── pytest.ini            # Pytest configuration
    ├── main.py               # FastAPI entry point with /api/v1 routes
    ├── requirements.txt
    ├── alembic/              # Database migration versions
    │   └── versions/
    │       ├── 001_recordings_transcriptions.py
    │       └── 002_create_consents.py
    ├── app/
    │   ├── config.py         # Pydantic settings
    │   ├── database.py       # Async SQLAlchemy engine
    │   ├── models/           # Consent, Recording, Transcription
    │   ├── schemas/          # Pydantic schemas
    │   ├── services/         # Storage security service
    │   └── routers/          # /api/v1/health, /api/v1/recordings
    └── tests/                # Automated pytest test suite
```

---

## Prerequisites

| Tool | Version tested |
|------|---------------|
| Node.js | ≥ 20 |
| npm | ≥ 10 |
| Python | 3.12 |
| PostgreSQL | 14+ (server must be running and accessible) |

---

## Environment Setup

### 1. Create the backend `.env`

```bash
cp .env.example backend/.env
```

Ensure `backend/.env` has:

| Variable | Description |
|----------|-------------|
| `DATABASE_URL` | Full asyncpg URL: `postgresql+asyncpg://user:pass@host:port/dbname` |
| `UPLOAD_DIR` | Local storage directory (e.g. `./uploads`) |
| `APP_ENV` | `development` or `production` |
| `CORS_ORIGINS` | `["http://localhost:5173"]` |
| `GNANI_API_KEY` | (Reserved for future speech integration phase) |
| `GNANI_API_BASE_URL` | (Reserved for future speech integration phase) |

### 2. Database Migrations

When PostgreSQL is running:

```bash
cd backend
python -m alembic upgrade head
```

---

## Running the Application

### Backend

```bash
cd backend
python -m pip install -r requirements.txt
python -m uvicorn main:app --reload --port 8000
```

- API Base: http://localhost:8000/api/v1/
- Health check: http://localhost:8000/api/v1/health
- Swagger Docs: http://localhost:8000/docs

### Running Backend Tests

```bash
cd backend
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; python -m pytest -p asyncio tests
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

- Application URL: http://localhost:5173

---

## Security & Privacy Architecture

1. **Explicit Consent Enforced**:
   - `Consent` ORM model records explicit consent, timestamp, purpose, and consent statement.
   - The upload endpoint `/api/v1/recordings/upload` rejects any submission where `consent_given` is not explicitly confirmed (`HTTP 400`).
2. **Server-Generated Filenames**:
   - Client-provided filenames are never used on disk. Files are written using randomly generated UUIDs (`uuid.uuid4().hex`) to prevent collisions and overwrites.
3. **Safe File Format Mapping**:
   - Audio extensions (`.wav`, `.mp3`, `.m4a`, `.ogg`, `.webm`, `.flac`) are strictly determined by validated server-side MIME type mapping, never from client-controlled file extensions.
4. **Path Traversal Prevention**:
   - All destination paths are verified with `Path.resolve().relative_to(base_dir)`. Any directory traversal attempt is immediately rejected.
5. **Private Local Audio Storage**:
   - Audio files stored under `UPLOAD_DIR` are **never** mounted or exposed via public static HTTP routes.
6. **Git Exclusion**:
   - `.gitignore` strictly excludes all `.env` files and `uploads/` directory to prevent leaking credentials or recorded voice data.
