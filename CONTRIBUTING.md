# Contributing to JARVIS

Thank you for contributing to **JARVIS**. Please follow the architectural boundaries, security baselines, and workflow standards documented in `/docs`.

## 1. Phase Discipline & Architecture Boundaries
- Respect the active development phase (`docs/13-COMPLETE-12-PHASE-ROADMAP.md`).
- Preserve strict process and privilege boundaries (`docs/04-SYSTEM-ARCHITECTURE.md`, `ADR-002`, `ADR-005`):
  - **Renderer (`apps/desktop/src/renderer`)**: Untrusted UI layer only. Never import Node/Electron modules, store secrets, or communicate directly with FastAPI.
  - **Preload (`apps/desktop/src/preload`)**: Narrow, strictly typed `contextBridge` API only. Never expose raw `ipcRenderer` or generic HTTP proxies.
  - **Electron Main (`apps/desktop/src/main`)**: Exclusively holds the runtime backend bearer token and supervises the Python sidecar.
  - **Backend (`apps/backend`)**: Loopback-only (`127.0.0.1`) FastAPI modular monolith.

## 2. Branching & Commit Conventions
We follow **Conventional Commits**:
- `feat(<scope>): ...` — New feature (e.g., `feat(desktop): add tray skeleton`)
- `fix(<scope>): ...` — Bug fix
- `chore(<scope>): ...` — Tooling, dependency, or CI updates
- `docs(<scope>): ...` — Documentation updates
- `security(<scope>): ...` — Security controls or policy fixes
- `test(<scope>): ...` — Test additions or fixes

Common scopes: `desktop`, `backend`, `contracts`, `ci`, `scripts`, `docs`.

## 3. Pre-PR Quality Checklist
Run the full local validation script before opening a pull request:
```powershell
.\scripts\validate.ps1
```
All pull requests must pass:
- Frontend ESLint, Prettier format check, TypeScript strict check, Vitest, and Vite/tsc build.
- Python Ruff lint/format check, MyPy strict check, Pytest, and third-party license audit (no AGPL dependencies).
- Zero committed `.env` files, secrets, local databases, or browser profiles.
