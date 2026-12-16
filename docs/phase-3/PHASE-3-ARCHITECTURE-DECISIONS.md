# Phase 3 Architecture Decisions: Saarthi Desktop & UI Foundation

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `PHASE-3-ARCHITECTURE-DECISIONS` |
| **Date** | 2026-12-16 |
| **Product Identity** | **Saarthi** — Your Personal AI Operating Assistant |

---

## 1. Branding & Legacy Reference Policy
- **Decision:** All user-facing titles, labels, Preload API namespace (`window.saarthiDesktop`), IPC channel prefixes (`saarthi:*`), UI copy, root `README.md`, and `apps/desktop/package.json` (`@saarthi/desktop`) use **Saarthi**.
- **Historical Preservation:** Phase 1 blueprint documents (`docs/01-*`–`14-*`, `docs/adr/*`) and Phase 2 audit records (`docs/PHASE-1-*`, `docs/PHASE-2-*`) remain untouched so audit history is preserved. Internal Phase 2 Python package/env prefixes (`JARVIS_BACKEND_*`, `jarvis-backend`) remain unchanged in Phase 3 to avoid unnecessary backend churn.

## 2. Electron Main, Preload & Renderer Boundary
- **Decision:** Keep `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, `webSecurity: true`, and origin-checked `IPC_CHANNELS` (`src/shared/contracts.ts`).
- **Preload Scope (`src/preload/index.ts`):** Exposes only typed domain methods under `window.saarthiDesktop` (`app`, `preferences`, `onboarding`, `system.checkBackendHealth`, `windowControls`). Does not expose raw `ipcRenderer`, generic channel invocation, Node globals, filesystem paths, or backend bearer tokens.
- **Main-Mediated Backend Probe (`src/main/backendHealth.ts`):** Renderer never contacts `127.0.0.1:8765` directly; Electron Main performs loopback HTTP `/api/v1/health` checks and returns sanitized `BackendHealthStatus`.

## 3. State Management & Persistence Split
- **Decision:** Separate **persisted non-sensitive UI preferences** from **ephemeral session state**:
  - **Electron `userData/ui-preferences.json` (`src/main/preferences.ts`):** Stores `sidebarCollapsed`, `theme`, `reducedMotionMode`, `onboardingCompleted`, and `closeToTray` via atomic write-and-rename with strict schema validation (`validatePreferencesPatch`).
  - **Zustand In-Memory Only (`useChatStore.ts`):** Holds Phase 3 mock chat messages, thinking state, and errors in volatile RAM only. Never writes mock conversations to disk or `localStorage`.
  - **No `localStorage`:** Enforced statically by `tests/infrastructure/validate_repo.py`.

## 4. Visual Stack & 8 GB RAM Discipline (`ADR-001`)
- **Decision:** Install `tailwindcss` (`4.3.5`), `@tailwindcss/vite` (`4.3.5`), `zustand` (`5.1.0`), `framer-motion` (`15.0.3`), and `lucide-react` (`1.92.0`). Explicitly **omit** `three` and `@react-three/fiber`.
- **Saarthi Orb (`SaarthiOrb.tsx`):** Built with pure SVG + CSS gradients + restrained `framer-motion` scale transitions wrapped in `<MotionConfig reducedMotion="...">`, with zero background timers or WebGL contexts.

## 5. Isolated Mock Chat Boundary
- **Decision:** All chat turns invoke `ChatAssistantService` (`src/renderer/services/chatService.ts`), implemented in Phase 3 by `MockSaarthiChatService`. Every simulated reply is explicitly labeled `[Simulated Phase 3 Preview]` and can be swapped in Phase 4 for Main-mediated FastAPI SSE without refactoring React chat components.
