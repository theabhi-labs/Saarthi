# 01 — Product Vision & Strategy: JARVIS

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-01` |
| **Version** | `1.0.0-phase1` |
| **Status** | Draft for Phase 1 Sign-Off |
| **Target Platform** | Windows 10 (64-bit, 21H2+) & Windows 11 (64-bit) |
| **Baseline Hardware** | 8 GB RAM, x64 dual/quad-core CPU, integrated graphics, SSD |

---

## 1. Executive Summary & Product Vision

**JARVIS** is a commercial-grade, privacy-conscious desktop AI assistant built natively for general Windows 10 and Windows 11 users—not solely for developers or its original author. Unlike browser-only chatbots that sit passively in a tab, JARVIS bridges **natural multilingual conversation** (Hindi, English, and Hinglish code-switching), **low-latency voice interaction**, **transparent long-term memory**, and **user-approved desktop and browser task execution** inside a single cohesive, secure desktop application.

### Vision Statement
> *Empower everyday Windows users across India and globally with a trustworthy, multilingual desktop AI companion that understands how they naturally speak (Hindi, English, and Hinglish), remembers what matters under their full control, and safely executes multi-step digital tasks only with their informed consent.*

### Core Product Pillars

| Pillar | What It Means for the User | Architectural Consequence |
| :--- | :--- | :--- |
| **1. Natural Multilingual Fluency** | Seamless Hindi (Devanagari & Romanized), English, and Hinglish code-switching in both text and voice without forcing rigid commands. | Multilingual prompt/STT/TTS pipeline, Hinglish token normalization in local memory search (`ADR-004`). |
| **2. Safe, Auditable Agency** | JARVIS plans multi-step workflows, explains what it intends to do, requests explicit approval for sensitive/external actions, and lets the user stop execution anytime. | Tiered risk model, capability-based permissions, no unrestricted shell, visible approval cards (`ADR-005`). |
| **3. Local-First Transparent Memory** | Facts, preferences, and task context are stored locally in a user-inspectable database—users can view, edit, pin, export, or delete any memory. | SQLite + FTS5 local storage by default; explicit disclosure whenever data is sent to cloud AI APIs (`ADR-004`). |
| **4. Everyday Windows Hardware Viability** | Smooth daily operation alongside Chrome, Office, or Zoom on an **8 GB RAM** Windows laptop without requiring a dedicated GPU. | Cloud-first inference behind provider abstraction (`ADR-003`); strict RAM budgets and lightweight UI fallbacks (`ADR-001`). |
| **5. Public Commercial Readiness** | Accessible UI, clear onboarding, code-signed distribution, graceful offline degradation, and zero hidden developer hacks. | Guided setup, WCAG 2.1 AA targets, Windows DPAPI secret storage, automated test gates. |

---

## 2. Target Audience & Market Positioning

### Target Market Segments
1. **Primary Segment (B2C General Productivity & Bilingual Knowledge Users):** Students, analysts, creators, and professionals on standard Windows laptops who naturally think and speak in Hinglish/Hindi/English and want help synthesizing documents, managing browser workflows, and organizing daily tasks.
2. **Secondary Segment (SMB & Solo Operators):** Small business owners and freelancers managing repetitive web portals, spreadsheets, emails, and customer follow-ups who need reliable, inspectable automation without coding skills.
3. **Tertiary Segment (Prosumers & Accessibility Users):** Power users demanding privacy controls, audit logs, and bring-your-own-key (BYOK) or provider flexibility, plus users benefiting from hands-free voice and keyboard-accessible desktop control.

### Differentiation vs. Existing Alternatives
- **Vs. Web Chatbots (ChatGPT/Gemini Web):** Cannot directly coordinate local Windows apps, local file workflows, or multi-step desktop/browser tasks under a unified local memory and audit trail.
- **Vs. Built-in OS Assistants (Windows Copilot):** Often tightly locked to a single vendor ecosystem, limited in configurable personal memory transparency, and weak at natural Hinglish conversational workflows and user-authored local automation.
- **Vs. Open-Source Developer Agents (CLI/Auto-GPT scripts):** Require terminal setup, expose unrestricted shell/code execution (unacceptable security risk for general users), and lack accessible commercial UX.

---

## 3. User Personas

### `PER-01` — Aarav, Bilingual University Student & Analyst
- **Demographics & Setup:** 21, Delhi/Bengaluru, Windows 11 laptop with **8 GB RAM** and 256 GB SSD.
- **Language Profile:** Speaks and types primarily in Hinglish (*"Yaar kal ke lecture notes summarize kar do aur Drive wale folder mein save kar do"*).
- **Goals:** Summarize PDFs/lectures, research topics across multiple web tabs, keep track of assignment deadlines, use voice when tired of typing.
- **Pain Points:** Existing voice assistants butcher Hinglish; heavy apps freeze his 8 GB laptop when Chrome has 15 tabs open.

### `PER-02` — Priya, Small Business Owner & Operations Manager
- **Demographics & Setup:** 34, Jaipur, Windows 10 desktop (8 GB RAM), uses Excel, WhatsApp Web, email, and GST/vendor portals.
- **Language Profile:** Alternates between Hindi and English depending on context.
- **Goals:** Draft customer replies, extract invoice totals from PDFs into structured tables, automate repetitive browser portal lookups safely.
- **Pain Points:** Terrified an AI might accidentally send an email, submit a payment, or delete business files without asking; needs clear preview/approval steps.

### `PER-03` — Rohan, Software Developer & Privacy-Conscious Prosumer
- **Demographics & Setup:** 28, Pune, Windows 11 workstation (16 GB RAM), uses VS Code, terminal, and multiple browsers.
- **Language Profile:** English with occasional Hinglish.
- **Goals:** Fast keyboard-invoked assistant (`Alt+Space` / customizable hotkey), inspectable logs, control over which folders/sites JARVIS can access, option to swap AI providers or use own API key.
- **Pain Points:** Refuses opaque cloud telemetry, rejects tools that scrape primary Chrome cookies silently or execute arbitrary commands.

### `PER-04` — Meera, Accessibility-Focused Knowledge Worker
- **Demographics & Setup:** 40, Mumbai, Windows 11 laptop, experiences repetitive strain injury (RSI) and sensitivity to rapid animations.
- **Language Profile:** English and Hindi.
- **Goals:** Operate core workflows via voice (push-to-talk or hands-free) and full keyboard navigation, with high-contrast UI, screen-reader labels, and no distracting 3D motion.
- **Pain Points:** Flashy 3D/glassmorphic AI apps fail screen readers, ignore `prefers-reduced-motion`, and trap keyboard focus.

---

## 4. Core Use Cases (Traceable Summary)

| ID | Use Case | Primary Personas | Release Target |
| :--- | :--- | :--- | :--- |
| **`UC-01`** | **Multilingual Text Conversation:** Multi-turn chat in Hindi, English, and Hinglish with context retention. | `PER-01`, `PER-02`, `PER-03` | MVP |
| **`UC-02`** | **Voice Interaction:** Push-to-talk (MVP) and optional continuous voice (v1.0) with spoken replies and interruption (barge-in). | `PER-01`, `PER-04` | MVP (PTT) / v1.0 (Wake-word) |
| **`UC-03`** | **Transparent Long-Term Memory:** Auto-suggested or explicit memory saving (*"Remember I prefer concise bullet points"*), search, edit, and deletion. | `PER-01`, `PER-02`, `PER-03` | MVP |
| **`UC-04`** | **Scoped Browser Automation:** Open pages, extract structured data, fill draft forms in an isolated Playwright browser profile with step approval before submission. | `PER-01`, `PER-02` | MVP (Read/Draft) / v1.0 (Complex flows) |
| **`UC-05`** | **Windows App & File Workflows:** Launch approved apps, read/summarize files inside user-granted folders, organize downloads with undo/preview. | `PER-01`, `PER-02`, `PER-03` | MVP (Apps/Scoped Files) / v1.0 (Deep UIA) |
| **`UC-06`** | **Document & Productivity Processing:** Summarize PDFs/DOCX/TXT, extract tables, draft emails/reports for clipboard or file export. | `PER-01`, `PER-02` | MVP (TXT/MD/PDF) / v1.0 (DOCX/XLSX) |
| **`UC-07`** | **Third-Party Integrations:** Connect Calendar, Gmail/Email, or Notion via OAuth/tokens with per-action consent. | `PER-02`, `PER-03` | v1.0 |
| **`UC-08`** | **High-Risk Action Approval & Kill Switch:** Pause before sending emails, deleting files, or submitting web forms; allow instant abort (`Esc` / Stop button). | `PER-02`, `PER-03`, `PER-04` | MVP |
| **`UC-09`** | **Offline Graceful Mode:** Access conversation history, search local SQLite memory, and run deterministic local app/file shortcuts without internet. | `PER-01`, `PER-02`, `PER-03` | MVP |
| **`UC-10`** | **First-Run Onboarding & Privacy Setup:** Guided setup explaining cloud data transfer, microphone permission, workspace folder scope, and API/account configuration. | All Personas | MVP |

---

## 5. Success Metrics (Proposed Targets)

> [!NOTE]
> The metrics below are **proposed Phase 1 product targets** `[ASSUMPTION - NEEDS VALIDATION]` to be baselined during Alpha/Beta telemetry (opt-in) and user testing in Phases 7–11.

| Category | Metric | Proposed Target |
| :--- | :--- | :--- |
| **Activation** | Onboarding completion rate (first run to first successful prompt) | >= 80% within 5 minutes |
| **Multilingual Quality** | Hinglish intent & response accuracy rated acceptable by bilingual testers | >= 85% across test corpus |
| **Voice Responsiveness** | End-to-end voice turn latency (end-of-speech to first audio token) | <= 1.5s P50, <= 2.8s P95 (network-dependent) |
| **Safety** | Unapproved execution of High/Critical risk actions | 0 (strict hard gate) |
| **Resource Efficiency** | Idle RAM footprint on 8 GB Windows 11 machine (excluding active Playwright browser) | <= 350–450 MB combined (Electron + Python) |
| **Reliability** | Crash-free session rate in Beta/v1.0 | >= 99.5% |

---

## 6. Cross-Document Alignment
- Detailed feature specifications and scope boundaries: [02-PRODUCT-REQUIREMENTS.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/02-PRODUCT-REQUIREMENTS.md)
- Traceable IDs (`FR-*`, `NFR-*`): [03-FUNCTIONAL-AND-NONFUNCTIONAL-REQUIREMENTS.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/03-FUNCTIONAL-AND-NONFUNCTIONAL-REQUIREMENTS.md)
- Security & threat model: [08-SECURITY-AND-PRIVACY.md](file:///c:/Users/Abhishek%20%20Yadav/OneDrive/Desktop/jARVISH/docs/08-SECURITY-AND-PRIVACY.md)
