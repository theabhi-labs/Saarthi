# Phase 3 Test Report: Saarthi Desktop & UI Foundation

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `PHASE-3-TEST-REPORT` |
| **Date** | 2026-12-16 |
| **Test Frameworks** | Vitest `5.1.2` + React Testing Library `16.3.3` (`jsdom`), Pytest `8.4.2`, ESLint `9.39.5`, Prettier `3.10.3`, TypeScript `5.9.3`, Ruff `0.9.10`, MyPy `1.20.2` |

---

## 1. Automated Validation Suite Summary (`.\scripts\validate.ps1`)

| Check | Command | Scope | Result |
| :--- | :--- | :--- | :--- |
| **Frontend Lint** | `npm run lint` | Main, Preload, Renderer, Shared, Tests | **PASS** (`0` errors, `0` warnings) |
| **Frontend Format** | `npm run format:check` | All TS/TSX/HTML/CSS/JSON/MJS | **PASS** (`All matched files use Prettier code style!`) |
| **Frontend Typecheck** | `npm run typecheck` | `main`, `preload`, `renderer`, `tests` strict tsconfigs | **PASS** (`0` errors) |
| **Frontend Unit & Security Tests** | `npm test` (Vitest) | 2 files, **16 tests** | **PASS** (`16 / 16` passed) |
| **Frontend Production Build** | `npm run build` | `dist/main`, `dist/preload`, `dist/renderer` | **PASS** (`index.html` `0.45 kB`, CSS `39.01 kB`, JS `454.77 kB` / `144.21 kB` gzip) |
| **Frontend Security Audit** | `npm audit --audit-level=high` | 343 lockfile packages | **PASS** (`found 0 vulnerabilities`) |
| **Backend Lint & Format** | `ruff check .` & `ruff format --check .` | `apps/backend` (8 Python files) | **PASS** (`0` errors) |
| **Backend Typecheck** | `mypy .` | Strict typing across `app` & `tests` | **PASS** (`0` issues) |
| **Backend Tests** | `pytest` | `apps/backend/tests/test_bootstrap.py` | **PASS** (`4 / 4` passed) |
| **Backend License Audit** | `pip-licenses` | 29 Python packages | **PASS** (`0` AGPL/GPL packages) |
| **Repo & Preload Hygiene** | `python tests/infrastructure/validate_repo.py` | Secrets, `.env`, `localStorage` ban, `preload` IPC allowlist, `renderer` isolation, `main` flags | **PASS** (`[OK]`) |

---

## 2. Detailed Test Coverage Matrix

### A. Security & Electron Boundary Tests (`apps/desktop/tests/security-defaults.test.tsx` — 8 Tests)
1. Enforces `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, `webSecurity: true`, `allowRunningInsecureContent: false`, `experimentalFeatures: false`.
2. Verifies strict CSP (`script-src 'self'`, `object-src 'none'`, no `unsafe-eval`, dev `ws://` HMR only in unpackaged dev mode).
3. Verifies `resolveDevServerUrl` rejects `isPackaged=true`, `https://`, and non-loopback hosts.
4. Verifies `isAllowedNavigationTarget` blocks origin-prefix bypasses (`127.0.0.1:51739`, `127.0.0.1:5173.evil.com`), external HTTPS, and arbitrary `file://` local paths.
5. Verifies `isTrustedIpcSender` rejects `undefined`, external origins, and arbitrary `file://` frames.
6. Verifies `validatePreferencesPatch` rejects non-objects, arrays, unknown keys (`apiKey`), invalid `theme`, invalid `reducedMotionMode`, and wrong types.
7. Verifies `isAllowedExternalUrl` allows only allowlisted `https:` hosts (blocks `http:`, `file:`, `javascript:`).
8. Verifies `PreferencesStore` atomic persistence and corrupt-JSON fallback recovery in an isolated temp folder.

### B. Saarthi UI & Workflow Tests (`apps/desktop/tests/saarthi-ui.test.tsx` — 8 Tests)
1. Renders Saarthi shell, Home dashboard, and all 8 sidebar navigation items (`Home`, `Assistant`, `Conversations`, `Tasks`, `Files`, `Automations`, `Memory`, `Settings`).
2. Collapses and expands sidebar while maintaining accessible `aria-label` / `title` attributes.
3. Renders explicit `"Coming Soon (Phase 5)"` state on placeholder module views (`Memory`, etc.).
4. Exercises Chat workspace: `Shift+Enter` newline without submit, `Enter` submit to isolated `MockSaarthiChatService`, thinking visual state, simulated reply badge, `/simulate-error` error banner, and Clear confirmation dialog.
5. Cycles all 6 Voice UI visual states (`Idle`, `Listening`, `Processing`, `Speaking`, `Interrupted`, `Error`) without real audio capture.
6. Navigates all 7 Settings sections, switches `dark` -> `light` theme (`data-theme="light"`), and asserts zero API key inputs exist.
7. Completes the 5-step onboarding wizard and persists `onboardingCompleted: true`.
8. Confirms Renderer has no Node `require` and no token/Electron internals leakage.

---

## 3. Live Runtime & Resource Smoke Tests (Windows)
- **Built Production Electron App (`electron.exe .` loading `dist/renderer/index.html`):**
  - Launched cleanly (`ALIVE=True`, `4` Chromium/Electron processes), displayed window title **`Saarthi — Personal AI Operating Assistant`**, emitted zero stdout/stderr errors, and closed gracefully via `CloseMainWindow()`.
- **Unified Dev Mode (`scripts/dev.ps1 -BackendPort 18772 -VitePort 15175` from `C:\Windows\Temp`):**
  - Backend `/api/v1/health` returned `200 OK`, Vite served renderer, Electron launched cleanly (`PHASE3_DEV_READY=True`), and cleanup left `0` Electron/Python/Vite processes (`LEFTOVER Electron=0 Backend=0 Vite=0`).
  - **Measured Working Set (Dev Mode):** Electron `234.83 MB` (`4` procs), FastAPI Backend `42.25 MB` (`2` procs), Vite dev server `179.92 MB` (`2` procs). **Combined Electron + Backend = `277.08 MB`** *(within the `400 MB` Phase 1 idle target; note this is Phase 3 UI without Phase 4–8 AI/SQLite/Playwright engines).*

---

## 4. Known Test Gaps (Out of Phase 3 Scope / Future Phases)
- **Automated Playwright Electron E2E & Live IPC Roundtrip:** Clicking through the real Chromium window using Playwright Test and inspecting live `ipcMain.handle` roundtrips over actual `BrowserWindow` frames is scheduled with Playwright E2E setup in Phase 6 (`DOC-11`).
- **Automated `axe-core` Accessibility Scan:** Planned in `DOC-11`; Phase 3 verified keyboard shortcuts, ARIA roles/labels, focus rings, and theme contrast tokens manually and via Testing Library role queries.
