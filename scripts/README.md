# Development Scripts (`scripts/`)

Location-independent PowerShell scripts for Windows 10/11 development:

- `dev.ps1` — Launches FastAPI backend (`127.0.0.1:8765`), Vite renderer (`127.0.0.1:5173`), and Electron desktop shell as separate processes with health readiness checks and graceful process-tree cleanup.
- `dev-frontend.ps1` — Launches Vite + Electron only.
- `dev-backend.ps1` — Launches FastAPI backend (`--reload`) only.
- `validate.ps1` — Runs all frontend checks, backend checks, license audit, and repository hygiene/secret scans.

See `docs/DEVELOPMENT-COMMANDS.md` for usage details.
