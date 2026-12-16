# Phase 3 Implementation Plan: Saarthi Desktop Application & UI Foundation

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `PHASE-3-IMPLEMENTATION-PLAN` |
| **Product Name** | **Saarthi** — *Your Personal AI Operating Assistant* |
| **Phase** | Phase 3: Desktop Application & UI Foundation |
| **Date** | 2026-12-16 |
| **Status** | Pre-Implementation Plan |

---

## 1. Existing Infrastructure Assessment

Inspection of the Phase 1 blueprint (`docs/01-*` through `docs/14-*`, `docs/adr/*`) and Phase 2 repository implementation confirms:
- **Desktop Foundation (`apps/desktop`):** Electron `45.7.0`, React `19.3.1`, TypeScript `5.9.3` (strict across 4 `tsconfig.*.json` targets), Vite `6.4.6`, ESLint `9.39.5`, Prettier `3.10.3`, and Vitest `5.1.2` are installed and passing (`0` npm audit vulnerabilities).
- **Security Baseline Already Built:** `apps/desktop/src/main/security.ts` implements `getMainWindowWebPreferences()` (`contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, `webSecurity: true`), `resolveDevServerUrl()`, `getRendererCspPolicy()`, and `isAllowedNavigationTarget()`. `apps/desktop/src/preload/index.ts` exposes only a narrow `contextBridge` API.
- **Backend Baseline (`apps/backend`):** Python `3.12.4`, FastAPI `0.115.14`, Pydantic `2.14.4`, and Uvicorn `0.34.3` expose `GET /api/v1/health` strictly on `127.0.0.1` (used honestly by Electron Main for System Status checks without fabricating AI availability).
- **Gaps / Legacy References Found:**
  - User-facing titles, `README.md`, `apps/desktop/package.json` description, `src/renderer/index.html`, and `src/main/index.ts` currently reference `JARVIS` instead of **Saarthi**.
  - `tailwindcss`, `zustand`, `framer-motion`, and `lucide-react` (approved in Phase 1 `05-TECHNOLOGY-STACK.md` and Phase 3 requirements) are not yet installed in `apps/desktop`.
  - Electron Main currently lacks single-instance lock, IPC sender/payload validation handlers, non-secret UI preferences persistence, safe external-link handling, and Main-mediated backend health probing.
  - `tests/infrastructure/validate_repo.py` references `window.jarvisDesktop` / `preload/index.ts` checks and must remain aligned when updating the Preload namespace to `window.saarthiDesktop`.

---

## 2. Architecture Decisions & Unresolved Phase 1 Checks

1. **Branding Transition Strategy:**
   - Update all user-facing UI text, window titles, HTML title, Preload API namespace (`window.saarthiDesktop`), and root `README.md` to **Saarthi**.
   - Preserve historical Phase 1 and Phase 2 documents (`docs/01-*`–`14-*`, `docs/PHASE-1-*`, `docs/PHASE-2-*`) verbatim as historical architectural records, and avoid breaking internal Phase 2 Python package/env prefixes (`JARVIS_BACKEND_*`) unless needed in later backend phases.
2. **UI State & Persistence Boundary (`Section 8`):**
   - **Persisted via Electron Main (`%APPDATA%/.../ui-preferences.json`):** Non-sensitive UI preferences ONLY (`sidebarCollapsed`, `theme`, `reducedMotionMode`, `onboardingCompleted`, `closeToTray`).
   - **Never Persisted in `localStorage` or Disk:** Mock conversations, API keys, or secrets. Chat session messages live purely in ephemeral Zustand memory for Phase 3 (`MockSaarthiChatService`).
3. **Visual Design & 8 GB RAM Constraint (`ADR-001`):**
   - Do **not** install `three` or `@react-three/fiber`. Build the Saarthi Voice Orb using lightweight CSS + SVG layers with zero continuous `requestAnimationFrame` timers when idle or when `prefers-reduced-motion` is enabled.
   - Maintain a single Electron `BrowserWindow` with `#070b14` initial background color to prevent startup white flash.
4. **Unresolved Phase 1 Owner Decisions (`OQ-01`–`OQ-04`):**
   - Remain strictly unresolved (`PENDING OWNER APPROVAL`). Phase 3 Onboarding and Settings (`AI Providers`, `Voice`, `Privacy`, `Permissions`) do **not** prompt for API keys or assume BYOK vs. subscription billing.

---

## 3. UI Component & Module Plan (`apps/desktop/src/renderer/`)

- `styles/`: `tokens.css` (dark-first navy/charcoal + cyan/electric-blue tokens + light theme overrides), `index.css` (Tailwind v4 + accessible focus rings + reduced-motion utilities).
- `types/`: Domain interfaces for navigation (`NavSection`), chat (`ChatMessage`, `ChatError`), voice visual states (`VoiceVisualState`), preferences (`UiPreferences`), and Preload bridge (`SaarthiDesktopApi`).
- `services/`:
  - `desktopBridge.ts`: Typed wrapper around `window.saarthiDesktop` with safe fallback in non-Electron test environments.
  - `chatService.ts`: `ChatAssistantService` interface + isolated `MockSaarthiChatService` (explicitly labeled simulated responses; replaceable by Main-mediated FastAPI SSE in Phase 4 without touching components).
- `stores/`:
  - `useAppStore.ts`: Zustand store for active section, preferences hydration/updates, backend health status, and onboarding modal state.
  - `useChatStore.ts`: Ephemeral chat session store (`messages`, `isThinking`, `error`, `sendMessage`, `clearConversation`).
- `components/`:
  - `layout/`: `AppShell.tsx`, `TopBar.tsx`, `StartupErrorBoundary.tsx`.
  - `navigation/`: `Sidebar.tsx` (collapsible, keyboard-navigable, 8 sections: `Home`, `Assistant`, `Conversations`, `Tasks`, `Files`, `Automations`, `Memory`, `Settings`).
  - `dashboard/`: `HomeDashboard.tsx` (welcome banner, Saarthi identity/status, quick chat input, quick action cards, clearly labeled demo recent conversations/tasks overview, and honest System Status checking FastAPI `/api/v1/health`).
  - `chat/`: `ChatWorkspace.tsx`, `MessageList.tsx`, `MessageBubble.tsx`, `ChatComposer.tsx` (`Enter` send, `Shift+Enter` newline, auto-scroll, empty/thinking/error states, Clear with confirmation).
  - `assistant/` & `features/voice-ui/`: `SaarthiOrb.tsx` (lightweight SVG/CSS orb), `VoiceUiPanel.tsx` (visual state selector for `Idle`, `Listening`, `Processing`, `Speaking`, `Interrupted`, `Error`, clearly labeled *Visual Simulation Only*).
  - `settings/`: `SettingsView.tsx` (`General`, `Appearance`, `AI Providers (Placeholder)`, `Voice (Placeholder)`, `Privacy`, `Permissions`, `About Saarthi`).
  - `common/`: `ConfirmDialog.tsx`, `EmptyState.tsx`, `FeaturePlaceholderCard.tsx`, `StatusBanner.tsx`, `ModuleComingSoonView.tsx`.
- `features/onboarding/`: `OnboardingModal.tsx` (5-step skippable onboarding: Welcome, Overview, Appearance/Motion preferences, Privacy & Permissions expectations, Finish).

---

## 4. File / Folder Changes Planned

- **Modified:**
  - `apps/desktop/package.json` & `package-lock.json` (add `tailwindcss`, `@tailwindcss/vite`, `zustand`, `framer-motion`, `lucide-react`).
  - `apps/desktop/vite.config.ts`, `apps/desktop/tsconfig.*.json` (add Tailwind Vite plugin + clean renderer path aliases if needed).
  - `apps/desktop/src/main/security.ts`, `apps/desktop/src/main/index.ts` + new `src/main/ipc.ts`, `src/main/preferences.ts`, `src/main/backendHealth.ts`.
  - `apps/desktop/src/preload/index.ts` (narrow typed `window.saarthiDesktop` methods).
  - `apps/desktop/src/renderer/*` (Saarthi shell & UI).
  - `apps/desktop/tests/*` (expanded Electron security, IPC validation, and UI tests).
  - `tests/infrastructure/validate_repo.py` (align with `saarthiDesktop` + enforce zero `localStorage` secret persistence patterns).
  - `README.md` (Saarthi branding).
- **Created Documentation:**
  - `docs/phase-3/PHASE-3-IMPLEMENTATION-PLAN.md` *(this file)*
  - `docs/phase-3/PHASE-3-ARCHITECTURE-DECISIONS.md`
  - `docs/phase-3/PHASE-3-TEST-REPORT.md`
  - `docs/phase-3/PHASE-3-IMPLEMENTATION-REPORT.md`

---

## 5. Security Considerations

1. **Zero-Trust Renderer Maintained (`NFR-010`, `NFR-016`):** `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, `webSecurity: true`, strict CSP.
2. **IPC Hardening (`src/main/ipc.ts`):**
   - Validate `event.senderFrame?.url` against approved dev/bundled origin on every `ipcMain.handle`.
   - Validate every IPC payload with explicit TypeScript runtime guards (reject unknown keys, out-of-range enums, invalid URLs).
   - Expose **no** generic `ipcRenderer`, no arbitrary URL fetcher, no filesystem path reads/writes from Renderer, and no backend bearer tokens.
3. **Safe External Links:** `openExternalSafe` permits only explicit `https:` allowlisted URLs (e.g., documentation/repo links when applicable) via Electron `shell.openExternal`; all `window.open` and arbitrary `will-navigate` remain blocked.

---

## 6. Testing Strategy & Known Limitations

- **Vitest + React Testing Library:** Cover shell rendering, collapsible sidebar + 8 destinations, Home quick-launch, Chat composer (`Enter` vs `Shift+Enter`), mock service isolation, empty/loading/error states, Clear confirmation, Voice UI 6-state switching, Settings 7 sections + theme toggle, Onboarding skip/complete, and Main IPC security/validation unit tests.
- **Validation Gate:** `.\scripts\validate.ps1` (ESLint, Prettier, `tsc --noEmit`, Vitest, Vite/tsc build, `npm audit`, Ruff, MyPy, Pytest, `pip-licenses`, `validate_repo.py`).
- **Known Phase 3 Limitations:** AI chat is mock-only; Voice UI has zero microphone/TTS I/O; `Conversations`, `Tasks`, `Files`, `Automations`, and `Memory` are placeholder navigation destinations; SQLite database (`jarvis.db`/`saarthi.db`) is not created until Phase 5.

---

## 7. Phase 3 Acceptance Criteria Mapping
Directly tracks all 15 criteria in the Phase 3 Master Plan: functional Saarthi Electron launch, hybrid UI design, Home dashboard, 8-item collapsible sidebar, isolated mock chat, 6-state visual Voice UI, 7-section Settings UI, skippable Onboarding, intact Main/Preload/Renderer security boundaries, Phase 2 infra green, passing tests & production build, complete `docs/phase-3/*` reports, zero out-of-scope AI/automation code, and zero unresolved critical security issues.
