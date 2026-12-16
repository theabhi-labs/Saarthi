# 10 — Voice & Long-Term Memory Design: JARVIS

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-10` |
| **Version** | `1.1.0-phase1-audited` |
| **Related ADRs** | `ADR-003`, `ADR-004` |
| **Linked Requirements** | `FR-001`–`FR-025`, `NFR-004`, `NFR-005`, `NFR-016` |

---

## 1. Multilingual Voice Pipeline Architecture (`UC-02`)

### 1.1 Audio Capture & Playback Ownership
To minimize latency and prevent Windows audio device conflicts, **Electron Renderer (`COMP-FE-UI`)** handles microphone capture and speaker output via Web Audio API (`AudioWorklet` downsampling to `16 kHz, mono, 16-bit PCM`) using the user-selected input/output device IDs (`FR-016`, MVP `P0`). Renderer streams bounded PCM frames through the **Preload (`COMP-FE-BRIDGE`) -> Electron Main (`COMP-FE-MAIN`)** typed IPC bridge (`voice:sendAudioChunk`), and Electron Main forwards them over its authenticated WebSocket (`WS /api/v1/ws/voice`) to the Python backend (`COMP-BE-ORCH`). Renderer never connects directly to FastAPI or handles backend credentials.
- *Why Renderer Web Audio over Python `pyaudio`/`sounddevice` for MVP?* Avoids compiling native PortAudio C extensions inside PyInstaller, inherits Chromium's mature Windows WASAPI echo cancellation (`echoCancellation: true`, `noiseSuppression: true`), and lets the UI drive real-time microphone waveform visualization directly from the active `MediaStream` while strictly closing tracks (`track.stop()`) when PTT releases (`FR-014`).
- *(Contingency: If Phase 4 latency/WASAPI profiling reveals Chromium audio buffering overhead, a Python `sounddevice` WASAPI adapter can be swapped behind the same `VoiceSession` backend contract.)*

### 1.2 Voice Session Modes
1. **Push-to-Talk (PTT — MVP P0):**
   - User holds/toggles mic button or global hotkey (`Ctrl+Shift+Space` / customizable).
   - Audio frames stream immediately to `VoiceProvider` (Gemini Live API).
   - On release (`voice.end_speech`), partial transcript freezes to final transcript, assistant streams spoken PCM audio + text delta back simultaneously.
2. **Barge-In / Cancellation (MVP P0):**
   - Clicking **Stop** or pressing `Esc` immediately clears the Web Audio playback buffer (`AudioBufferSourceNode.stop()`) and emits `voice.cancel` over WebSocket to terminate the active Gemini Live turn (`FR-013`).
3. **Hands-Free / Wake-Word (v1.0 P1, Opt-In Only):**
   - Disabled by default for privacy and 8 GB RAM efficiency.
   - When opted in, a lightweight local VAD/wake-word detector runs on small audio ring buffers *without* streaming to the cloud until the wake phrase is detected, preventing continuous cloud audio costs and silent eavesdropping (`THR-08`).

### 1.3 Hinglish Voice Quality Strategy
- System prompt instructs the `VoiceProvider` to expect **Hindi-English code-switching**, Indian proper nouns, and conversational phrasing (*"kal 5 baje ka reminder set karo"*, *"ye PDF Hindi aur English dono mein explain kar do"*).
- Live transcript is always rendered visibly in the chat bubble (`FR-011`) with an optional *"Edit & Resend"* action if noisy acoustics misheard a Hinglish word.
- Tool execution during a voice turn still respects the **same Tier 2/3 visual Approval Card** (`ADR-005`)—JARVIS speaks a summary of what needs approval (*"Main file save karne se pehle aapki confirmation chahta hoon"*), while the user approves visually or via an explicit confirmed voice/keyboard action (Tier 3 remains visual click/confirm for safety).

---

## 2. Long-Term Memory Design (`UC-03`, `ADR-004`)

### 2.1 Memory Taxonomy
| Category | Description | Examples | Injection Budget |
| :--- | :--- | :--- | :--- |
| **`preference`** | Communication style, language, formatting rules | *"Always reply in short Hinglish bullet points"*, *"Save reports to D:/Work"* | Pinned preferences always included (capped at e.g. 500 tokens) |
| **`fact`** | User bio, recurring projects, dates, tools | *"BTech final year project due May 15"*, *"Uses Notion for notes"* | Top-K FTS5 recall per turn |
| **`workflow`** | Approved recurring preferences for tasks | *"Download invoices as PDF in Documents/Invoices"* | Top-K FTS5 recall when task intent matches |
| **`alias`** | User-defined names for folders, apps, contacts | *"Client folder = C:/Users/Priya/Documents/Clients"* | Exact/prefix FTS5 match on entity names |

### 2.2 Memory Capture Lifecycle
1. **Extraction:** After a turn completes (unless in `v1.0` Incognito mode or `Manual Only`), a lightweight background extraction step inspects the user's message for durable preferences/facts (ignoring transient chitchat like *"hello"* or *"what's the weather"*).
2. **Policy Mode Check (`FR-022`):**
   - `Ask Before Saving` *(Default)*: Emits `memory_proposed` SSE event -> UI renders non-intrusive pill *"Remember: Prefers Hinglish bullet points? [Save] [Dismiss]"*.
   - `Auto-Save Preferences`: Auto-inserts low-sensitivity `preference` items with an *"Undo"* toast; still asks for `fact`/`alias` containing personal info.
   - `Manual Only`: Zero automatic extraction; user can still click *"Save to Memory"* on any message or add manually in Memory Inspector.
3. **Bilingual Indexing & Hinglish Normalization (`FR-021`):**
   - On write, generate `keywords_normalized` containing lowercase ASCII tokens, common Hindi-English equivalents, and stripped diacritics/variant spellings (e.g., mapping `mein/mai/me`, `karo/kr/kardo`, `kal/tomorrow`, `kharcha/expense/budget`, `naam/name`).
   - Example: User says *"Mera naam Aarav hai aur mujhe short Hinglish answers pasand hain."* -> Stored `content`: `"User's name is Aarav; prefers concise Hinglish answers."`, `keywords_normalized`: `"naam name aarav short concise hinglish answers pasand prefer"`.
4. **Conflict & Supersession (`FR-024`, v1.0 P1):**
   - In MVP, users resolve conflicting memories manually via the Memory Inspector (`FR-023`). In `v1.0`, before inserting a new `preference` or `fact`, the memory service queries FTS5 for high-similarity active records in the same category and prompts or marks contradictory records `status = 'superseded'` with `superseded_by = new_id`.

### 2.3 Retrieval & Ranking Formula (MVP)
For each user turn:
1. Pull `is_pinned = 1 AND status = 'active'` items (strictly capped, e.g. max 10 items).
2. Normalize user query tokens (strip Hinglish stopwords, expand common bilingual aliases via local dictionary) and query `memory_fts` with `bm25(memory_fts)`.
3. Combine normalized BM25 score + recency boost + category match, retrieve top `K = 8` items (`status = 'active'`), deduplicate against pinned items, and inject into the system prompt inside `<user_memories>` tags with strict token budget (`<= 1,000 tokens`).
4. Update `last_recalled_at` asynchronously.

### 2.4 Phase 8 Vector Evaluation Gate -> v1.1+ (`FR-025`, `ADR-004`)
Before enabling vector search in production (`P2`, `v1.1+`):
- **Benchmark Corpus:** Build a 200-query English/Hindi/Hinglish multi-session recall test suite in Phase 5 and evaluate in Phase 8.
- **Trigger:** Enable hybrid vector retrieval (`sqlite-vec` + lightweight embeddings) in `v1.1+` **only if** FTS5 + bilingual tagging achieves `< 80%` Recall@5 AND candidate vector solution adds `<= 80 MB` RAM on the 8 GB reference laptop.
