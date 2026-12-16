# Architecture Decision Records (ADRs)

This directory contains the Architecture Decision Records for **JARVIS**. Each ADR captures the context, evaluated options, trade-offs, decision, and consequences for foundational architectural choices made in Phase 1.

## Index

| ID | Title | Status | Summary |
| :--- | :--- | :--- | :--- |
| **[ADR-001](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/adr/ADR-001-desktop-framework.md)** | Desktop Framework Selection | Proposed (Provisional Acceptance) | Electron + React + TypeScript with strict 8 GB RAM guardrails and 2D fallback for Three.js; Tauri v2 kept as contingency if RAM target fails. |
| **[ADR-002](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/adr/ADR-002-backend-architecture.md)** | Local Backend Sidecar Architecture | Proposed (Accepted — Amended) | Single local Python + FastAPI sidecar bound to `127.0.0.1` with ephemeral port and per-launch bearer token held exclusively in Electron Main (`Renderer -> Preload -> Main -> FastAPI`). |
| **[ADR-003](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/adr/ADR-003-ai-provider-abstraction.md)** | AI Provider & Voice Abstraction | Proposed (Accepted) | Provider-agnostic `LLMProvider` and `VoiceProvider` interfaces with Gemini API + Gemini Live API as default adapter. |
| **[ADR-004](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/adr/ADR-004-memory-strategy.md)** | Long-Term Memory Strategy | Proposed (Accepted) | SQLite + FTS5 + Hinglish token normalization for MVP; quantitative triggers defined for evaluating hybrid vector search later. |
| **[ADR-005](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/adr/ADR-005-agent-security-model.md)** | Agent Security & Permission Model | Proposed (Accepted — Amended) | Zero-trust Renderer isolation, Tiered Risk Gates `0–3` with exact single-use `args_sha256` approval binding, multi-layer prompt-injection defense, scoped workspace, isolated browser, no shell. |

## ADR Lifecycle States
- **Proposed:** Documented in Phase 1 blueprint; awaits stakeholder sign-off or Phase 2–3 spike validation.
- **Accepted:** Approved baseline for implementation.
- **Superseded:** Replaced by a later ADR with migration notes.
