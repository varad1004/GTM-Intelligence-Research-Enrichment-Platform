"""Research job creation, status, and paginated results endpoints."""

from __future__ import annotations

import math
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models import ResearchJob
from app.schemas.api import (
    ResearchCreateRequest,
    ResearchJobListResponse,
    ResearchJobResponse,
    ResearchJobSummaryOut,
    ResearchResultsResponse,
)
from app.services.research_first_pass import (
    build_company_result_items,
    create_research_job,
    get_research_job,
)

router = APIRouter(prefix="/research", tags=["research"])


@router.post("", response_model=ResearchJobResponse, status_code=201, summary="Create a research job")
def post_research(
    payload: ResearchCreateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ResearchJobResponse:
    """Validate a natural-language research request and create a persisted job."""
    return create_research_job(db, payload, settings)


@router.get("", response_model=ResearchJobListResponse, summary="List recent research jobs")
def list_research_jobs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
) -> ResearchJobListResponse:
    """Return paginated recent research runs."""
    total_items = db.scalar(select(func.count()).select_from(ResearchJob)) or 0
    total_pages = max(1, math.ceil(total_items / page_size)) if total_items else 0
    offset = (page - 1) * page_size
    jobs = db.scalars(
        select(ResearchJob).order_by(ResearchJob.created_at.desc()).offset(offset).limit(page_size)
    ).all()
    items = [
        ResearchJobSummaryOut(
            id=j.id,
            prompt_text=j.prompt_text,
            status=j.status,
            result_count=len(j.result_company_ids_json or []),
            estimated_units=j.estimated_units,
            is_demo=j.is_demo,
            created_at=j.created_at,
        )
        for j in jobs
    ]
    return ResearchJobListResponse(
        items=items,
        page=page,
        page_size=page_size,
        total_items=total_items,
        total_pages=total_pages,
    )


@router.get("/{research_id}", response_model=ResearchJobResponse, summary="Get research job status & plan")
def get_research(research_id: str, db: Session = Depends(get_db)) -> ResearchJobResponse:
    """Retrieve research job status, structured plan, and step audit records."""
    return get_research_job(db, research_id)


@router.get(
    "/{research_id}/results",
    response_model=ResearchResultsResponse,
    summary="Get paginated, filterable research results",
)
def get_research_results(
    research_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=50),
    search: Optional[str] = Query(default=None, max_length=120),
    country: Optional[str] = Query(default=None, max_length=100),
    industry: Optional[str] = Query(default=None, max_length=120),
    evidence_status: Optional[str] = Query(default=None, max_length=32),
    sort_by: Literal["score", "name", "evidence_count"] = Query(default="score"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    db: Session = Depends(get_db),
) -> ResearchResultsResponse:
    """Return paginated, searchable, sortable structured company results for a job."""
    job, items = build_company_result_items(db, research_id)

    if search:
        needle = search.strip().lower()
        items = [
            i
            for i in items
            if needle in i.name.lower()
            or needle in i.domain.lower()
            or needle in i.location.lower()
            or needle in i.relevant_contact.lower()
        ]
    if country:
        items = [i for i in items if i.country.lower() == country.strip().lower()]
    if industry:
        items = [i for i in items if industry.strip().lower() in i.industry.lower()]
    if evidence_status:
        items = [i for i in items if i.evidence_status.lower() == evidence_status.strip().lower()]

    reverse = sort_order == "desc"
    if sort_by == "name":
        items.sort(key=lambda i: i.name.lower(), reverse=reverse)
    elif sort_by == "evidence_count":
        items.sort(key=lambda i: i.evidence_count, reverse=reverse)
    else:
        items.sort(key=lambda i: (i.icp_score if i.icp_score is not None else -1.0), reverse=reverse)

    total_items = len(items)
    total_pages = max(1, math.ceil(total_items / page_size)) if total_items else 0
    start = (page - 1) * page_size
    paged = items[start : start + page_size]

    return ResearchResultsResponse(
        research_id=job.id,
        status=job.status,
        is_demo=job.is_demo,
        items=paged,
        page=page,
        page_size=page_size,
        total_items=total_items,
        total_pages=total_pages,
    )
