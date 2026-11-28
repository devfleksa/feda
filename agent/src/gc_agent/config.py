"""Runtime configuration loaded from environment / .env (see .env.example)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    sandbox_api_base_url: str = "https://hackathon.girisimciler.co/api/v1"
    sandbox_api_key: str = ""
    openai_base_url: str = ""  # e.g. https://openrouter.ai/api/v1; empty = OpenAI default
    openai_api_key: str = ""
    openai_model: str = ""
    gc_db_path: str = "data/agent.db"
    gc_agent_version: str = "dev"


def get_settings() -> Settings:
    return Settings()
