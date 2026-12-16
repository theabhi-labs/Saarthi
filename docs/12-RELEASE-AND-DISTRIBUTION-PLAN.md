# 12 — Release, Packaging & Public Distribution Plan

| Metadata | Value |
| :--- | :--- |
| **Document ID** | `DOC-12` |
| **Version** | `1.0.0-phase1` |
| **Target OS** | Windows 10 (64-bit, 21H2+) & Windows 11 (64-bit) |
| **Packaging Toolchain** | Electron Builder + PyInstaller (`--onedir` mode) |
| **Linked Requirements** | `FR-050`, `FR-053`, `NFR-023`, `NFR-041` |

---

## 1. Packaging Architecture

JARVIS distributes as a single cohesive Windows desktop installer containing:
1. **Electron App Shell** (`JARVIS.exe` + React bundle + Preload + Main).
2. **Bundled Python FastAPI Sidecar** (`resources/backend/jarvis-core/jarvis-core.exe`) built with **PyInstaller `--onedir`**.
   - *Why `--onedir` over `--onefile` (`ADR-002`)?* `--onefile` extracts hundreds of megabytes to `%TEMP%` on every launch, severely hurting startup time (`NFR-003`) and triggering Windows Defender behavioral heuristics. `--onedir` boots directly from install directory.
3. **Playwright Browser Strategy (Open Decision — See `DOC-14`):**
   - *Option A (Recommended for commercial UX & offline predictability):* Download isolated Chromium (~150–300 MB compressed/extracted `[VERIFY SIZE IN PHASE 6]`) via a guided in-app progress installer on first browser-task setup (or optional checkbox in installer), keeping the base installer smaller (`~140–180 MB` `[ASSUMPTION]`).
   - *Option B:* Bundle Chromium inside the main installer (`~350+ MB` installer).

---

## 2. Installer Format Evaluation (NSIS vs. MSIX)

| Factor | NSIS (`electron-builder` default) | MSIX (Microsoft Store / Modern AppContainer) |
| :--- | :--- | :--- |
| **Standard User Install (`%LOCALAPPDATA%`)** | Easy per-user install without Admin UAC prompt | Supports per-user install, strict package identity |
| **Sidecar + Playwright + UIA Compatibility** | Full compatibility with `pywinauto` and isolated Playwright profile paths | AppContainer virtualization can complicate UIA discovery and arbitrary user-selected workspace paths (`[VERIFY IF MSIX CHOSEN]`) |
| **Auto-Update** | Mature `electron-updater` differential blockmap updates | Windows App Installer / Store updates |
| **Recommendation** | **Recommended for MVP & v1.0** (per-user NSIS installer, non-elevated) | Re-evaluate post-v1.0 for Microsoft Store channel |

---

## 3. Code Signing, SmartScreen & Antivirus Hygiene

Unsigned Electron + PyInstaller apps routinely trigger **Windows Defender SmartScreen ("Windows protected your PC")** and false-positive AV quarantines—fatal for a general consumer product.

1. **Mandatory Authenticode Signing (Pre-Beta / v1.0):**
   - Sign **all** executables and DLLs we produce: `jarvis-core.exe`, critical bundled custom binaries, `JARVIS.exe`, `Uninstall JARVIS.exe`, and the final NSIS setup `.exe`.
   - *Signing Options to Evaluate (`[VERIFY PRICING & REQUIREMENTS]`):*
     - **Azure Trusted Signing** (cloud HSM signing, streamlined SmartScreen reputation building—check eligibility for Indian/regional entities or individual vs organization requirements).
     - **EV / Organization Authenticode Certificate** (hardware token / cloud HSM via DigiCert/Sectigo/GlobalSign).
2. **SmartScreen Reputation & AV Submission:**
   - Submit signed release candidates to Microsoft Security Intelligence (Windows Defender sample submission) and major AV vendors prior to public launch to clear false positives.
3. **License Compliance Attribution:**
   - Bundle a `THIRD_PARTY_LICENSES.txt` file in the install directory covering Electron, React, Python, FastAPI, Playwright, and PyInstaller notices (`DOC-05`).

---

## 4. Auto-Update & Rollback Strategy (v1.0)

- **Signed Manifests:** `electron-updater` fetches release metadata (`latest.yml`) over HTTPS and **must verify Authenticode signature + SHA-512 hash** before staging an update.
- **User Control:** Updates download quietly in background; user is prompted *"Update ready — Restart JARVIS to apply"* (never force-restarting mid-voice call or mid-agent task!).
- **Safe DB Migration & Rollback:** Before applying SQLite schema migrations on startup, JARVIS creates an automatic pre-migration backup (`jarvis.db.bak-<prev_version>`) so downgrades or failed migrations can recover cleanly.

---

## 5. Clean Uninstall & Data Deletion

- Uninstaller removes application binaries from `%LOCALAPPDATA%\Programs\JARVIS`.
- Prompts the user explicitly: *"Keep your local chat history & memories, or delete all JARVIS user data (`%LOCALAPPDATA%\JARVIS`)?"* — respecting user data ownership while enabling complete cleanup.
