"""Runtime settings loaded from environment variables and root .env."""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT_ENV_PATH = PROJECT_ROOT / ".env"
DEFAULT_DB_PATH = str(PROJECT_ROOT / "voxops.db")

AVAILABLE_VOICES = ["troy", "diana", "hannah", "autumn", "daniel", "austin"]


class Settings(BaseSettings):
    """Configuration for VoxOps FastAPI voice agent."""

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "VoxOps"
    app_version: str = "0.4.0"
    app_env: str = "development"

    voice_provider: str = "groq"
    groq_api_key: str = ""
    llm_model: str = "qwen/qwen3.8-27b"
    stt_model: str = "whisper-large-v3-turbo"
    tts_model: str = "canopylabs/orpheus-v1-english"
    tts_voice: str = "troy"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    request_timeout_seconds: float = 30.0

    # Optional Twilio live SMS & fallback routing settings
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_sms_from: str = ""
    twilio_default_tenant_id: str = ""

    # Optional SMTP confirmation email settings (e.g., Gmail App Password)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_tls: bool = True

    database_path: str = DEFAULT_DB_PATH
    auto_seed: bool = True
    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    @field_validator("database_path", mode="before")
    @classmethod
    def _default_empty_db_path(cls, value: object) -> str:
        text = str(value or "").strip()
        return text if text else DEFAULT_DB_PATH

    @property
    def cors_origin_list(self) -> list[str]:
        """Return configured CORS origins as a trimmed list."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def twilio_sms_configured(self) -> bool:
        """Return True when real Twilio REST SMS credentials are configured."""
        return bool(
            self.twilio_account_sid.strip()
            and self.twilio_auth_token.strip()
            and self.twilio_sms_from.strip()
        )

    @property
    def smtp_configured(self) -> bool:
        """Return True when real SMTP confirmation email credentials are configured."""
        return bool(
            self.smtp_host.strip()
            and self.smtp_username.strip()
            and self.smtp_password.strip()
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
