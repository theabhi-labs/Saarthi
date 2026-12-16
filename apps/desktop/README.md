# JARVIS Desktop (`apps/desktop`)

Electron + React + TypeScript desktop shell environment (Phase 2 infrastructure setup).

## Architecture Boundaries
- `src/main/` — Electron Main process (owns future backend bearer token and sidecar lifecycle).
- `src/preload/` — Restricted `contextBridge` preload script (`window.jarvisDesktop`). Never exposes raw `ipcRenderer`, Node modules, or backend tokens.
- `src/renderer/` — Sandboxed React + Vite UI (`contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`).

## Commands (run inside `apps/desktop`)
```powershell
npm ci
npm run lint
npm run format:check
npm run typecheck
npm test
npm run build
```
