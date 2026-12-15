"""Health check endpoint reporting runtime and dependency status safely."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models import Company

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
    llm_provider: str
    llm_configured: bool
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

    return HealthResponse(
        status="healthy",
        app_name=settings.app_name,
        environment=settings.app_env,
        version=settings.app_version,
        timestamp_utc=datetime.now(timezone.utc).isoformat(),
        demo_mode=settings.effective_demo_mode,
        data_provider=settings.normalized_data_provider,
        tavily_configured=settings.is_tavily_configured,
        llm_provider=(
            settings.llm_provider
            if settings.is_llm_configured and not (settings.effective_demo_mode or settings.demo_mode)
            else "demo-fallback"
        ),
        llm_configured=settings.is_llm_configured,
        database_dialect=settings.database_dialect,
        database_configured=bool(settings.database_url.strip()),
        database_reachable=db_reachable,
        demo_companies_count=demo_count,
    )
