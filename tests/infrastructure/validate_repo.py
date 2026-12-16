"""Infrastructure-level validation for Phase 2 repository structure and security hygiene."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

REQUIRED_PATHS = [
    "apps/desktop/package.json",
    "apps/desktop/package-lock.json",
    "apps/desktop/src/main/index.ts",
    "apps/desktop/src/main/security.ts",
    "apps/desktop/src/preload/index.ts",
    "apps/desktop/src/renderer/App.tsx",
    "apps/backend/pyproject.toml",
    "apps/backend/requirements.lock",
    "apps/backend/app/main.py",
    "apps/backend/app/core/config.py",
    "packages/shared-contracts/README.md",
    "scripts/dev.ps1",
    "scripts/dev-frontend.ps1",
    "scripts/dev-backend.ps1",
    "scripts/validate.ps1",
    ".github/workflows/ci.yml",
    ".env.example",
    ".gitignore",
    ".editorconfig",
    "CONTRIBUTING.md",
    "LICENSE",
    "README.md",
]

SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"AQ\.[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
    re.compile(r"-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]

SKIP_DIRS = {".git", "node_modules", ".venv", "dist", "__pycache__", ".mypy_cache", ".ruff_cache"}


def _is_gitignored(rel_path: Path) -> bool:
    try:
        res = subprocess.run(
            ["git", "check-ignore", "-q", str(rel_path)],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
        )
        return res.returncode == 0
    except OSError:
        return False


def _is_git_tracked(rel_path: Path) -> bool:
    try:
        res = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(rel_path)],
            cwd=REPO_ROOT,
            check=False,
            capture_output=True,
        )
        return res.returncode == 0
    except OSError:
        return False


def main() -> int:
    errors: list[str] = []

    for rel in REQUIRED_PATHS:
        if not (REPO_ROOT / rel).exists():
            errors.append(f"Missing required Phase 2 artifact: {rel}")

    for path in REPO_ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        rel = path.relative_to(REPO_ROOT)
        if path.is_file() and path.name.startswith(".env") and path.name != ".env.example":
            if _is_git_tracked(rel) or not _is_gitignored(rel):
                errors.append(f"Non-template .env file is not ignored by Git: {rel}")
            continue
        if path.is_file() and path.name == ".env.example":
            ex_text = path.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"^\s*GEMINI_API_KEY\s*=\s*\S+", ex_text, re.MULTILINE):
                errors.append(f"Template file must keep GEMINI_API_KEY empty: {rel}")
        if path.is_file() and path.suffix in {".ts", ".tsx", ".py", ".json", ".yml", ".yaml", ".ps1", ".env", ".example"}:
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                errors.append(f"Failed reading {path}: {exc}")
                continue
            for pat in SECRET_PATTERNS:
                if pat.search(text):
                    errors.append(f"Potential secret pattern matched in {rel}")

    preload_lines = [
        line
        for line in (REPO_ROOT / "apps/desktop/src/preload/index.ts").read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith(("//", "/*", "*"))
    ]
    preload_code = "\n".join(preload_lines)
    for forbidden in ("getBackendBootstrap", "authToken", "child_process", "jarvisDesktop"):
        if forbidden in preload_code:
            errors.append(f"Forbidden token/API '{forbidden}' found in preload/index.ts")
    # Ensure ipcRenderer is never exposed directly or invoked with arbitrary channel strings
    if re.search(r"exposeInMainWorld\([^)]*ipcRenderer", preload_code):
        errors.append("preload/index.ts must never expose ipcRenderer directly via exposeInMainWorld")
    for match in re.finditer(r"ipcRenderer\.(invoke|on)\(([^,)]+)", preload_code):
        arg = match.group(2).strip()
        if not arg.startswith("IPC_CHANNELS."):
            errors.append(f"preload/index.ts must use allowlisted IPC_CHANNELS constants only, found: {arg}")

    dist_renderer = REPO_ROOT / "apps/desktop/dist/renderer"
    if dist_renderer.is_dir():
        for built_file in dist_renderer.rglob("*"):
            if built_file.is_file() and built_file.suffix in {".js", ".html", ".css"}:
                b_text = built_file.read_text(encoding="utf-8", errors="ignore")
                for marker in ("SAARTHI_AUTH_TOKEN", "GEMINI_API_KEY", "JARVIS_AUTH_TOKEN"):
                    if marker in b_text:
                        errors.append(
                            f"Built renderer asset must never reference backend secret identifier '{marker}': {built_file.relative_to(REPO_ROOT)}"
                        )
                for pat in SECRET_PATTERNS:
                    if pat.search(b_text):
                        errors.append(
                            f"Secret pattern leaked into built renderer asset: {built_file.relative_to(REPO_ROOT)}"
                        )

    for renderer_file in (REPO_ROOT / "apps/desktop/src/renderer").rglob("*.ts*"):
        r_text = renderer_file.read_text(encoding="utf-8")
        if re.search(r"""from\s+['"](electron|node:[^'"]+)['"]""", r_text) or re.search(
            r"""require\(\s*['"](electron|node:[^'"]+)['"]\s*\)""", r_text
        ):
            errors.append(f"Forbidden Node/Electron import in renderer file: {renderer_file.relative_to(REPO_ROOT)}")
        if "localStorage" in r_text:
            errors.append(f"localStorage usage forbidden in renderer file: {renderer_file.relative_to(REPO_ROOT)}")

    for main_file in (REPO_ROOT / "apps/desktop/src/main").rglob("*.ts"):
        m_text = main_file.read_text(encoding="utf-8")
        for unsafe_pattern in (
            r"nodeIntegration\s*:\s*true",
            r"contextIsolation\s*:\s*false",
            r"sandbox\s*:\s*false",
            r"webSecurity\s*:\s*false",
            r"ignore-certificate-errors",
            r"rejectUnauthorized\s*:\s*false",
        ):
            if re.search(unsafe_pattern, m_text):
                errors.append(f"Unsafe Electron setting '{unsafe_pattern}' in {main_file.relative_to(REPO_ROOT)}")

    if errors:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        return 1

    print("[OK] Phase 2 repository structure, zero-secret, and preload boundary checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
