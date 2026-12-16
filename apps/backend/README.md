# JARVIS Backend (`apps/backend`)

Local Python 3.12 + FastAPI sidecar environment (Phase 2 infrastructure setup).

## Architecture Boundaries
- `app/main.py` — Minimal Phase 2 FastAPI entry point exposing `/api/v1/health` only.
- `app/core/` — Non-secret loopback configuration baseline.
- `app/api/`, `app/services/`, `app/infrastructure/` — Reserved for Phases 3–6 (no AI, DB, or tools implemented yet).

## Setup & Validation (run inside `apps/backend`)
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\mypy.exe .
.\.venv\Scripts\pytest.exe
```
