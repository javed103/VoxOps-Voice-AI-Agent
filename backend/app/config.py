"""Runtime settings loaded from environment variables and root .env."""

from functools import lru_cache
from pathlib import Path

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
    app_version: str = "0.3.0"
    app_env: str = "development"

    voice_provider: str = "groq"
    groq_api_key: str = ""
    llm_model: str = "qwen/qwen3.8-27b"
    stt_model: str = "whisper-large-v3-turbo"
    tts_model: str = "canopylabs/orpheus-v1-english"
    tts_voice: str = "troy"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    request_timeout_seconds: float = 30.0

    database_path: str = DEFAULT_DB_PATH
    auto_seed: bool = True
    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    @property
    def cors_origin_list(self) -> list[str]:
        """Return configured CORS origins as a trimmed list."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
