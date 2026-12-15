"""Tests for the Phase 1 /api/health endpoint."""

from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app


def test_root_endpoint_returns_service_metadata() -> None:
    """Verify GET / returns app name, status, docs URL, and health URL."""
    app = create_app()
    client = TestClient(app)

    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {
        "app_name": "Outmate GTM Research Workspace",
        "status": "healthy",
        "docs_url": "/docs",
        "health_url": "/api/health",
    }


def test_health_endpoint_returns_structured_status() -> None:
    """Verify GET /api/health returns 200 and expected sanitized fields."""
    app = create_app()
    client = TestClient(app)

    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["app_name"] == "Outmate GTM Research Workspace"
    assert payload["environment"] == "development"
    assert payload["demo_mode"] == get_settings().demo_mode
    assert payload["database_dialect"] in {"sqlite", "postgresql", "other"}
    assert payload["database_configured"] is True
    assert "timestamp_utc" in payload


def test_health_endpoint_does_not_expose_secrets() -> None:
    """Verify API keys and connection strings never appear in /api/health output."""
    secret_key = "sk-test-super-secret-value-12345"
    secret_db_url = "postgresql://user:supersecretpass@db.example.com:5432/outmate"

    def override_settings() -> Settings:
        return Settings(
            llm_provider="openai",
            llm_api_key=secret_key,
            database_url=secret_db_url,
            demo_mode=False,
        )

    app = create_app()
    app.dependency_overrides[get_settings] = override_settings
    client = TestClient(app)

    response = client.get("/api/health")

    assert response.status_code == 200
    raw_text = response.text
    assert secret_key not in raw_text
    assert "supersecretpass" not in raw_text
    assert secret_db_url not in raw_text

    payload = response.json()
    assert payload["llm_configured"] is True
    assert payload["llm_provider"] == "openai"
    assert payload["database_dialect"] == "postgresql"


def test_production_settings_ignore_local_dotenv(monkeypatch) -> None:
    """Production must use process environment/defaults, not repository dotenv files."""
    monkeypatch.setenv("APP_ENV", "production")
    for name in ("DATA_PROVIDER", "DEMO_MODE", "LLM_PROVIDER", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.app_env == "production"
        assert settings.data_provider == "live"
        assert settings.demo_mode is False
        assert settings.llm_provider == "none"
        assert settings.llm_api_key == ""
    finally:
        get_settings.cache_clear()


def test_render_settings_ignore_local_dotenv_without_app_env(monkeypatch) -> None:
    """The platform marker protects production from local dotenv when APP_ENV is omitted."""
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("DATA_PROVIDER", raising=False)
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.app_env == "production"
        assert settings.data_provider == "live"
    finally:
        get_settings.cache_clear()


def test_health_separates_research_provider_from_llm_mode() -> None:
    """Selecting Demo Data must not turn a configured Gemini planner into fallback."""
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        app_env="production",
        data_provider="demo",
        demo_mode=False,
        llm_provider="gemini",
        llm_api_key="health-test-key",
        tavily_api_key="tavily-test-key",
    )
    response = TestClient(app).get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["demo_mode"] is False
    assert payload["data_provider"] == "demo"
    assert payload["llm_provider"] == "gemini"
    assert payload["llm_configured"] is True
    assert payload["llm_initialized"] is True
    assert payload["llm_tested"] is False
    assert payload["tavily_configured"] is True
    assert payload["tavily_tested"] is False
    assert "health-test-key" not in response.text
