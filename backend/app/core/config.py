"""Application configuration loaded from environment variables."""

from functools import lru_cache
import os
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]
BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed runtime settings with safe defaults for local demo execution."""

    app_name: str = Field(default="Outmate GTM Research Workspace")
    app_env: str = Field(default="production")
    app_version: str = Field(default="0.1.0")

    database_url: str = Field(default="sqlite:///./outmate_dev.db")
    cors_origins: str = Field(default="http://localhost:5173,http://127.0.0.1:5173")

    demo_mode: bool = Field(default=False)
    data_provider: str = Field(default="live")
    llm_provider: str = Field(default="none")
    llm_api_key: str = Field(default="")
    llm_model: str = Field(default="gpt-4o-mini")
    allow_fallback_on_llm_error: bool = Field(default=False)

    tavily_api_key: str = Field(default="")
    tavily_search_depth: str = Field(default="basic")
    tavily_max_results: int = Field(default=5, ge=1, le=20)
    tavily_timeout_seconds: float = Field(default=15.0, gt=0)
    tavily_max_retries: int = Field(default=2, ge=0, le=10)
    tavily_max_searches_per_job: int = Field(default=8, ge=1, le=100)
    tavily_cache_ttl_seconds: int = Field(default=900, ge=0, le=86400)

    max_candidate_companies: int = Field(default=25, ge=1, le=100)
    max_operations_per_plan: int = Field(default=6, ge=1, le=20)
    max_demo_run_units: int = Field(default=100, ge=1, le=1000)

    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> List[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_llm_configured(self) -> bool:
        """Return True only when a non-empty LLM provider and API key exist."""
        return self.llm_provider.lower() not in {"", "none"} and bool(self.llm_api_key.strip())

    @property
    def database_dialect(self) -> str:
        """Return safe database engine family name without exposing credentials."""
        prefix = self.database_url.split("://", 1)[0].lower()
        if "postgres" in prefix:
            return "postgresql"
        if "sqlite" in prefix:
            return "sqlite"
        return "other"

    @property
    def normalized_data_provider(self) -> str:
        """Normalize provider names while preserving strict demo/live selection."""
        provider = self.data_provider.strip().lower()
        if provider in {"live", "tavily"}:
            return "live"
        if provider == "demo":
            return "demo"
        return provider

    @property
    def effective_demo_mode(self) -> bool:
        """Return whether the effective data provider is the demo corpus."""
        return self.normalized_data_provider == "demo"

    @property
    def is_tavily_configured(self) -> bool:
        """Return True only when a Tavily API key is configured."""
        return bool(self.tavily_api_key.strip())


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    is_render = os.environ.get("RENDER", "").strip().lower() in {"1", "true", "yes"}
    is_production = os.environ.get("APP_ENV", "").strip().lower() == "production"
    if is_render or is_production:
        return Settings(_env_file=None)
    return Settings()
