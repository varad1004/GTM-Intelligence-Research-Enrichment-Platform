"""Normalization and evidence-provenance analysis service.

Responsible for:
1. Persisting normalized adapter outputs (demo or future live providers) into
   relational models without overwriting conflicting observations.
2. Distinguishing observed facts from derived observations.
3. Detecting stale (>180 days), conflicting, and missing/insufficient evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.base import utc_now
from app.models import Company, Evidence, Person
from app.schemas.api import ConflictGroupOut, EvidenceItemOut

if TYPE_CHECKING:
    from app.tools.executor import ExecutionResult

STALE_EVIDENCE_THRESHOLD_DAYS = 180
REQUIRED_COMPANY_CLAIMS: tuple[str, ...] = (
    "company_identity",
    "employee_range",
    "industry",
    "location",
)
OBSERVED_EVIDENCE_TYPES = frozenset({"observed_fact", "person_record"})


@dataclass
class ProvenanceAnalysis:
    """Structured provenance summary for a company or person."""

    overall_status: str
    has_conflicts: bool
    has_stale_evidence: bool
    has_insufficient_evidence: bool
    items: list[EvidenceItemOut]
    observed_facts: list[EvidenceItemOut]
    derived_observations: list[EvidenceItemOut]
    conflicts: list[ConflictGroupOut]
    missing_claims: list[str]
    stale_evidence_ids: list[str]
    claim_coverage: dict[str, str]


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_source_identifier(source_url_or_id: str, is_demo: bool) -> str:
    cleaned = source_url_or_id.strip()
    if is_demo:
        return cleaned if cleaned.startswith("demo://") else f"demo://corpus/{cleaned.lstrip('/')}"
    if not (cleaned.startswith("https://") or cleaned.startswith("http://")):
        raise ValueError(f"Live provider evidence must preserve an http(s) source URL, got '{cleaned}'.")
    return cleaned


def upsert_normalized_results(db: Session, exec_result: ExecutionResult) -> list[Company]:
    """Normalize and persist adapter outputs into DB models, preserving conflicts."""
    persisted_companies: list[Company] = []

    for norm_c in exec_result.companies:
        existing = db.get(Company, norm_c.id)
        if existing is None:
            existing = Company(
                id=norm_c.id,
                name=norm_c.name,
                domain=norm_c.domain,
                country=norm_c.country,
                location_display=norm_c.location_display,
                industry=norm_c.industry,
                business_model=norm_c.business_model,
                employee_min=norm_c.employee_min,
                employee_max=norm_c.employee_max,
                employee_range_label=norm_c.employee_range_label,
                data_origin=norm_c.data_origin,
                is_demo=norm_c.is_demo,
                demo_label="DEMO_CORPUS" if norm_c.is_demo else None,
            )
            db.add(existing)
        else:
            existing.name = norm_c.name
            if norm_c.domain:
                existing.domain = norm_c.domain
            if norm_c.country:
                existing.country = norm_c.country
            if norm_c.location_display:
                existing.location_display = norm_c.location_display
            if norm_c.industry:
                existing.industry = norm_c.industry
            existing.business_model = norm_c.business_model or existing.business_model
            if norm_c.employee_min is not None:
                existing.employee_min = norm_c.employee_min
            if norm_c.employee_max is not None:
                existing.employee_max = norm_c.employee_max
            if norm_c.employee_range_label:
                existing.employee_range_label = norm_c.employee_range_label
            existing.data_origin = norm_c.data_origin
            existing.is_demo = norm_c.is_demo
        persisted_companies.append(existing)

    db.flush()

    for cid, people in exec_result.people_by_company.items():
        for norm_p in people:
            existing_person = db.get(Person, norm_p.id)
            if existing_person is None:
                db.add(
                    Person(
                        id=norm_p.id,
                        company_id=cid,
                        full_name=norm_p.full_name,
                        role_title=norm_p.role_title,
                        role_category=norm_p.role_category,
                        seniority=norm_p.seniority,
                        email_status=norm_p.email_status,
                        source_identifier=norm_p.source_identifier,
                        is_decision_maker=norm_p.is_decision_maker,
                        is_demo=norm_p.is_demo,
                    )
                )
            else:
                existing_person.company_id = cid
                existing_person.full_name = norm_p.full_name
                existing_person.role_title = norm_p.role_title
                existing_person.role_category = norm_p.role_category
                existing_person.seniority = norm_p.seniority
                existing_person.email_status = norm_p.email_status
                existing_person.source_identifier = norm_p.source_identifier
                existing_person.is_decision_maker = norm_p.is_decision_maker
                existing_person.is_demo = norm_p.is_demo

    db.flush()

    for cid, ev_list in exec_result.evidence_by_company.items():
        existing_for_company = db.scalars(
            select(Evidence).where(Evidence.company_id == cid)
        ).all()
        by_id = {e.id: e for e in existing_for_company}

        for norm_e in ev_list:
            if norm_e.id in by_id:
                continue

            safe_source = _validate_source_identifier(norm_e.source_url_or_id, norm_e.is_demo)
            observed_val = norm_e.observed_value.strip() if norm_e.observed_value else "Not available"
            status = norm_e.status
            if norm_e.is_demo and status not in {"conflicting", "insufficient", "stale"}:
                status = "demo"
            conflict_group = norm_e.conflict_group

            # Preserve conflicting source observations instead of overwriting earlier records
            same_claim = [
                e
                for e in existing_for_company
                if e.claim_field == norm_e.claim_field
                and e.status != "insufficient"
                and observed_val != "Not available"
                and (e.observed_value or "").strip().lower() != observed_val.lower()
            ]
            if same_claim:
                group_id = conflict_group or f"cg_{cid}_{norm_e.claim_field}"
                conflict_group = group_id
                status = "conflicting"
                for prior in same_claim:
                    prior.status = "conflicting"
                    prior.conflict_group = group_id

            new_ev = Evidence(
                id=norm_e.id,
                entity_type=norm_e.entity_type,
                entity_id=norm_e.entity_id,
                company_id=cid,
                person_id=norm_e.entity_id if norm_e.entity_type == "person" else None,
                claim_field=norm_e.claim_field,
                observed_value=observed_val,
                source_url_or_id=safe_source,
                source_name=norm_e.source_name,
                retrieved_at=_ensure_utc(norm_e.retrieved_at),
                evidence_type=norm_e.evidence_type,
                status=status,
                confidence=norm_e.confidence,
                supporting_excerpt=norm_e.supporting_excerpt,
                conflict_group=conflict_group,
                is_demo=norm_e.is_demo,
            )
            db.add(new_ev)
            existing_for_company.append(new_ev)
            by_id[new_ev.id] = new_ev

    db.flush()
    return persisted_companies


def analyze_entity_provenance(
    ev_rows: list[Evidence],
    *,
    entity_type: str = "company",
    reference_time: datetime | None = None,
) -> ProvenanceAnalysis:
    """Compute observed vs derived splits, conflicts, staleness, and missing claim gaps."""
    ref_utc = _ensure_utc(reference_time or utc_now())

    items: list[EvidenceItemOut] = []
    observed_facts: list[EvidenceItemOut] = []
    derived_observations: list[EvidenceItemOut] = []
    stale_ids: list[str] = []
    conflict_buckets: dict[tuple[str, str], list[EvidenceItemOut]] = {}

    for e in ev_rows:
        retrieved_utc = _ensure_utc(e.retrieved_at)
        age_days = max(0, (ref_utc - retrieved_utc).days)
        is_stale = (e.status == "stale") or (age_days > STALE_EVIDENCE_THRESHOLD_DAYS)
        if is_stale:
            effective_status = "stale"
        elif e.is_demo and e.status not in {"conflicting", "insufficient"}:
            effective_status = "demo"
        else:
            effective_status = e.status

        item = EvidenceItemOut(
            id=e.id,
            entity_type=e.entity_type,
            entity_id=e.entity_id,
            claim_field=e.claim_field,
            observed_value=e.observed_value or "Not available",
            source_url_or_id=e.source_url_or_id,
            source_name=e.source_name,
            retrieved_at=retrieved_utc,
            evidence_type=e.evidence_type,
            status=effective_status,
            is_stale=is_stale,
            age_days=age_days,
            confidence=e.confidence,
            supporting_excerpt=e.supporting_excerpt,
            conflict_group=e.conflict_group,
            is_demo=e.is_demo,
        )
        items.append(item)

        if e.evidence_type in OBSERVED_EVIDENCE_TYPES:
            observed_facts.append(item)
        else:
            derived_observations.append(item)

        if is_stale:
            stale_ids.append(e.id)

        if effective_status == "conflicting":
            bucket_key = (e.claim_field, e.conflict_group or f"cg_{e.claim_field}")
            conflict_buckets.setdefault(bucket_key, []).append(item)

    conflicts = [
        ConflictGroupOut(
            claim_field=claim_field,
            conflict_group=group_id,
            observations=obs,
        )
        for (claim_field, group_id), obs in sorted(conflict_buckets.items())
    ]

    # Build claim coverage across required fields (for companies)
    claim_coverage: dict[str, str] = {}
    target_claims = REQUIRED_COMPANY_CLAIMS if entity_type == "company" else ("decision_maker",)

    by_claim: dict[str, list[EvidenceItemOut]] = {}
    for item in items:
        by_claim.setdefault(item.claim_field, []).append(item)

    for claim in target_claims:
        group = by_claim.get(claim, [])
        if not group:
            claim_coverage[claim] = "missing"
        elif any(i.status == "conflicting" for i in group):
            claim_coverage[claim] = "conflicting"
        elif all(i.status == "insufficient" for i in group):
            claim_coverage[claim] = "insufficient"
        elif all(i.is_stale for i in group):
            claim_coverage[claim] = "stale"
        elif all(i.status == "observed" for i in group):
            claim_coverage[claim] = "observed"
        elif all(i.status == "demo" for i in group):
            claim_coverage[claim] = "demo"
        elif all(i.status == "verified" and not i.is_demo for i in group):
            claim_coverage[claim] = "verified"
        else:
            claim_coverage[claim] = "unverified"

    missing_claims = [
        claim
        for claim, status in claim_coverage.items()
        if status in {"missing", "insufficient"}
    ]

    has_conflicts = bool(conflicts)
    has_stale = bool(stale_ids)
    has_insufficient = (not items) or bool(missing_claims) or any(
        i.status == "insufficient" for i in items
    )

    if not items:
        overall = "insufficient"
    elif has_conflicts:
        overall = "conflicting"
    elif has_insufficient:
        overall = "partial"
    elif has_stale:
        overall = "stale"
    elif all(i.status == "demo" or i.is_demo for i in items):
        overall = "demo"
    elif all(i.status == "observed" for i in items):
        overall = "observed"
    elif all(i.status == "verified" and not i.is_demo for i in items):
        overall = "verified"
    else:
        overall = "unverified"

    return ProvenanceAnalysis(
        overall_status=overall,
        has_conflicts=has_conflicts,
        has_stale_evidence=has_stale,
        has_insufficient_evidence=has_insufficient,
        items=items,
        observed_facts=observed_facts,
        derived_observations=derived_observations,
        conflicts=conflicts,
        missing_claims=missing_claims,
        stale_evidence_ids=stale_ids,
        claim_coverage=claim_coverage,
    )
