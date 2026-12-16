# ADR-001: Desktop Framework Selection (Electron vs. Tauri v2 vs. WinUI 3)

| Metadata | Value |
| :--- | :--- |
| **ADR ID** | `ADR-001` |
| **Status** | Proposed (Provisional Acceptance with Phase 3 RAM Gate) |
| **Date** | 2026-12-16 |
| **Impacted Requirements** | `NFR-001`, `NFR-002`, `NFR-003`, `NFR-006`, `NFR-010`, `NFR-030`, `NFR-031` |

---

## 1. Context
JARVIS is a commercial Windows 10/11 desktop assistant featuring streaming chat, real-time voice visualization, interactive task/approval cards, a Memory Inspector, and optional 3D visual elements (Three.js / React Three Fiber). A primary design constraint is smooth everyday operation on an **8 GB RAM** Windows machine alongside a browser and productivity apps.

## 2. Considered Options

### Option A: Electron + React + TypeScript (+ Tailwind, Zustand, Framer Motion, Gated Three.js)
- **Pros:**
  - Mature desktop ecosystem (system tray, global shortcuts, auto-updater, Electron Builder, Playwright Test support).
  - Consistent Chromium rendering across Windows 10 and Windows 11 (eliminates WebView2 runtime version fragmentation).
  - Same TypeScript mental model and tooling across UI, Preload, Main, and E2E tests.
- **Cons:**
  - Ships bundled Chromium + Node.js, increasing baseline idle RAM (~200–350 MB) and installer size (~100–140 MB before Python sidecar).
  - Three.js / WebGL adds extra GPU/RAM usage if left continuously rendering.

### Option B: Tauri v2 + React + TypeScript (Rust Shell + Windows WebView2)
- **Pros:**
  - Dramatically lower idle shell RAM (~50–100 MB) and tiny shell binary size (~10–15 MB) by reusing Windows WebView2.
  - Strong Rust security primitives.
- **Cons:**
  - Introduces a third systems language (**Rust**) alongside TypeScript and Python, increasing team maintenance and debugging complexity for Windows tray/hotkey/sidecar lifecycle edges.
  - WebView2 availability/version behavior on older Windows 10 machines requires fallback/bootstrapper handling.
  - Less mature Playwright E2E desktop harness compared to Electron's native CDP/Playwright support.

### Option C: Native WinUI 3 / WPF (.NET / C#)
- **Pros:** Native Windows look and low RAM footprint.
- **Cons:** Gives up React/Tailwind/Framer Motion/Three.js UI velocity; XAML/WinUI 3 learning curve and packaging friction; diverges completely from the provisional stack.

## 3. Decision
**Provisionally accept Option A (Electron + React + TypeScript)** as the desktop shell, **subject to three mandatory engineering constraints and a Phase 3 memory benchmark gate**:
1. **Strict Single-Window & Process Hygiene:** Maintain one hidden-on-close `BrowserWindow` (minimize to tray rather than spawning auxiliary Electron windows). Disable unused Chromium features and renderer background timers when hidden.
2. **Gated Three.js / 3D Visualizer:** Three.js / React Three Fiber must **not** run continuously on 8 GB machines or when `prefers-reduced-motion` is enabled. Provide a lightweight 2D SVG/Canvas visualizer as the default on `<= 8 GB` RAM systems, activating 3D only on opt-in and only while the window is visible.
3. **Phase 3 Contingency Gate:** In Phase 3 (Desktop Shell Foundation), measure idle Electron + Python FastAPI working set on an 8 GB Windows 10/11 VM/machine. If combined idle RAM exceeds the `500 MB` hard ceiling (`NFR-001`) after Chromium flag tuning, **escalate an ADR review to migrate the shell to Tauri v2** (the React + TypeScript UI and Python FastAPI backend remain 100% reusable).

## 4. Consequences
- **Positive:** Fastest path to a polished, accessible commercial UI with unified TypeScript + Playwright E2E testing; renderer remains strictly sandboxed (`contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`).
- **Negative / Risk:** Larger installer download (~250+ MB combined with Python sidecar before Playwright) and tighter RAM discipline required throughout development.
