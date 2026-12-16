# Development Setup & Troubleshooting Guide (Phase 2)

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P2-SETUP` |
| **Target OS** | Windows 10 (64-bit, 21H2+) & Windows 11 (64-bit) |
| **Baseline Hardware** | 8 GB RAM (Ryzen 5 / Core i5 class or equivalent), SSD |

---

## 1. Prerequisites

| Tool | Required Version | Rationale |
| :--- | :--- | :--- |
| `Node.js` | `22.x` LTS | Matches Vite 6, ESLint 9 & Electron 45 dev runtime |
| **Python** | `3.12.x` (64-bit) | Stable Windows binary wheels for FastAPI/Pydantic v2, `google-genai`, and upcoming Phase 6–8 `playwright`/`pywinauto` (`05-TECHNOLOGY-STACK.md`) |
| **Git** | `2.40+` | Version control & local line-ending hygiene |
| **PowerShell** | Windows PowerShell 5.1+ | Built into Windows 10/11; used by `scripts/*.ps1` |

> [!NOTE]
> **No Docker or Global Dependencies Required:** Keeping the dev setup native to a local `.venv` and `apps/desktop/node_modules` avoids heavy container/VM RAM overhead on 8 GB Windows machines.

---

## 2. Step-by-Step Local Setup

### Step 1: Verify Toolchains
```powershell
node --version
npm --version
py -3.12 --version
```

### Step 2: Frontend Setup (`apps/desktop`)
```powershell
cd apps\desktop
npm ci
```
*(Use `npm ci` to install exact versions from `package-lock.json`.)*

### Step 3: Backend Setup (`apps/backend`)
```powershell
cd apps\backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
```

### Step 4: Verify Everything Passes
From the repository root (or any working directory):
```powershell
.\scripts\validate.ps1
```

---

## 3. Troubleshooting (Windows)

| Symptom | Likely Cause | Resolution |
| :--- | :--- | :--- |
| `Running scripts is disabled on this system` in PowerShell | Restricted ExecutionPolicy | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` or invoke `powershell -ExecutionPolicy Bypass -File .\scripts\validate.ps1`. |
| `py -3.12` not found | Multiple/different Python installs or launcher disabled | Install Python 3.12 (64-bit) from python.org with `py` launcher enabled, or pass full Python 3.12 path when creating `.venv`. |
| `EADDRINUSE` on port `8765` or `5173` | Previous dev process still running | Close orphaned `uvicorn`/`node` processes or pass `-BackendPort` / `-VitePort` to `scripts\dev.ps1`. |
| `electron` binary failed to download during `npm ci` | Corporate proxy or interrupted download | Clear npm cache (`npm cache clean --force`) and re-run `npm ci`, or run `node node_modules/electron/install.js` inside `apps/desktop`. |
| Electron exits immediately with no window when launched from IDE terminal | Inherited `ELECTRON_RUN_AS_NODE=1` environment variable | `scripts/dev.ps1` and `scripts/dev-frontend.ps1` clear `ELECTRON_RUN_AS_NODE` automatically; if invoking `electron.exe` manually, run `Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue` first. |
| OneDrive file locking during `npm ci` / `.venv` creation | Workspace inside OneDrive sync folder | Pause OneDrive syncing temporarily during heavy `node_modules`/`.venv` writes, or relocate working clone outside OneDrive for best I/O speed. |
