"""Asynchronous enrichment job endpoints."""

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.schemas.api import (
    EnrichmentCreateRequest,
    EnrichmentJobResponse,
    EnrichmentRunRequest,
)
from app.services.enrichment_service import (
    create_enrichment_job,
    execute_enrichment_background,
    get_enrichment_job,
    prepare_enrichment_run,
)

router = APIRouter(prefix="/enrichments", tags=["enrichments"])


@router.post("", response_model=EnrichmentJobResponse, status_code=201, summary="Validate & preview enrichment")
def post_enrichment(
    payload: EnrichmentCreateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EnrichmentJobResponse:
    """Validate operation allowlist and target IDs, returning a usage preview before run."""
    return create_enrichment_job(db, payload, settings)


@router.post(
    "/{enrichment_id}/run",
    response_model=EnrichmentJobResponse,
    status_code=202,
    summary="Start or retry enrichment asynchronously",
)
def post_enrichment_run(
    enrichment_id: str,
    background_tasks: BackgroundTasks,
    payload: EnrichmentRunRequest = EnrichmentRunRequest(),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EnrichmentJobResponse:
    """Confirm and enqueue enrichment units in background without rerunning completed units."""
    response = prepare_enrichment_run(
        db=db,
        enrichment_id=enrichment_id,
        confirmed=payload.confirmed,
        retry_failed_only=payload.retry_failed_only,
        unit_ids=payload.unit_ids,
    )
    session_factory = sessionmaker(
        bind=db.get_bind(), autoflush=False, autocommit=False, expire_on_commit=False
    )
    background_tasks.add_task(execute_enrichment_background, enrichment_id, session_factory, settings)
    return response


@router.get("/{enrichment_id}", response_model=EnrichmentJobResponse, summary="Get enrichment job progress")
def get_enrichment(enrichment_id: str, db: Session = Depends(get_db)) -> EnrichmentJobResponse:
    """Return overall progress, per-row unit status, and partial results."""
    return get_enrichment_job(db, enrichment_id)
