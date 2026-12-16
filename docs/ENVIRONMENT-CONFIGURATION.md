# Environment Configuration & Secret Handling Rules

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P2-ENV` |
| **Related Docs** | [07-API-AND-COMMUNICATION-CONTRACTS.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/07-API-AND-COMMUNICATION-CONTRACTS.md), [08-SECURITY-AND-PRIVACY.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/08-SECURITY-AND-PRIVACY.md) |

---

## 1. Template Files

| File | Scope | Safe for Git? |
| :--- | :--- | :--- |
| `.env.example` | Root non-secret reference template | Yes |
| `apps/desktop/.env.example` | Renderer/Vite non-secret UI dev variables (`VITE_*`) | Yes |
| `apps/backend/.env.example` | Backend loopback config & empty provider placeholders | Yes |
| `.env` / `.env.local` / `.env.*` | Local developer overrides (ignored by `.gitignore`) | **NEVER commit** |

---

## 2. Strict Secret Ownership Boundaries

| Variable / Secret | Owner Component | Storage / Lifecycle Rule | Never Allowed In |
| :--- | :--- | :--- | :--- |
| `SAARTHI_AUTH_TOKEN` *(legacy alias `JARVIS_AUTH_TOKEN`)* | `COMP-FE-MAIN` + `COMP-BE-API` | Generated dynamically (`256-bit` random hex) in Electron Main memory (`SidecarSupervisor`) per launch; passed via child process env only (never CLI args). | Renderer (`VITE_*`), `window.saarthiDesktop`, `.env` files, logs |
| `SAARTHI_AI_PROVIDER` / `SAARTHI_GEMINI_MODEL` | `COMP-BE-API` | Selects `"gemini"` (`gemini-3.5-flash-lite` default) or `"mock"` for offline testing. | — |
| `GEMINI_API_KEY` | `COMP-BE-API` (`COMP-SEC-VAULT`) | Empty placeholder in `.env.example` only; Phase 4 local dev reads from gitignored `.env` or runtime backend env (never Renderer). | Renderer (`VITE_*`), SQLite, logs, diagnostics exports |
| `JARVIS_BACKEND_HOST` | `COMP-BE-API` | Strictly `"127.0.0.1"` (`NFR-011`). | `0.0.0.0` (forbidden) |
| `SAARTHI_BACKEND_PORT` *(or `--port`)* | `COMP-FE-MAIN` + `COMP-BE-API` | Supervised sidecar uses ephemeral OS port `0` (`app.runner`); standalone manual dev defaults to `8765`. | Hardcoded Renderer URLs |
| `VITE_APP_NAME`, `VITE_DEV_SERVER_URL` | `COMP-FE-UI` (Vite) | Non-secret build/dev hints only. | — |

---

## 3. Unresolved Business Decision Abstraction (`OQ-01`)
Whether `v1.0` uses **BYOK**, a **Managed Subscription**, or **Hybrid** credentials remains pending owner decision (`OQ-01` in `docs/14-RISK-REGISTER-AND-OPEN-QUESTIONS.md`). Phase 4 keeps `SAARTHI_AI_PROVIDER=gemini` and an empty `GEMINI_API_KEY=` placeholder in `.env.example` without adding public API key inputs or billing UI.
