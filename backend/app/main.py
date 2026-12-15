"""FastAPI application entrypoint."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.routes.enrichments import router as enrichments_router
from app.api.routes.entities import router as entities_router
from app.api.routes.export import router as export_router
from app.api.routes.health import router as health_router
from app.api.routes.research import router as research_router
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.database.seed import seed_demo_data
from app.database.session import SessionLocal, init_db
from app.models import Company


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Initialize database schema and ensure demo corpus is seeded in demo mode."""
    settings = get_settings()
    init_db()
    if settings.effective_demo_mode:
        with SessionLocal() as db:
            count = db.scalar(select(func.count()).select_from(Company)) or 0
            if count == 0:
                seed_demo_data(db)
    yield


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Evidence-backed B2B GTM research and enrichment workspace API.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(app)

    app.include_router(health_router, prefix="/api")
    app.include_router(research_router, prefix="/api")
    app.include_router(entities_router, prefix="/api")
    app.include_router(enrichments_router, prefix="/api")
    app.include_router(export_router, prefix="/api")

    class RootInfoResponse(BaseModel):
        """Sanitized service metadata returned at the root URL."""

        app_name: str
        status: str
        docs_url: str
        health_url: str

    @app.get("/", response_model=RootInfoResponse, tags=["root"], summary="Service overview")
    def get_root() -> RootInfoResponse:
        """Return basic application metadata and links to docs and health check."""
        return RootInfoResponse(
            app_name=settings.app_name,
            status="healthy",
            docs_url="/docs",
            health_url="/api/health",
        )

    return app


app = create_app()
