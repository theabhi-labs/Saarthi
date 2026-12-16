# Saarthi — Personal AI Operating Assistant

> **Current Project Stage:** Phase 5 (Voice Intelligence System) — Electron Main supervises the authenticated local FastAPI sidecar (`127.0.0.1:0`), mediating SSE Gemini chat (`gemini-3.5-flash-lite` default), Main-authoritative Push-to-Talk microphone permissions + 16 kHz PCM WAV Speech-to-Text (`GeminiSTTProvider`), and offline Windows 10/11 OneCore Text-to-Speech (`WindowsOneCoreTTSProvider` via PyWinRT) with editable transcript confirmation and unified Escape / Stop Speaking barge-in. SQLite memory persistence and automation tools remain in Phases 6–8.

**Saarthi** *(originally codenamed JARVIS in Phase 1–2 planning records)* is a production-oriented Windows 10/11 desktop AI assistant designed for natural English, Hindi, and Hinglish interaction, transparent local-first long-term memory, and user-approved multi-step task execution (`docs/01-PRODUCT-VISION.md`).

## Repository Structure

```text
Saarthi/
├── apps/
│   ├── desktop/               # Electron Main, Preload (window.saarthiDesktop) & React/TS UI
│   └── backend/               # Local Python 3.12 + FastAPI sidecar (127.0.0.1)
├── packages/
│   └── shared-contracts/      # Reserved for OpenAPI <-> TypeScript contract sync
├── scripts/                   # Windows PowerShell dev & validation scripts
├── tests/                     # Infrastructure-level repo hygiene & boundary validation
├── docs/                      # Phase 1 blueprint, ADRs, Phase 2 & Phase 3 docs
├── .github/workflows/         # GitHub Actions CI (Windows)
├── .env.example               # Non-secret root environment template
├── .editorconfig
├── .gitignore
├── CONTRIBUTING.md
└── LICENSE                    # Commercial license pending owner decision
```

## Quick Start (Windows 10/11)

### Prerequisites
- Windows 10 (21H2+) or Windows 11 (64-bit)
- **Node.js 22.x** (`npm` 10+)
- **Python 3.12.x** (64-bit, accessible via `py -3.12`)
- **Git**

### 1. Install Dependencies
```powershell
# Frontend (apps/desktop)
cd apps\desktop
npm ci

# Backend (apps/backend)
cd ..\backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
```

### 2. Run Full Validation
```powershell
.\scripts\validate.ps1
```

### 3. Launch Development Environment
```powershell
.\scripts\dev.ps1
```

## Documentation Index
- **Phase 1 Blueprint & ADRs:** `docs/01-PRODUCT-VISION.md` through `docs/14-RISK-REGISTER-AND-OPEN-QUESTIONS.md`, `docs/adr/`
- **Phase 2 Infrastructure & Audit:** [PHASE-2-IMPLEMENTATION-REPORT.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/PHASE-2-IMPLEMENTATION-REPORT.md), [PHASE-2-INDEPENDENT-AUDIT-REPORT.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/PHASE-2-INDEPENDENT-AUDIT-REPORT.md)
- **Phase 3 Desktop & UI Foundation:**
  - [Phase 3 Implementation Plan](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-3/PHASE-3-IMPLEMENTATION-PLAN.md)
  - [Phase 3 Architecture Decisions](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-3/PHASE-3-ARCHITECTURE-DECISIONS.md)
  - [Phase 3 Test Report](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-3/PHASE-3-TEST-REPORT.md)
  - [Phase 3 Implementation Report](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-3/PHASE-3-IMPLEMENTATION-REPORT.md)
- **Phase 4 AI Brain Integration:**
  - [Phase 4 Implementation Plan](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-4/PHASE-4-IMPLEMENTATION-PLAN.md)
  - [Phase 4 Architecture Decisions](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-4/PHASE-4-ARCHITECTURE-DECISIONS.md)
  - [Phase 4 Security Report](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-4/PHASE-4-SECURITY-REPORT.md)
  - [Phase 4 Test Report](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-4/PHASE-4-TEST-REPORT.md)
  - [Phase 4 Implementation Report](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-4/PHASE-4-IMPLEMENTATION-REPORT.md)
  - [Gemini Configuration Guide](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-4/GEMINI-CONFIGURATION.md)
- **Phase 5 Voice Intelligence System:**
  - [Phase 5 Architecture Decisions](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-5/PHASE-5-ARCHITECTURE-DECISIONS.md)
  - [Phase 5 Implementation Plan](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-5/PHASE-5-IMPLEMENTATION-PLAN.md)
  - [Phase 5 Implementation Report](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-5/PHASE-5-IMPLEMENTATION-REPORT.md)
  - [Phase 5 Security Report](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-5/PHASE-5-SECURITY-REPORT.md)
  - [Phase 5 Test Report](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/phase-5/PHASE-5-TEST-REPORT.md)
- **Setup & Reference:**
  - [Development Setup Guide](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/DEVELOPMENT-SETUP.md)
  - [Development Commands](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/DEVELOPMENT-COMMANDS.md)
  - [Environment Configuration](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/ENVIRONMENT-CONFIGURATION.md)
  - [Dependency Register](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/DEPENDENCY-REGISTER.md)
