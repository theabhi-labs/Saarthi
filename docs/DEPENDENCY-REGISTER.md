# Dependency Register & Commercial License Audit (Phase 2)

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-P2-DEPS` |
| **Audit Date** | 2026-12-16 (Updated Phase 5) |
| **Frontend Lockfile** | `apps/desktop/package-lock.json` (343 total npm packages, 0 vulnerabilities, 0 GPL/AGPL) |
| **Backend Lockfile** | `apps/backend/requirements.lock` (53 locked Python packages, 0 AGPL) |

---

## 1. Frontend Dependencies (`apps/desktop`)

### Direct Dependencies
| Package | Installed Version | Type | License | Purpose & Reason for Inclusion |
| :--- | :--- | :--- | :--- | :--- |
| `react` | `19.3.1` | Direct (Runtime) | MIT | Core UI library for Electron renderer (`ADR-001`). |
| `react-dom` | `19.3.1` | Direct (Runtime) | MIT | DOM renderer for React. |
| `tailwindcss` | `4.3.5` | Direct (Runtime/CSS) | MIT | Utility-first dark/light design token styling (added Phase 3). |
| `@tailwindcss/vite` | `4.3.5` | Direct (Dev/Build) | MIT | Vite 6 Tailwind v4 plugin (added Phase 3). |
| `zustand` | `5.1.0` | Direct (Runtime) | MIT | Lightweight UI & ephemeral session state (added Phase 3). |
| `framer-motion` | `15.0.3` | Direct (Runtime) | MIT | Restrained reduced-motion-aware UI transitions (added Phase 3). |
| `lucide-react` | `1.92.0` | Direct (Runtime) | ISC | Consistent desktop UI iconography (added Phase 3). |
| `electron` | `45.7.0` | Direct (Dev/Shell) | MIT | Windows desktop application shell (`ADR-001`). Upgraded from 34.2.0 to clear high-severity `npm audit` advisories (including `extract-zip`). |
| `vite` | `6.4.6` | Direct (Dev) | MIT | Fast TypeScript/React bundler and HMR dev server. |
| `@vitejs/plugin-react` | `4.7.0` | Direct (Dev) | MIT | Official React JSX transform for Vite. |
| `typescript` | `5.9.3` | Direct (Dev) | Apache-2.0 | Strict static typing across Main, Preload, Renderer, and tests. |
| `vitest` | `5.1.2` | Direct (Dev) | MIT | Unit and component test runner (`DOC-11`). Upgraded from 3.0.6 to clear critical `tinypool` and moderate `@vitest/mocker` advisories. |
| `@testing-library/react` | `16.3.3` | Direct (Dev) | MIT | React component testing utilities. |
| `jsdom` | `26.1.0` | Direct (Dev) | MIT | Simulated browser DOM environment for Vitest. |
| `eslint` | `9.39.5` | Direct (Dev) | MIT | JavaScript/TypeScript linter. |
| `@eslint/js` | `9.39.5` | Direct (Dev) | MIT | Core ESLint recommended ruleset. |
| `typescript-eslint` | `8.76.0` | Direct (Dev) | MIT | Type-aware strict TypeScript linting rules. |
| `eslint-plugin-react-hooks` | `5.2.0` | Direct (Dev) | MIT | Enforces React Hooks correctness rules. |
| `prettier` | `3.10.3` | Direct (Dev) | MIT | Deterministic code formatting across TS/TSX/JSON/HTML. |
| `@types/node` | `22.20.8` | Direct (Dev) | MIT | Node 22 LTS type definitions for Main/Preload. |
| `@types/react` | `19.3.4` | Direct (Dev) | MIT | Type definitions for React 19. |
| `@types/react-dom` | `19.3.0` | Direct (Dev) | MIT | Type definitions for React DOM 19. |

### Transitive Frontend License Summary (`package-lock.json` — 343 Total Packages)
- All 343 packages verified permissive (**0 GPL / AGPL packages**; `0` vulnerabilities via `npm audit --audit-level=high`).

---

## 2. Backend Dependencies (`apps/backend`)

### Direct & Transitive Python Packages (`requirements.lock`)
| Package | Version | Dependency Type | License | Purpose & Reason for Inclusion |
| :--- | :--- | :--- | :--- | :--- |
| `google-genai` | `3.10.0` | Direct (Runtime) | Apache-2.0 | Official Google Gemini Python SDK behind `LLMProvider` (`DOC-P4-GEMINI`). |
| `fastapi` | `0.115.14` | Direct (Runtime) | MIT | Local sidecar HTTP/WS framework (`ADR-002`). |
| `pydantic` | `2.14.4` | Direct (Runtime) | MIT | Strict schema validation (`extra='forbid'`, `DOC-07`). |
| `pydantic-settings` | `2.16.4` | Direct (Runtime) | MIT | Typed environment/runtime settings loader. |
| `uvicorn` | `0.34.3` | Direct (Runtime) | BSD-3-Clause | ASGI server binding strictly to `127.0.0.1`. |
| `httpx` | `0.28.1` | Direct (Dev/Test) | BSD | Required by FastAPI `TestClient`. |
| `pytest` | `8.4.2` | Direct (Dev) | MIT | Backend test runner (`DOC-11`). |
| `ruff` | `0.9.10` | Direct (Dev) | MIT | Fast Python linter and formatter. |
| `mypy` | `1.20.2` | Direct (Dev) | MIT | Strict static Python type checker. |
| `pip-licenses` | `5.5.5` | Direct (Dev) | MIT | Automated third-party license audit in CI & `validate.ps1`. |
| `starlette` | `0.46.2` | Transitive (`fastapi`) | BSD-3-Clause | ASGI toolkit underlying FastAPI. |
| `pydantic_core` | `2.50.5` | Transitive (`pydantic`) | MIT | Rust-backed Pydantic validation core. |
| `anyio` | `4.16.0` | Transitive (`starlette`/`httpx`) | MIT | Async I/O compatibility layer. |
| `certifi` | `2026.11.20` | Transitive (`httpx`) | MPL-2.0 | Mozilla CA certificate bundle (file-level weak copyleft; unmodified dependency). |
| `httpcore` | `1.0.9` | Transitive (`httpx`) | BSD-3-Clause | Low-level HTTP transport for `httpx`. |
| `h11` | `0.16.0` | Transitive (`uvicorn`/`httpcore`) | MIT | Pure-Python HTTP/1.1 parser. |
| `idna` | `3.22` | Transitive (`httpx`/`anyio`) | BSD-3-Clause | Internationalized domain name support. |
| `click` | `8.5.1` | Transitive (`uvicorn`) | BSD-3-Clause | CLI parsing for Uvicorn. |
| `python-dotenv` | `1.2.4` | Transitive (`pydantic-settings`) | BSD-3-Clause | `.env` file parsing support. |
| `annotated-types` | `0.8.0` | Transitive (`pydantic`) | MIT | Runtime type metadata for Pydantic. |
| `typing-inspection` | `0.4.5` | Transitive (`pydantic`) | MIT | Typing inspection helpers. |
| `typing_extensions` | `4.16.0` | Transitive (`fastapi`/`pydantic`/`mypy`) | PSF-2.0 | Backported typing constructs. |
| `mypy_extensions` | `1.2.0` | Transitive (`mypy`) | MIT | MyPy type extensions. |
| `librt` | `0.17.0` | Transitive (`mypy`) | MIT | MyPy compiled runtime helper. |
| `pathspec` | `1.1.1` | Transitive (`mypy`) | MPL-2.0 | `.gitignore`-style path matching for MyPy. |
| `iniconfig` | `2.3.1` | Transitive (`pytest`) | MIT | INI config parser for Pytest. |
| `packaging` | `26.4` | Transitive (`pytest`) | Apache-2.0 OR BSD-2-Clause | Version/marker parsing. |
| `pluggy` | `1.7.0` | Transitive (`pytest`) | MIT | Pytest plugin hook manager. |
| `Pygments` | `2.21.0` | Transitive (`pytest`) | BSD-2-Clause | Terminal syntax highlighting for test tracebacks. |
| `colorama` | `0.4.6` | Transitive (`pytest`) | BSD | Windows ANSI color terminal support. |
| `prettytable` | `3.19.0` | Transitive (`pip-licenses`) | BSD-3-Clause | Table formatting for license reports. |
| `google-auth` | `2.63.7` | Transitive (`google-genai`) | Apache-2.0 | Google authentication helper library. |
| `cryptography` | `51.0.1` | Transitive (`google-auth`) | Apache-2.0 OR BSD-3-Clause | Cryptographic primitives for auth verification. |
| `httpx2` | `2.18.1` | Transitive (`google-genai`) | BSD-3-Clause | HTTP transport backend used by `google-genai`. |
| `httpcore2` | `2.18.1` | Transitive (`httpx2`) | BSD-3-Clause | Core HTTP transport for `httpx2`. |
| `tenacity` | `9.1.4` | Transitive (`google-genai`) | Apache-2.0 | Retry primitives. |
| `requests` / `urllib3` / `charset-normalizer` | `2.34.2` / `2.8.1` / `3.5.3` | Transitive (`google-genai`) | Apache-2.0 / MIT | HTTP transport dependencies. |
| `websockets` | `17.4` | Transitive (`google-genai`) | BSD-3-Clause | WebSocket transport support inside SDK. |
| `distro` / `sniffio` | `1.9.0` / `1.3.1` | Transitive (`google-genai`) | Apache-2.0 / MIT | Platform & async sniffing helpers. |
| `cffi` / `pycparser` | `2.1.1` / `3.12` | Transitive (`cryptography`) | MIT-0 / BSD-3-Clause | Native FFI bindings. |
| `pyasn1` / `pyasn1_modules` | `0.6.5` / `0.4.2` | Transitive (`google-auth`) | BSD-2-Clause / BSD | ASN.1 encoding helpers. |
| `truststore` | `0.10.5` | Transitive (`google-genai`) | MIT | OS certificate store adapter. |
| `wcwidth` | `0.9.6` | Transitive (`prettytable`) | MIT | Terminal column width calculation. |
| `winrt-Windows.Foundation` | `3.2.1` | Direct (Runtime) | MIT | PyWinRT async & Foundation ABI bindings for Windows OneCore TTS (added Phase 5). |
| `winrt-Windows.Foundation.Collections` | `3.2.1` | Direct (Runtime) | MIT | PyWinRT collection ABI bindings for Windows OneCore voice enumeration (added Phase 5). |
| `winrt-Windows.Media.SpeechSynthesis` | `3.2.1` | Direct (Runtime) | MIT | PyWinRT `SpeechSynthesizer` bindings for offline Windows 10/11 TTS (added Phase 5). |
| `winrt-Windows.Storage.Streams` | `3.2.1` | Direct (Runtime) | MIT | PyWinRT `DataReader` WAV stream buffer reader for OneCore synthesis output (added Phase 5). |
| `winrt-runtime` | `3.2.1` | Transitive (`winrt-*`) | MIT | Core PyWinRT C++ runtime projection layer (added Phase 5). |

---

## 3. Deferred Dependencies (Out of Phase 2–5 Scope)
The following Phase 1 stack libraries remain **intentionally excluded** through Phase 5:
- **3D (Gated/Evaluated Later per `ADR-001` & Phase 3 Scope):** `three`, `@react-three/fiber`.
- **Persistence & Memory (Phase 5+):** `aiosqlite`.
- **Automation & Docs (Phase 6–8):** `playwright`, `pywinauto`, `pypdf` / `pdfplumber` *(explicitly NOT AGPL `PyMuPDF`)*, `send2trash`.
- **Packaging (Phase 7–10):** `electron-builder`, `pyinstaller`.
