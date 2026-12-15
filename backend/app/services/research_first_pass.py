"""Phase 3 deterministic research & enrichment service helpers.

These provide clean DB-backed contracts in Phase 3 before Phases 4-7
expand planner/executor separation, full evidence normalization,
configurable scoring, and advanced async retry behavior.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.llm_client import LLMClientError, get_llm_client
from app.ai.planner import ResearchPlanner, detect_unsupported_request
from app.ai.synthesis import synthesize_company_claims, synthesize_entity_evidence_summary
from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError, UnsupportedOperationError, ValidationAppError
from app.database.base import utc_now
from app.models import (
    Company,
    EnrichmentJob,
    EnrichmentUnit,
    Evidence,
    Person,
    ResearchJob,
    ResearchStep,
    Score,
    Signal,
)
from app.schemas.api import (
    CompanyResultItem,
    EnrichmentJobResponse,
    EnrichmentUnitOut,
    EntityEvidenceResponse,
    EntityScoreResponse,
    PersonSummaryOut,
    ResearchCreateRequest,
    ResearchJobResponse,
    ResearchPlanFilters,
    ResearchPlanPreview,
    ResearchStepOut,
    ScoreFactorOut,
    SignalSummaryOut,
)
from app.services.normalization_service import (
    analyze_entity_provenance,
    upsert_normalized_results,
)
from app.tools.base import ToolRegistry
from app.tools.provider_factory import get_data_provider
from app.tools.executor import PlanExecutor

ALLOWED_ENRICHMENT_OPERATIONS: dict[str, str] = {
    "find_decision_maker": "Find CEO / Decision-Maker",
    "verify_company_profile": "Verify Company Profile & Headcount",
}

DEFAULT_WEIGHTS: dict[str, float] = {
    "employee_range": 30.0,
    "geography": 25.0,
    "industry": 25.0,
    "signal": 20.0,
}


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def compute_company_score_payload(
    company: Company,
    signals: list[Signal],
    evidence_items: list[Evidence],
    target_filters: ResearchPlanFilters | None = None,
) -> tuple[float, list[ScoreFactorOut], list[str]]:
    """Compute baseline deterministic ICP fit score (formalized further in Phase 6)."""
    filters = target_filters or ResearchPlanFilters(
        geography=["India"],
        industries=["B2B SaaS"],
        employee_min=100,
        employee_max=1000,
    )
    ev_ids = [e.id for e in evidence_items]
    factors: list[ScoreFactorOut] = []

    # 1. Employee-range fit (30)
    emp_ev_ids = [e.id for e in evidence_items if e.claim_field == "employee_range"]
    has_conflict = any(e.status == "conflicting" for e in evidence_items if e.claim_field == "employee_range")
    if company.employee_min is None or company.employee_max is None:
        emp_pts = 0.0
        emp_status = "missing"
        emp_rationale = "Employee count is unavailable (insufficient evidence); 0 points awarded."
    elif has_conflict:
        emp_pts = 15.0
        emp_status = "conflicting"
        emp_rationale = (
            f"Conflicting headcount sources around {company.employee_range_label}; partial credit (15/30) awarded."
        )
    elif filters.employee_min is not None and filters.employee_max is not None:
        overlaps = company.employee_max >= filters.employee_min and company.employee_min <= filters.employee_max
        if company.employee_min >= filters.employee_min and company.employee_max <= filters.employee_max:
            emp_pts = 30.0
            emp_status = "matched"
            emp_rationale = f"{company.employee_range_label} falls squarely within {filters.employee_min}-{filters.employee_max}."
        elif overlaps:
            emp_pts = 20.0
            emp_status = "partial"
            emp_rationale = f"{company.employee_range_label} partially overlaps {filters.employee_min}-{filters.employee_max}."
        else:
            emp_pts = 5.0
            emp_status = "out_of_range"
            emp_rationale = f"{company.employee_range_label} is outside target {filters.employee_min}-{filters.employee_max}."
    else:
        emp_pts = 20.0
        emp_status = "neutral"
        emp_rationale = f"Observed range {company.employee_range_label} (no strict employee filter specified)."

    factors.append(
        ScoreFactorOut(
            factor="employee_range",
            label="Employee-range fit",
            awarded_points=emp_pts,
            max_points=DEFAULT_WEIGHTS["employee_range"],
            status=emp_status,
            rationale=emp_rationale,
            evidence_ids=emp_ev_ids,
        )
    )

    # 2. Geography fit (25)
    loc_ev_ids = [e.id for e in evidence_items if e.claim_field == "location"]
    if not company.country:
        geo_pts, geo_status = 0.0, "missing"
        geo_rationale = "Location is missing; 0 points awarded."
    elif not filters.geography or company.country in filters.geography:
        geo_pts, geo_status = 25.0, "matched"
        geo_rationale = f"Country '{company.country}' matches target geography."
    else:
        geo_pts, geo_status = 0.0, "mismatch"
        geo_rationale = f"Country '{company.country}' does not match {', '.join(filters.geography)}."
    factors.append(
        ScoreFactorOut(
            factor="geography",
            label="Geography fit",
            awarded_points=geo_pts,
            max_points=DEFAULT_WEIGHTS["geography"],
            status=geo_status,
            rationale=geo_rationale,
            evidence_ids=loc_ev_ids,
        )
    )

    # 3. Industry fit (25)
    ind_ev_ids = [e.id for e in evidence_items if e.claim_field == "industry"]
    if not company.industry:
        ind_pts, ind_status = 0.0, "missing"
        ind_rationale = "Industry is missing; 0 points awarded."
    elif not filters.industries or company.industry in filters.industries or (
        "B2B SaaS" in filters.industries and company.business_model == "B2B SaaS"
    ):
        exact = not filters.industries or company.industry in filters.industries
        ind_pts = 25.0 if exact else 15.0
        ind_status = "matched" if exact else "partial"
        ind_rationale = (
            f"Industry '{company.industry}' matches target category."
            if exact
            else f"Business model '{company.business_model}' partially matches B2B SaaS."
        )
    else:
        ind_pts, ind_status = 0.0, "mismatch"
        ind_rationale = f"Industry '{company.industry}' is outside {', '.join(filters.industries)}."
    factors.append(
        ScoreFactorOut(
            factor="industry",
            label="Industry fit",
            awarded_points=ind_pts,
            max_points=DEFAULT_WEIGHTS["industry"],
            status=ind_status,
            rationale=ind_rationale,
            evidence_ids=ind_ev_ids,
        )
    )

    # 4. Signal fit (20)
    if not signals:
        sig_pts, sig_status = 5.0, "missing"
        sig_rationale = "No GTM signals observed; neutral baseline (5/20) awarded."
    else:
        pos = sum(s.strength for s in signals if s.polarity == "positive")
        neg = sum(s.strength for s in signals if s.polarity == "negative")
        net = max(0.0, min(1.0, 0.5 + (pos - neg) * 0.35))
        sig_pts = round(net * DEFAULT_WEIGHTS["signal"], 1)
        sig_status = "positive" if pos > neg else ("negative" if neg > pos else "mixed")
        sig_rationale = (
            f"Computed deterministically from {len(signals)} signal(s): "
            f"positive sum={pos:.2f}, negative sum={neg:.2f}."
        )
    factors.append(
        ScoreFactorOut(
            factor="signal",
            label="Relevant signal fit",
            awarded_points=sig_pts,
            max_points=DEFAULT_WEIGHTS["signal"],
            status=sig_status,
            rationale=sig_rationale,
            evidence_ids=[s.evidence_id for s in signals if s.evidence_id],
        )
    )

    total = round(sum(f.awarded_points for f in factors), 1)
    return total, factors, ev_ids


def _job_to_response(job: ResearchJob) -> ResearchJobResponse:
    plan = ResearchPlanPreview(**job.plan_json) if job.plan_json else None
    steps = [
        ResearchStepOut(
            id=s.id,
            step_order=s.step_order,
            operation_name=s.operation_name,
            input_summary=s.input_summary_json or {},
            status=s.status,
            output_summary=s.output_summary_json,
            error_category=s.error_category,
            error_message=s.error_message,
            attempt_count=s.attempt_count,
            started_at=s.started_at,
            completed_at=s.completed_at,
        )
        for s in sorted(job.steps, key=lambda item: item.step_order)
    ]
    return ResearchJobResponse(
        id=job.id,
        prompt_text=job.prompt_text,
        status=job.status,
        plan=plan,
        clarification_questions=job.clarification_questions_json or [],
        result_count=len(job.result_company_ids_json or []),
        summary_text=job.summary_text,
        estimated_units=job.estimated_units,
        actual_units=job.actual_units,
        error_category=job.error_category,
        error_message=job.error_message,
        is_demo=job.is_demo,
        steps=steps,
        created_at=job.created_at,
        updated_at=job.updated_at,
        completed_at=job.completed_at,
    )


def create_research_job(
    db: Session, payload: ResearchCreateRequest, settings: Settings
) -> ResearchJobResponse:
    """Plan and execute a bounded research job through AI Planner + ToolRegistry + PlanExecutor."""
    settings = settings.model_copy(update={"data_provider": payload.data_provider}) if payload.data_provider is not None else settings

    if payload.idempotency_key:
        existing = db.scalar(
            select(ResearchJob).where(ResearchJob.idempotency_key == payload.idempotency_key)
        )
        if existing is not None:
            return _job_to_response(existing)

    planner = ResearchPlanner(settings=settings, llm_client=get_llm_client(settings))
    now = utc_now()
    job_id = _new_id("res")

    try:
        plan = planner.build_plan(
            payload.prompt,
            payload.max_companies,
            allow_fallback_on_llm_error=(
                settings.demo_mode and settings.allow_fallback_on_llm_error
            ),
        )
    except LLMClientError as exc:
        safe_msg = "Structured planner validation failed; no tools or external commands were executed."
        job = ResearchJob(
            id=job_id,
            prompt_text=payload.prompt,
            status="failed",
            plan_json=None,
            clarification_questions_json=[],
            result_company_ids_json=[],
            summary_text=safe_msg,
            estimated_units=0,
            actual_units=0,
            error_category=exc.category,
            error_message=safe_msg,
            is_demo=settings.effective_demo_mode,
            idempotency_key=payload.idempotency_key,
            created_at=now,
            updated_at=now,
            completed_at=now,
        )
        db.add(job)
        db.flush()
        db.add(
            ResearchStep(
                id=_new_id("step"),
                research_job_id=job.id,
                step_order=1,
                operation_name="planner_validation",
                input_summary_json={"prompt_length": len(payload.prompt)},
                status="failed",
                output_summary_json={"executed": False, "tools_invoked": 0},
                error_category=exc.category,
                error_message=exc.message,
                attempt_count=1,
                started_at=now,
                completed_at=now,
            )
        )
        db.commit()
        db.refresh(job)
        return _job_to_response(job)

    plan_preview = plan.to_preview()

    if plan.status == "unsupported":
        reason = detect_unsupported_request(payload.prompt) or (
            "Requested action is outside the permitted B2B research operations."
        )
        explanation = (
            f"Request rejected: {reason} No SQL, code, shell commands, or external URLs were executed. "
            "Only bounded B2B account search, person discovery, evidence fetch, and enrichment are permitted."
        )
        job = ResearchJob(
            id=job_id,
            prompt_text=payload.prompt,
            status="unsupported",
            plan_json=plan_preview.model_dump(),
            clarification_questions_json=[],
            result_company_ids_json=[],
            summary_text=explanation,
            estimated_units=0,
            actual_units=0,
            error_category="unsupported_request",
            error_message=explanation,
            is_demo=settings.effective_demo_mode,
            idempotency_key=payload.idempotency_key,
            created_at=now,
            updated_at=now,
            completed_at=now,
        )
        db.add(job)
        db.flush()
        db.add(
            ResearchStep(
                id=_new_id("step"),
                research_job_id=job.id,
                step_order=1,
                operation_name="policy_guard",
                input_summary_json={"blocked_reason": reason},
                status="failed",
                output_summary_json={"executed": False, "blocked": True},
                error_category="unsupported_operation",
                error_message=reason,
                attempt_count=0,
                started_at=now,
                completed_at=now,
            )
        )
        db.commit()
        db.refresh(job)
        return _job_to_response(job)

    if plan.status == "clarification_required":
        job = ResearchJob(
            id=job_id,
            prompt_text=payload.prompt,
            status="clarification_required",
            plan_json=plan_preview.model_dump(),
            clarification_questions_json=plan.clarification_questions,
            result_company_ids_json=[],
            summary_text="Additional targeting criteria are needed before running discovery.",
            estimated_units=0,
            actual_units=0,
            is_demo=settings.effective_demo_mode,
            idempotency_key=payload.idempotency_key,
            created_at=now,
            updated_at=now,
            completed_at=now,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return _job_to_response(job)

    estimated_upper = len(plan.operations) * plan.target_company_count
    if estimated_upper > settings.max_demo_run_units:
        raise ValidationAppError(
            f"Estimated max usage ({estimated_upper} demo units) exceeds configured run budget ({settings.max_demo_run_units}).",
            code="budget_limit_exceeded",
        )

    job = ResearchJob(
        id=job_id,
        prompt_text=payload.prompt,
        status="running",
        plan_json=plan_preview.model_dump(),
        clarification_questions_json=[],
        result_company_ids_json=[],
        estimated_units=estimated_upper,
        actual_units=0,
        is_demo=settings.effective_demo_mode,
        idempotency_key=payload.idempotency_key,
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    db.flush()

    adapter = get_data_provider(db, settings)
    registry = ToolRegistry(adapter)
    executor = PlanExecutor(registry)
    exec_result = executor.execute_plan(db, research_job_id=job.id, plan=plan)

    persisted_companies = upsert_normalized_results(db, exec_result)
    matched_ids = [c.id for c in persisted_companies]
    company_map = {c.id: c for c in persisted_companies}

    for cid in matched_ids:
        comp = company_map.get(cid)
        if comp is None:
            continue
        total, factors, ev_refs = compute_company_score_payload(
            comp, comp.signals, comp.evidence_records, plan.filters
        )
        db.add(
            Score(
                id=_new_id("scr"),
                company_id=comp.id,
                research_job_id=job.id,
                score_type="icp_fit",
                total_score=total,
                formula_version="v1.0",
                factor_breakdown_json=[f.model_dump() for f in factors],
                weights_json=DEFAULT_WEIGHTS,
                evidence_refs_json=ev_refs,
                is_demo=comp.is_demo,
                generated_at=utc_now(),
            )
        )

    finished_at = utc_now()
    job.status = exec_result.status
    job.result_company_ids_json = matched_ids
    job.actual_units = len(plan.operations) * max(1, len(matched_ids))
    job.error_category = exec_result.error_category
    job.error_message = exec_result.error_message
    job.summary_text = (
        f"{ 'Demo corpus' if settings.effective_demo_mode else 'Tavily live provider' } returned {len(matched_ids)} matching company record(s)."
        if matched_ids
        else (
            "No demo corpus records matched the specified filters."
            if settings.effective_demo_mode
            else "No Tavily live records matched the specified filters."
        )
    )
    job.updated_at = finished_at
    job.completed_at = finished_at

    db.commit()
    db.refresh(job)
    return _job_to_response(job)


def get_research_job(db: Session, research_id: str) -> ResearchJobResponse:
    job = db.get(ResearchJob, research_id)
    if job is None:
        raise NotFoundError("ResearchJob", research_id)
    return _job_to_response(job)


def build_company_result_items(
    db: Session, research_id: str
) -> tuple[ResearchJob, list[CompanyResultItem]]:
    """Assemble normalized, score-annotated result rows for a research job."""
    job = db.get(ResearchJob, research_id)
    if job is None:
        raise NotFoundError("ResearchJob", research_id)

    company_ids = job.result_company_ids_json or []
    if not company_ids:
        return job, []

    companies = db.scalars(select(Company).where(Company.id.in_(company_ids))).all()
    company_map = {c.id: c for c in companies}
    scores = db.scalars(select(Score).where(Score.research_job_id == job.id)).all()
    score_map = {s.company_id: s for s in scores}

    items: list[CompanyResultItem] = []
    for cid in company_ids:
        c = company_map.get(cid)
        if c is None:
            continue
        contacts = [
            PersonSummaryOut(
                id=p.id,
                full_name=p.full_name,
                role_title=p.role_title,
                role_category=p.role_category,
                seniority=p.seniority,
                email_status=p.email_status,
                is_decision_maker=p.is_decision_maker,
                is_demo=p.is_demo,
            )
            for p in sorted(c.people, key=lambda x: (not x.is_decision_maker, x.id))
        ]
        lead_contact = contacts[0] if contacts else None
        relevant_contact = (
            f"{lead_contact.full_name} ({lead_contact.role_title})"
            if lead_contact
            else "Not available"
        )
        signals_out = [
            SignalSummaryOut(
                id=s.id,
                signal_type=s.signal_type,
                polarity=s.polarity,
                strength=s.strength,
                freshness_days=s.freshness_days,
                source_reliability=s.source_reliability,
                summary=s.summary,
                evidence_id=s.evidence_id,
                observed_at=s.observed_at,
            )
            for s in sorted(c.signals, key=lambda x: x.freshness_days)
        ]
        provenance = analyze_entity_provenance(c.evidence_records, entity_type="company")
        score_row = score_map.get(c.id)
        grounded_claims, fit_rationale = synthesize_company_claims(
            company=c,
            people=c.people,
            signals=c.signals,
            provenance=provenance,
            score_row=score_row,
        )
        items.append(
            CompanyResultItem(
                id=c.id,
                name=c.name,
                domain=c.domain or "Not available",
                location=c.location_display or "Not available",
                country=c.country or "Not available",
                employee_range=c.employee_range_label or "Not available",
                industry=c.industry or "Not available",
                relevant_contact=relevant_contact,
                contacts=contacts,
                icp_score=score_row.total_score if score_row else None,
                score_formula_version=score_row.formula_version if score_row else None,
                signals=signals_out,
                evidence_status=provenance.overall_status,
                evidence_count=len(provenance.items),
                missing_claims=provenance.missing_claims,
                has_conflicts=provenance.has_conflicts,
                has_stale_evidence=provenance.has_stale_evidence,
                grounded_claims=grounded_claims,
                fit_rationale=fit_rationale,
                is_demo=c.is_demo,
                demo_label=c.demo_label or "DEMO_CORPUS",
            )
        )
    return job, items


def get_entity_evidence(db: Session, entity_id: str) -> EntityEvidenceResponse:
    """Return traceable evidence for a Company or Person ID."""
    company = db.get(Company, entity_id)
    if company is not None:
        ev_rows = db.scalars(
            select(Evidence)
            .where(Evidence.company_id == company.id)
            .order_by(Evidence.claim_field.asc(), Evidence.retrieved_at.desc())
        ).all()
        entity_type = "company"
        entity_name = company.name
        is_demo = company.is_demo
    else:
        person = db.get(Person, entity_id)
        if person is None:
            raise NotFoundError("Entity", entity_id)
        ev_rows = db.scalars(
            select(Evidence)
            .where(Evidence.person_id == person.id)
            .order_by(Evidence.retrieved_at.desc())
        ).all()
        entity_type = "person"
        entity_name = person.full_name
        is_demo = person.is_demo

    provenance = analyze_entity_provenance(ev_rows, entity_type=entity_type)
    summary = synthesize_entity_evidence_summary(
        entity_name=entity_name,
        provenance=provenance,
    )

    return EntityEvidenceResponse(
        entity_id=entity_id,
        entity_type=entity_type,
        entity_name=entity_name,
        is_demo=is_demo,
        has_conflicts=provenance.has_conflicts,
        has_stale_evidence=provenance.has_stale_evidence,
        has_insufficient_evidence=provenance.has_insufficient_evidence,
        observed_facts=provenance.observed_facts,
        derived_observations=provenance.derived_observations,
        conflicts=provenance.conflicts,
        missing_claims=provenance.missing_claims,
        stale_evidence_ids=provenance.stale_evidence_ids,
        claim_coverage=provenance.claim_coverage,
        grounded_summary=summary,
        evidence=provenance.items,
    )


def get_entity_score(db: Session, entity_id: str) -> EntityScoreResponse:
    """Return latest stored score for a company, or compute deterministic baseline."""
    company = db.get(Company, entity_id)
    if company is None:
        raise NotFoundError("Company", entity_id)

    latest = db.scalar(
        select(Score)
        .where(Score.company_id == company.id)
        .order_by(Score.generated_at.desc())
    )
    if latest is not None:
        return EntityScoreResponse(
            entity_id=company.id,
            entity_name=company.name,
            score_type=latest.score_type,
            total_score=latest.total_score,
            formula_version=latest.formula_version,
            weights=latest.weights_json,
            factors=[ScoreFactorOut(**f) for f in latest.factor_breakdown_json],
            evidence_refs=latest.evidence_refs_json,
            is_demo=latest.is_demo,
            generated_at=latest.generated_at,
        )

    total, factors, ev_refs = compute_company_score_payload(
        company, company.signals, company.evidence_records
    )
    return EntityScoreResponse(
        entity_id=company.id,
        entity_name=company.name,
        score_type="icp_fit",
        total_score=total,
        formula_version="v1.0",
        weights=DEFAULT_WEIGHTS,
        factors=factors,
        evidence_refs=ev_refs,
        is_demo=company.is_demo,
        generated_at=utc_now(),
    )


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
    db: Session, payload: Any, settings: Settings
) -> EnrichmentJobResponse:
    """Validate operation allowlist, target companies, and create preview job."""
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
    unit_ids: list[str] | None,
) -> EnrichmentJobResponse:
    """Validate confirmation and mark eligible units queued without touching completed ones."""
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
    enrichment_id: str, session_factory: sessionmaker[Session]
) -> None:
    """Process queued enrichment units progressively using an independent DB session."""
    with session_factory() as db:
        job = db.get(EnrichmentJob, enrichment_id)
        if job is None:
            return
        job.status = "running"
        job.updated_at = utc_now()
        db.commit()

        for unit in sorted(job.units, key=lambda x: x.id):
            if unit.status != "queued":
                continue

            unit.status = "running"
            unit.attempt_count += 1
            unit.started_at = utc_now()
            db.commit()

            company = db.get(Company, unit.company_id)
            if company is None:
                unit.status = "failed"
                unit.error_category = "missing_entity"
                unit.error_message = "Company record no longer exists."
                unit.completed_at = utc_now()
                db.commit()
                continue

            if job.operation_name == "find_decision_maker":
                exec_contacts = [
                    p
                    for p in company.people
                    if p.role_category in {"CEO", "Founder", "CTO", "CRO"}
                ]
                if exec_contacts:
                    lead = exec_contacts[0]
                    unit.status = "completed"
                    unit.result_summary = f"{lead.full_name} — {lead.role_title}"
                    unit.result_data_json = {
                        "person_id": lead.id,
                        "full_name": lead.full_name,
                        "role_title": lead.role_title,
                        "is_demo": lead.is_demo,
                    }
                else:
                    unit.status = "completed"
                    unit.result_summary = "No CEO/Founder in demo corpus; requires external discovery."
                    unit.result_data_json = {"status": "not_available", "is_demo": True}
            else:
                unit.status = "completed"
                unit.result_summary = (
                    f"{company.name}: {company.employee_range_label or 'Headcount not available'} | "
                    f"{company.location_display or 'Location not available'}"
                )
                unit.result_data_json = {
                    "employee_range": company.employee_range_label or "Not available",
                    "location": company.location_display or "Not available",
                    "is_demo": company.is_demo,
                }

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
