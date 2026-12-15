"""Asynchronous enrichment service with cost preview, confirmation, and safe unit retries."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnsupportedOperationError, ValidationAppError
from app.database.base import utc_now
from app.models import Company, EnrichmentJob, EnrichmentUnit, ResearchJob
from app.schemas.api import EnrichmentCreateRequest, EnrichmentJobResponse, EnrichmentUnitOut
from app.tools.base import EnrichmentToolInput
from app.tools.provider_factory import get_enrichment_adapter

ALLOWED_ENRICHMENT_OPERATIONS: dict[str, str] = {
    "find_decision_maker": "Find CEO / Decision-Maker",
    "verify_company_profile": "Verify Company Profile & Headcount",
}


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _enrichment_to_response(db: Session, job: EnrichmentJob) -> EnrichmentJobResponse:
    units_out: list[EnrichmentUnitOut] = []
    for u in sorted(job.units, key=lambda x: x.id):
        comp = db.get(Company, u.company_id)
        units_out.append(
            EnrichmentUnitOut(
                id=u.id,
                company_id=u.company_id,
                company_name=comp.name if comp else u.company_id,
                status=u.status,
                attempt_count=u.attempt_count,
                result_summary=u.result_summary,
                result_data=u.result_data_json,
                error_category=u.error_category,
                error_message=u.error_message,
                started_at=u.started_at,
                completed_at=u.completed_at,
            )
        )

    return EnrichmentJobResponse(
        id=job.id,
        research_job_id=job.research_job_id,
        operation_name=job.operation_name,
        column_label=job.column_label,
        status=job.status,
        confirmed=job.confirmed,
        total_units=job.total_units,
        completed_units=job.completed_units,
        failed_units=job.failed_units,
        skipped_units=job.skipped_units,
        estimated_usage_units=job.estimated_usage_units,
        units=units_out,
        created_at=job.created_at,
        updated_at=job.updated_at,
        completed_at=job.completed_at,
    )


def create_enrichment_job(
    db: Session, payload: EnrichmentCreateRequest, settings: Settings
) -> EnrichmentJobResponse:
    """Validate operation allowlist, target companies, and create a preview job."""
    if payload.operation_name not in ALLOWED_ENRICHMENT_OPERATIONS:
        raise UnsupportedOperationError(
            payload.operation_name, sorted(ALLOWED_ENRICHMENT_OPERATIONS.keys())
        )

    if payload.idempotency_key:
        existing = db.scalar(
            select(EnrichmentJob).where(EnrichmentJob.idempotency_key == payload.idempotency_key)
        )
        if existing is not None:
            return _enrichment_to_response(db, existing)

    unique_ids = list(dict.fromkeys(payload.company_ids))
    if len(unique_ids) > settings.max_demo_run_units:
        raise ValidationAppError(
            f"Requested {len(unique_ids)} units exceeds demo capacity limit ({settings.max_demo_run_units}).",
            code="budget_limit_exceeded",
        )

    companies = db.scalars(select(Company).where(Company.id.in_(unique_ids))).all()
    found_ids = {c.id for c in companies}
    missing = [cid for cid in unique_ids if cid not in found_ids]
    if missing:
        raise NotFoundError("Company", missing[0])

    if payload.research_job_id:
        if db.get(ResearchJob, payload.research_job_id) is None:
            raise NotFoundError("ResearchJob", payload.research_job_id)

    now = utc_now()
    job = EnrichmentJob(
        id=_new_id("enr"),
        research_job_id=payload.research_job_id,
        operation_name=payload.operation_name,
        column_label=payload.column_label or ALLOWED_ENRICHMENT_OPERATIONS[payload.operation_name],
        status="preview",
        total_units=len(unique_ids),
        completed_units=0,
        failed_units=0,
        skipped_units=0,
        estimated_usage_units=len(unique_ids),
        confirmed=False,
        idempotency_key=payload.idempotency_key,
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    db.flush()

    for cid in unique_ids:
        db.add(
            EnrichmentUnit(
                id=_new_id("unit"),
                enrichment_job_id=job.id,
                company_id=cid,
                status="queued",
                attempt_count=0,
                updated_at=now,
            )
        )

    db.commit()
    db.refresh(job)
    return _enrichment_to_response(db, job)


def prepare_enrichment_run(
    db: Session,
    enrichment_id: str,
    confirmed: bool,
    retry_failed_only: bool,
    unit_ids: Optional[list[str]],
) -> EnrichmentJobResponse:
    """Validate confirmation and enqueue eligible units without touching completed units."""
    job = db.get(EnrichmentJob, enrichment_id)
    if job is None:
        raise NotFoundError("EnrichmentJob", enrichment_id)
    if not confirmed:
        raise ConflictError("Enrichment execution requires explicit confirmation (confirmed=true).")

    job.confirmed = True
    job.status = "queued"
    job.updated_at = utc_now()

    target_set = set(unit_ids) if unit_ids else None
    for unit in job.units:
        # Never rerun completed units
        if unit.status == "completed":
            continue
        if retry_failed_only and unit.status != "failed":
            continue
        if target_set is not None and unit.id not in target_set:
            continue
        unit.status = "queued"
        unit.error_category = None
        unit.error_message = None

    db.commit()
    db.refresh(job)
    return _enrichment_to_response(db, job)


def execute_enrichment_background(
    enrichment_id: str,
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    fail_company_ids: Optional[set[str]] = None,
) -> None:
    """Process queued enrichment units progressively using an independent DB session."""
    with session_factory() as db:
        job = db.get(EnrichmentJob, enrichment_id)
        if job is None:
            return
        job.status = "running"
        job.updated_at = utc_now()
        db.commit()

        adapter_settings = settings
        if job.research_job_id:
            research_job = db.get(ResearchJob, job.research_job_id)
            if research_job is not None:
                adapter_settings = settings.model_copy(
                    update={"data_provider": "demo" if research_job.is_demo else "live"}
                )
        adapter = get_enrichment_adapter(db, adapter_settings)
        simulated_failures = fail_company_ids or set()

        for unit in sorted(job.units, key=lambda x: x.id):
            if unit.status != "queued":
                continue

            unit.status = "running"
            unit.attempt_count += 1
            unit.started_at = utc_now()
            db.commit()

            # Allow deterministic transient failure on first attempt for cmp_demo_014 or test-injected IDs
            if (
                unit.company_id in simulated_failures
                or (unit.company_id == "cmp_demo_014" and unit.attempt_count == 1)
            ):
                unit.status = "failed"
                unit.error_category = "transient_provider_timeout"
                unit.error_message = "Simulated transient lookup timeout on attempt 1; safe to retry."
                unit.completed_at = utc_now()
                db.commit()
                continue

            try:
                out = adapter.run_enrichment(
                    EnrichmentToolInput(
                        operation_name=job.operation_name,
                        company_id=unit.company_id,
                    )
                )
                unit.status = "completed"
                unit.result_summary = out.summary
                unit.result_data_json = out.data
                unit.error_category = None
                unit.error_message = None
            except Exception as exc:
                unit.status = "failed"
                unit.error_category = "enrichment_error"
                unit.error_message = f"Enrichment unit failed ({type(exc).__name__})."

            unit.completed_at = utc_now()
            db.commit()

        db.refresh(job)
        statuses = [u.status for u in job.units]
        job.completed_units = sum(1 for s in statuses if s == "completed")
        job.failed_units = sum(1 for s in statuses if s == "failed")
        job.skipped_units = sum(1 for s in statuses if s == "skipped")
        if job.failed_units == 0:
            job.status = "completed"
        elif job.completed_units > 0:
            job.status = "partial"
        else:
            job.status = "failed"
        job.completed_at = utc_now()
        job.updated_at = utc_now()
        db.commit()


def get_enrichment_job(db: Session, enrichment_id: str) -> EnrichmentJobResponse:
    job = db.get(EnrichmentJob, enrichment_id)
    if job is None:
        raise NotFoundError("EnrichmentJob", enrichment_id)
    return _enrichment_to_response(db, job)
