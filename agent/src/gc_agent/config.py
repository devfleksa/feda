"""Runtime configuration loaded from environment / .env (see .env.example)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    sandbox_api_base_url: str = "https://hackathon.girisimciler.co/api/v1"
    sandbox_api_key: str = ""
    llm_provider: str = "openai"  # openai | codex (local codex CLI, ChatGPT subscription)
    codex_model: str = "gpt-5.6-luna"
    codex_fallback_models: str = "gpt-5.6-terra"  # comma-separated
    codex_reasoning_effort: str = "low"  # low keeps calls ~3-7 s
    codex_timeout_s: float = 45.0
    openai_base_url: str = ""  # e.g. https://openrouter.ai/api/v1; empty = OpenAI default
    openai_api_key: str = ""
    openai_model: str = ""
    openai_fallback_models: str = ""  # comma-separated, tried in order on failure
    llm_timeout_s: float = 25.0  # per call; voice turns must answer in < 60 s
    # Policy guard classifier: Jev (typesafe.ai), see ADR-0006
    jev_api_key: str = ""
    jev_model: str = "jev-1.14.0"  # pinned so tuned thresholds don't drift
    jev_base_url: str = "https://api.typesafe.ai"
    guard_semantic_mode: str = "always"  # always | on_suspect | off
    guard_timeout_s: float = 3.0
    guard_timeout_voice_s: float = 2.0
    gc_db_path: str = "data/agent.db"
    gc_agent_version: str = "dev"


def get_settings() -> Settings:
    return Settings()
