"""Health check endpoint reporting runtime and dependency status safely."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models import Company
from app.ai.llm_client import get_llm_client
from app.core.provider_status import get_provider_state

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Structured health check response without secret exposure."""

    status: str
    app_name: str
    environment: str
    version: str
    timestamp_utc: str
    demo_mode: bool
    data_provider: str
    tavily_configured: bool
    tavily_initialized: bool
    tavily_tested: bool
    tavily_last_test_succeeded: bool | None
    tavily_last_error_category: str | None
    llm_provider: str
    llm_configured: bool
    llm_initialized: bool
    llm_tested: bool
    llm_last_test_succeeded: bool | None
    llm_last_error_category: str | None
    database_dialect: str
    database_configured: bool
    database_reachable: bool
    demo_companies_count: int


@router.get("/health", response_model=HealthResponse, summary="Service health status")
def get_health(
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> HealthResponse:
    """Return service health and sanitized runtime/dependency metadata."""
    db_reachable = False
    demo_count = 0
    try:
        db.execute(text("SELECT 1"))
        db_reachable = True
        demo_count = db.scalar(
            select(func.count()).select_from(Company).where(Company.is_demo.is_(True))
        ) or 0
    except Exception:
        db_reachable = False
        demo_count = 0

    # Construct/configure provider clients only; health checks never spend credits or imply connectivity.
    get_llm_client(settings)
    llm_state = get_provider_state("gemini")
    tavily_state = get_provider_state("tavily")

    return HealthResponse(
        status="healthy",
        app_name=settings.app_name,
        environment=settings.app_env,
        version=settings.app_version,
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
        demo_mode=settings.demo_mode,
        data_provider=settings.normalized_data_provider,
        tavily_configured=settings.is_tavily_configured,
        llm_provider=(
            "demo-fallback"
            if settings.demo_mode
            else settings.llm_provider.strip().lower()
            if settings.is_llm_configured
            else "unconfigured"
        ),
        llm_configured=settings.is_llm_configured,
        llm_initialized=llm_state["initialized"],
        llm_tested=llm_state["tested"],
        llm_last_test_succeeded=llm_state["last_test_succeeded"],
        llm_last_error_category=llm_state["last_error_category"],
        tavily_initialized=tavily_state["initialized"],
        tavily_tested=tavily_state["tested"],
        tavily_last_test_succeeded=tavily_state["last_test_succeeded"],
        tavily_last_error_category=tavily_state["last_error_category"],
        database_dialect=settings.database_dialect,
        database_configured=bool(settings.database_url.strip()),
        database_reachable=db_reachable,
        demo_companies_count=demo_count,
    )
