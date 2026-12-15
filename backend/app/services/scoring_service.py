"""Deterministic ICP-fit scoring and signal normalization service.

All scoring weights, freshness brackets, and missing/conflict rules live in
`DEFAULT_SCORING_CONFIG` so scores are reproducible, explainable, and never
decided by LLM judgment.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.database.base import utc_now
from app.models import Company, Evidence, Score, Signal
from app.schemas.api import (
    EntityScoreResponse,
    ResearchPlanFilters,
    ScoreFactorOut,
    SignalSummaryOut,
)


@dataclass(frozen=True)
class ScoringConfig:
    """Single authoritative configuration for deterministic ICP-fit scoring."""

    formula_version: str = "v1.0"
    score_type: str = "icp_fit"
    weights: dict[str, float] = field(
        default_factory=lambda: {
            "employee_range": 30.0,
            "geography": 25.0,
            "industry": 25.0,
            "signal": 20.0,
        }
    )
    stale_evidence_days: int = 180
    stale_multiplier: float = 0.80
    conflict_multiplier: float = 0.40
    missing_input_policy: str = (
        "Missing inputs receive 0 points (never awarded full credit). "
        "Conflicting observations receive 40% partial credit; stale evidence (>180 days) receives 80%."
    )

    def __post_init__(self) -> None:
        required_keys = {"employee_range", "geography", "industry", "signal"}
        if set(self.weights.keys()) != required_keys:
            raise ValueError(
                f"Scoring weights must contain exact keys {sorted(required_keys)}, "
                f"got {sorted(self.weights.keys())}."
            )
        for key, val in self.weights.items():
            if val < 0:
                raise ValueError(f"Scoring weight '{key}' must be non-negative, got {val}.")
        total_weight = round(sum(self.weights.values()), 6)
        if total_weight != 100.0:
            raise ValueError(f"Scoring weights must sum to 100.0, got {total_weight}.")
        if not (0.0 <= self.stale_multiplier <= 1.0):
            raise ValueError("stale_multiplier must be between 0.0 and 1.0.")
        if not (0.0 <= self.conflict_multiplier <= 1.0):
            raise ValueError("conflict_multiplier must be between 0.0 and 1.0.")

    @property
    def max_possible_score(self) -> float:
        return round(sum(self.weights.values()), 1)


DEFAULT_SCORING_CONFIG = ScoringConfig()


@dataclass
class NormalizedSignalDetail:
    """Signal contribution normalized by strength, freshness, and reliability."""

    signal_id: str
    signal_type: str
    polarity: str
    freshness_weight: float
    effective_weight: float


@dataclass
class ComputedScore:
    """Complete deterministic score output prior to or after DB persistence."""

    total_score: float
    formula_version: str
    score_type: str
    weights: dict[str, float]
    factors: list[ScoreFactorOut]
    evidence_refs: list[str]
    missing_inputs: list[str]
    normalized_signals: list[NormalizedSignalDetail]
    generated_at: datetime


def compute_freshness_weight(freshness_days: int) -> float:
    """Map signal age in days to a deterministic freshness decay multiplier."""
    days = max(0, freshness_days)
    if days <= 30:
        return 1.0
    if days <= 90:
        return 0.75
    if days <= 180:
        return 0.50
    return 0.25


def normalize_signals(signals: list[Signal]) -> tuple[list[NormalizedSignalDetail], float, float]:
    """Normalize positive, negative, and ambiguous signals by strength, age, and reliability."""
    details: list[NormalizedSignalDetail] = []
    pos_total = 0.0
    neg_total = 0.0

    for sig in sorted(signals, key=lambda s: s.id):
        strength = max(0.0, min(1.0, sig.strength))
        reliability = max(0.0, min(1.0, sig.source_reliability))
        freshness_w = compute_freshness_weight(sig.freshness_days)
        effective = round(strength * reliability * freshness_w, 4)

        if sig.polarity == "positive":
            pos_total += effective
        elif sig.polarity == "negative":
            neg_total += effective

        details.append(
            NormalizedSignalDetail(
                signal_id=sig.id,
                signal_type=sig.signal_type,
                polarity=sig.polarity,
                freshness_weight=freshness_w,
                effective_weight=effective,
            )
        )

    return details, round(pos_total, 4), round(neg_total, 4)


def calculate_icp_score(
    company: Company,
    signals: list[Signal],
    evidence_items: list[Evidence],
    target_filters: Optional[ResearchPlanFilters] = None,
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
) -> ComputedScore:
    """Calculate a deterministic, explainable ICP-fit score from company facts, signals, and evidence."""
    filters = target_filters or ResearchPlanFilters(
        geography=["India"],
        industries=["B2B SaaS"],
        employee_min=100,
        employee_max=1000,
    )
    weights = dict(config.weights)
    missing_inputs: list[str] = []
    factors: list[ScoreFactorOut] = []

    # 1. Employee-range fit (30 pts)
    emp_max_pts = weights["employee_range"]
    emp_evs = [e for e in evidence_items if e.claim_field == "employee_range"]
    emp_ev_ids = [e.id for e in emp_evs]
    has_emp_conflict = any(e.status == "conflicting" for e in emp_evs)
    has_emp_stale = bool(emp_evs) and all(e.status == "stale" for e in emp_evs)

    if company.employee_min is None or company.employee_max is None:
        emp_pts = 0.0
        emp_status = "missing"
        missing_inputs.append("employee_range")
        emp_rationale = "Employee count is unavailable (insufficient evidence); 0 points awarded."
    elif has_emp_conflict:
        emp_pts = round(emp_max_pts * config.conflict_multiplier, 1)
        emp_status = "conflicting"
        emp_rationale = (
            f"Conflicting headcount observations around '{company.employee_range_label}'; "
            f"penalized to {emp_pts}/{emp_max_pts} points."
        )
    elif filters.employee_min is not None and filters.employee_max is not None:
        within = (
            company.employee_min >= filters.employee_min
            and company.employee_max <= filters.employee_max
        )
        overlaps = (
            company.employee_max >= filters.employee_min
            and company.employee_min <= filters.employee_max
        )
        if within:
            base_pts = emp_max_pts
            emp_status = "stale_match" if has_emp_stale else "matched"
            emp_rationale = (
                f"{company.employee_range_label} fits target {filters.employee_min}-{filters.employee_max}"
                + (" (discounted 20% due to stale evidence)." if has_emp_stale else ".")
            )
        elif overlaps:
            base_pts = round(emp_max_pts * 0.65, 1)
            emp_status = "partial"
            emp_rationale = (
                f"{company.employee_range_label} partially overlaps target {filters.employee_min}-{filters.employee_max}."
            )
        else:
            base_pts = round(emp_max_pts * 0.15, 1)
            emp_status = "out_of_range"
            emp_rationale = (
                f"{company.employee_range_label} is outside target {filters.employee_min}-{filters.employee_max}."
            )
        emp_pts = round(base_pts * (config.stale_multiplier if has_emp_stale else 1.0), 1)
    else:
        base_pts = round(emp_max_pts * 0.65, 1)
        emp_pts = round(base_pts * (config.stale_multiplier if has_emp_stale else 1.0), 1)
        emp_status = "neutral"
        emp_rationale = f"Observed range {company.employee_range_label} (no strict headcount filter)."

    factors.append(
        ScoreFactorOut(
            factor="employee_range",
            label="Employee-range fit",
            awarded_points=emp_pts,
            max_points=emp_max_pts,
            status=emp_status,
            rationale=emp_rationale,
            evidence_ids=emp_ev_ids,
        )
    )

    # 2. Geography fit (25 pts)
    geo_max_pts = weights["geography"]
    loc_evs = [e for e in evidence_items if e.claim_field == "location"]
    loc_ev_ids = [e.id for e in loc_evs]
    has_geo_stale = bool(loc_evs) and all(e.status == "stale" for e in loc_evs)

    if not company.country:
        geo_pts, geo_status = 0.0, "missing"
        missing_inputs.append("geography")
        geo_rationale = "Country/location is missing; 0 points awarded."
    elif not filters.geography or company.country.lower() in {g.lower() for g in filters.geography}:
        geo_pts = round(geo_max_pts * (config.stale_multiplier if has_geo_stale else 1.0), 1)
        geo_status = "stale_match" if has_geo_stale else "matched"
        geo_rationale = (
            f"Country '{company.country}' matches target geography"
            + (" (discounted 20% due to stale evidence)." if has_geo_stale else ".")
        )
    else:
        geo_pts, geo_status = 0.0, "mismatch"
        geo_rationale = (
            f"Country '{company.country}' does not match {', '.join(filters.geography)}."
        )

    factors.append(
        ScoreFactorOut(
            factor="geography",
            label="Geography fit",
            awarded_points=geo_pts,
            max_points=geo_max_pts,
            status=geo_status,
            rationale=geo_rationale,
            evidence_ids=loc_ev_ids,
        )
    )

    # 3. Industry fit (25 pts)
    ind_max_pts = weights["industry"]
    ind_evs = [e for e in evidence_items if e.claim_field == "industry"]
    ind_ev_ids = [e.id for e in ind_evs]

    if not company.industry:
        ind_pts, ind_status = 0.0, "missing"
        missing_inputs.append("industry")
        ind_rationale = "Industry is missing; 0 points awarded."
    else:
        target_inds = {i.lower() for i in filters.industries}
        exact_match = (not target_inds) or (company.industry.lower() in target_inds)
        model_partial = (
            not exact_match
            and "b2b saas" in target_inds
            and company.business_model == "B2B SaaS"
        )
        if exact_match:
            ind_pts, ind_status = ind_max_pts, "matched"
            ind_rationale = f"Industry '{company.industry}' matches target category."
        elif model_partial:
            ind_pts, ind_status = round(ind_max_pts * 0.60, 1), "partial"
            ind_rationale = (
                f"Industry '{company.industry}' is adjacent, with B2B SaaS business model."
            )
        else:
            ind_pts, ind_status = 0.0, "mismatch"
            ind_rationale = (
                f"Industry '{company.industry}' is outside {', '.join(filters.industries)}."
            )

    factors.append(
        ScoreFactorOut(
            factor="industry",
            label="Industry fit",
            awarded_points=ind_pts,
            max_points=ind_max_pts,
            status=ind_status,
            rationale=ind_rationale,
            evidence_ids=ind_ev_ids,
        )
    )

    # 4. Signal fit (20 pts)
    sig_max_pts = weights["signal"]
    norm_details, pos_sum, neg_sum = normalize_signals(signals)
    sig_ev_ids = [s.evidence_id for s in signals if s.evidence_id]

    if not signals:
        sig_pts, sig_status = 0.0, "missing"
        missing_inputs.append("signals")
        sig_rationale = "No GTM signals observed; 0 points awarded (missing signals are not assumed positive)."
    else:
        # Neutral baseline 0.50 shifted by normalized (pos - neg) weighted signal mass
        net_ratio = max(0.0, min(1.0, 0.50 + (pos_sum - neg_sum) * 0.45))
        sig_pts = round(net_ratio * sig_max_pts, 1)
        if pos_sum > neg_sum:
            sig_status = "positive"
        elif neg_sum > pos_sum:
            sig_status = "negative"
        else:
            sig_status = "ambiguous"
        sig_rationale = (
            f"Normalized {len(signals)} signal(s) by strength, freshness & reliability: "
            f"positive={pos_sum:.2f}, negative={neg_sum:.2f}."
        )

    factors.append(
        ScoreFactorOut(
            factor="signal",
            label="Relevant signal fit",
            awarded_points=sig_pts,
            max_points=sig_max_pts,
            status=sig_status,
            rationale=sig_rationale,
            evidence_ids=sig_ev_ids,
        )
    )

    total = round(max(0.0, min(100.0, sum(f.awarded_points for f in factors))), 1)
    all_ev_refs = list(dict.fromkeys([e.id for e in evidence_items] + sig_ev_ids))

    return ComputedScore(
        total_score=total,
        formula_version=config.formula_version,
        score_type=config.score_type,
        weights=weights,
        factors=factors,
        evidence_refs=all_ev_refs,
        missing_inputs=missing_inputs,
        normalized_signals=norm_details,
        generated_at=utc_now(),
    )


def persist_company_score(
    db: Session,
    *,
    company: Company,
    research_job_id: Optional[str],
    target_filters: Optional[ResearchPlanFilters],
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
) -> Score:
    """Compute and store a deterministic Score row separated from raw facts."""
    computed = calculate_icp_score(
        company=company,
        signals=company.signals,
        evidence_items=company.evidence_records,
        target_filters=target_filters,
        config=config,
    )
    row = Score(
        id=f"scr_{uuid.uuid4().hex[:12]}",
        company_id=company.id,
        research_job_id=research_job_id,
        score_type=computed.score_type,
        total_score=computed.total_score,
        formula_version=computed.formula_version,
        factor_breakdown_json=[f.model_dump() for f in computed.factors],
        weights_json=computed.weights,
        evidence_refs_json=computed.evidence_refs,
        is_demo=company.is_demo,
        generated_at=computed.generated_at,
    )
    db.add(row)
    return row


def get_company_score_response(
    db: Session,
    entity_id: str,
    config: ScoringConfig = DEFAULT_SCORING_CONFIG,
) -> EntityScoreResponse:
    """Return latest stored score + signals and explanation metadata for UI consumption."""
    company = db.get(Company, entity_id)
    if company is None:
        raise NotFoundError("Company", entity_id)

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
        for s in sorted(company.signals, key=lambda x: x.freshness_days)
    ]

    latest = db.scalar(
        select(Score)
        .where(Score.company_id == company.id)
        .order_by(Score.generated_at.desc())
    )
    if latest is not None:
        factors = [ScoreFactorOut(**f) for f in latest.factor_breakdown_json]
        missing = [f.factor for f in factors if f.status == "missing"]
        return EntityScoreResponse(
            entity_id=company.id,
            entity_name=company.name,
            score_type=latest.score_type,
            total_score=latest.total_score,
            max_possible_score=config.max_possible_score,
            formula_version=latest.formula_version,
            weights=latest.weights_json,
            factors=factors,
            signals=signals_out,
            missing_inputs=missing,
            missing_input_policy=config.missing_input_policy,
            evidence_refs=latest.evidence_refs_json,
            is_demo=company.is_demo,
            generated_at=latest.generated_at,
        )

    computed = calculate_icp_score(
        company=company,
        signals=company.signals,
        evidence_items=company.evidence_records,
        config=config,
    )
    return EntityScoreResponse(
        entity_id=company.id,
        entity_name=company.name,
        score_type=computed.score_type,
        total_score=computed.total_score,
        max_possible_score=config.max_possible_score,
        formula_version=computed.formula_version,
        weights=computed.weights,
        factors=computed.factors,
        signals=signals_out,
        missing_inputs=computed.missing_inputs,
        missing_input_policy=config.missing_input_policy,
        evidence_refs=computed.evidence_refs,
        is_demo=company.is_demo,
        generated_at=computed.generated_at,
    )
