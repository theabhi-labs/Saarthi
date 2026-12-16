# Development Commands Reference (Phase 2)

All PowerShell scripts in `scripts/` resolve the repository root dynamically from `$PSScriptRoot` and can be executed from **any** working directory.

---

## 1. Unified & Process Launchers

| Command | Purpose |
| :--- | :--- |
| `.\scripts\dev.ps1` | Starts FastAPI (`127.0.0.1:8765`), waits for `/api/v1/health`, builds Electron Main/Preload, starts Vite (`127.0.0.1:5173`), launches Electron, and cleans up all child process trees on exit. |
| `.\scripts\dev-backend.ps1` | Starts only the FastAPI backend with `--reload` on `127.0.0.1:8765`. |
| `.\scripts\dev-frontend.ps1` | Builds Electron Main/Preload, starts Vite, and launches Electron only. |

---

## 2. Full Validation Suite

```powershell
.\scripts\validate.ps1
```
Runs sequentially and stops on first failure:
1. Frontend ESLint (`npm run lint`)
2. Frontend Prettier check (`npm run format:check`)
3. Frontend TypeScript strict check (`npm run typecheck`)
4. Frontend Vitest suite (`npm test`)
5. Frontend build (`npm run build`)
6. Backend Ruff lint (`ruff check .`)
7. Backend Ruff format check (`ruff format --check .`)
8. Backend MyPy strict check (`mypy .`)
9. Backend Pytest (`pytest`)
10. Backend third-party license check (`pip-licenses`, rejecting AGPL)
11. Infrastructure & zero-secret hygiene check (`tests/infrastructure/validate_repo.py`)

---

## 3. Individual Component Commands

### Frontend (`apps/desktop`)
```powershell
npm run lint          # ESLint strict TypeScript + React Hooks
npm run format        # Auto-format with Prettier
npm run format:check  # Check formatting without modifying files
npm run typecheck     # Strict tsc --noEmit across main, preload, renderer, tests
npm test              # Vitest unit tests
npm run build         # Compile main + preload + Vite renderer bundle
```

### Backend (`apps/backend`)
```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m mypy .
.\.venv\Scripts\python.exe -m pytest
```
