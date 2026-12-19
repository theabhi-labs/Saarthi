"""Core configuration for Saarthi local FastAPI sidecar (Phase 4)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_REPO_ROOT = Path(__file__).resolve().parents[4]


def _discover_env_files() -> tuple[str, ...]:
    """Return existing ignored .env files for local development only."""
    candidates = (_REPO_ROOT / ".env", _BACKEND_DIR / ".env")
    return tuple(str(path) for path in candidates if path.is_file())


class AppSettings(BaseSettings):
    """Runtime settings for the Saarthi Python FastAPI sidecar."""

    model_config = SettingsConfigDict(
        env_prefix="JARVIS_BACKEND_",
        env_file=_discover_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_name: str = "saarthi-backend"
    app_version: str = "0.2.0-phase4"
    host: Literal["127.0.0.1"] = Field(
        default="127.0.0.1",
        description="Strictly bind to loopback address only (NFR-011).",
    )
    port: int = Field(default=8765, ge=0, le=65535)
    log_level: Literal["debug", "info", "warning", "error"] = "info"

    # Session auth token & Main approval capability key injected in memory by Electron Main
    auth_token: SecretStr | None = Field(default=None, validation_alias="SAARTHI_AUTH_TOKEN")
    legacy_auth_token: SecretStr | None = Field(default=None, validation_alias="JARVIS_AUTH_TOKEN")
    approval_secret: SecretStr | None = Field(
        default=None, validation_alias="SAARTHI_APPROVAL_SECRET"
    )
    memory_approval_ttl_seconds: int = Field(
        default=60,
        ge=1,
        le=600,
        validation_alias="SAARTHI_MEMORY_APPROVAL_TTL_SECONDS",
    )

    # AI Provider configuration (OQ-01 kept abstract; dev key via ignored .env or runtime env)
    ai_provider: Literal["gemini", "mock"] = Field(
        default="gemini",
        validation_alias="SAARTHI_AI_PROVIDER",
    )
    gemini_api_key: SecretStr | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    gemini_model: str = Field(
        default="gemini-3.5-flash-lite",
        validation_alias="SAARTHI_GEMINI_MODEL",
    )
    request_timeout_seconds: float = Field(default=30.0, ge=1.0, le=120.0)
    max_retries: int = Field(default=2, ge=0, le=3)
    max_history_turns: int = Field(default=20, ge=0, le=50)
    max_context_chars: int = Field(default=48000, ge=1000, le=200000)
    max_message_chars: int = Field(default=16000, ge=100, le=64000)

    # Voice engine selection (Phase 5: defaults follow provider mode or explicit overrides)
    voice_stt_provider: Literal["gemini", "mock"] | None = Field(
        default=None,
        validation_alias="SAARTHI_VOICE_STT_PROVIDER",
    )
    voice_tts_provider: Literal["windows", "mock"] | None = Field(
        default=None,
        validation_alias="SAARTHI_VOICE_TTS_PROVIDER",
    )
    voice_request_timeout_seconds: float = Field(default=25.0, ge=5.0, le=60.0)

    # Local SQLite database persistence configuration (Phase 6 Stage 3)
    data_dir: str | None = Field(default=None, validation_alias="SAARTHI_DATA_DIR")
    db_path_override: str | None = Field(default=None, validation_alias="SAARTHI_DB_PATH")
    allow_db_path_override: bool = Field(
        default=False,
        validation_alias="SAARTHI_ALLOW_DB_PATH_OVERRIDE",
    )
    db_queue_maxsize: int = Field(default=128, ge=16, le=2048)

    def resolved_auth_token(self) -> str | None:
        """Return the configured runtime session token without exposing SecretStr."""
        token = self.auth_token or self.legacy_auth_token
        if token is None:
            return None
        value = token.get_secret_value().strip()
        return value if value else None

    def resolved_gemini_api_key(self) -> str | None:
        """Return configured Gemini API key if non-empty."""
        if self.gemini_api_key is None:
            return None
        value = self.gemini_api_key.get_secret_value().strip()
        return value if value else None

    def resolved_approval_secret(self) -> str | None:
        """Return Main-injected one-time memory approval HMAC secret if configured."""
        if self.approval_secret is None:
            return None
        value = self.approval_secret.get_secret_value().strip()
        return value if value else None


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """Return cached validated application settings."""
    return AppSettings()
