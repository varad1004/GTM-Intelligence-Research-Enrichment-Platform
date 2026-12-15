"""Deterministic DemoDataAdapter backed by the seeded relational demo corpus."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Company, Evidence, Person
from app.tools.base import (
    AccountSearchInput,
    AccountSearchOutput,
    DataProviderAdapter,
    EnrichmentToolInput,
    EnrichmentToolOutput,
    EvidenceFetchInput,
    EvidenceFetchOutput,
    NormalizedCompany,
    NormalizedEvidence,
    NormalizedPerson,
    PersonDiscoveryInput,
    PersonDiscoveryOutput,
    ToolExecutionError,
)


class DemoDataAdapter(DataProviderAdapter):
    """Implements DataProviderAdapter against the local seeded demo corpus."""

    adapter_name = "demo_corpus_adapter"
    is_demo = True

    def __init__(self, db: Session) -> None:
        self.db = db

    def account_search(self, params: AccountSearchInput) -> AccountSearchOutput:
        rows = self.db.scalars(
            select(Company).where(Company.is_demo.is_(True)).order_by(Company.id.asc())
        ).all()
        matched: list[NormalizedCompany] = []

        for c in rows:
            if params.company_names:
                name_haystack = f"{c.name} {c.domain or ''}".lower()
                if not any(q.lower() in name_haystack for q in params.company_names):
                    continue
            if params.geography:
                if not c.country or c.country.lower() not in {g.lower() for g in params.geography}:
                    continue
            if params.industries:
                target_inds = {i.lower() for i in params.industries}
                # Apply strict industry matching for deterministic request behavior.
                ind_ok = bool(c.industry and c.industry.lower() in target_inds)
                if not ind_ok:
                    continue
            if params.employee_min is not None and params.employee_max is not None:
                if c.employee_min is not None and c.employee_max is not None:
                    if c.employee_max < params.employee_min or c.employee_min > params.employee_max:
                        continue

            matched.append(
                NormalizedCompany(
                    id=c.id,
                    name=c.name,
                    domain=c.domain,
                    country=c.country,
                    location_display=c.location_display,
                    industry=c.industry,
                    business_model=c.business_model,
                    employee_min=c.employee_min,
                    employee_max=c.employee_max,
                    employee_range_label=c.employee_range_label,
                    is_demo=c.is_demo,
                    data_origin=c.data_origin,
                )
            )

        bounded = matched[: params.limit]
        return AccountSearchOutput(
            companies=bounded,
            total_matched=len(bounded),
            adapter_name=self.adapter_name,
            is_demo=True,
        )

    def person_discovery(self, params: PersonDiscoveryInput) -> PersonDiscoveryOutput:
        if not params.company_ids:
            return PersonDiscoveryOutput(
                people_by_company={},
                total_people=0,
                adapter_name=self.adapter_name,
                is_demo=True,
            )

        people = self.db.scalars(
            select(Person)
            .where(Person.company_id.in_(params.company_ids), Person.is_demo.is_(True))
            .order_by(Person.is_decision_maker.desc(), Person.id.asc())
        ).all()

        target_roles = {r.lower() for r in params.target_roles}
        grouped: dict[str, list[NormalizedPerson]] = {cid: [] for cid in params.company_ids}
        total = 0

        for p in people:
            # Prefer matching role categories first while preserving decision makers
            role_match = (not target_roles) or (p.role_category.lower() in target_roles) or p.is_decision_maker
            if not role_match:
                continue
            grouped.setdefault(p.company_id, []).append(
                NormalizedPerson(
                    id=p.id,
                    company_id=p.company_id,
                    full_name=p.full_name,
                    role_title=p.role_title,
                    role_category=p.role_category,
                    seniority=p.seniority,
                    email_status=p.email_status,
                    source_identifier=p.source_identifier,
                    is_decision_maker=p.is_decision_maker,
                    is_demo=p.is_demo,
                )
            )
            total += 1

        return PersonDiscoveryOutput(
            people_by_company=grouped,
            total_people=total,
            adapter_name=self.adapter_name,
            is_demo=True,
        )

    def evidence_fetch(self, params: EvidenceFetchInput) -> EvidenceFetchOutput:
        if not params.company_ids:
            return EvidenceFetchOutput(
                evidence_by_company={},
                total_evidence=0,
                missing_fields_by_company={},
                adapter_name=self.adapter_name,
                is_demo=True,
            )

        rows = self.db.scalars(
            select(Evidence)
            .where(Evidence.company_id.in_(params.company_ids), Evidence.is_demo.is_(True))
            .order_by(Evidence.claim_field.asc(), Evidence.retrieved_at.desc())
        ).all()

        grouped: dict[str, list[NormalizedEvidence]] = {cid: [] for cid in params.company_ids}
        for e in rows:
            grouped.setdefault(e.company_id, []).append(
                NormalizedEvidence(
                    id=e.id,
                    entity_type=e.entity_type,
                    entity_id=e.entity_id,
                    company_id=e.company_id,
                    claim_field=e.claim_field,
                    observed_value=e.observed_value or "Not available",
                    source_url_or_id=e.source_url_or_id,
                    source_name=e.source_name,
                    retrieved_at=e.retrieved_at,
                    evidence_type=e.evidence_type,
                    status=e.status,
                    confidence=e.confidence,
                    supporting_excerpt=e.supporting_excerpt,
                    conflict_group=e.conflict_group,
                    is_demo=e.is_demo,
                )
            )

        missing_by_company: dict[str, list[str]] = {}
        req_fields = set(params.required_fields)
        for cid in params.company_ids:
            observed_fields = {
                ev.claim_field for ev in grouped.get(cid, []) if ev.status != "insufficient"
            }
            missing = sorted(req_fields - observed_fields)
            if missing:
                missing_by_company[cid] = missing

        return EvidenceFetchOutput(
            evidence_by_company=grouped,
            total_evidence=len(rows),
            missing_fields_by_company=missing_by_company,
            adapter_name=self.adapter_name,
            is_demo=True,
        )

    def run_enrichment(self, params: EnrichmentToolInput) -> EnrichmentToolOutput:
        company = self.db.get(Company, params.company_id)
        if company is None:
            raise ToolExecutionError("missing_entity", f"Company '{params.company_id}' not found.")

        if params.operation_name == "find_decision_maker":
            execs = [
                p
                for p in sorted(company.people, key=lambda x: x.id)
                if p.role_category in {"CEO", "Founder", "CTO", "CRO"}
            ]
            if execs:
                lead = execs[0]
                return EnrichmentToolOutput(
                    company_id=company.id,
                    operation_name=params.operation_name,
                    status="completed",
                    summary=f"{lead.full_name} — {lead.role_title}",
                    data={
                        "person_id": lead.id,
                        "full_name": lead.full_name,
                        "role_title": lead.role_title,
                        "is_demo": lead.is_demo,
                    },
                    is_demo=True,
                )
            return EnrichmentToolOutput(
                company_id=company.id,
                operation_name=params.operation_name,
                status="completed",
                summary="No CEO/Founder in demo corpus; requires external discovery.",
                data={"status": "not_available", "is_demo": True},
                is_demo=True,
            )

        if params.operation_name == "verify_company_profile":
            return EnrichmentToolOutput(
                company_id=company.id,
                operation_name=params.operation_name,
                status="completed",
                summary=(
                    f"{company.name}: {company.employee_range_label or 'Headcount not available'} | "
                    f"{company.location_display or 'Location not available'}"
                ),
                data={
                    "employee_range": company.employee_range_label or "Not available",
                    "location": company.location_display or "Not available",
                    "is_demo": company.is_demo,
                },
                is_demo=True,
            )

        raise ToolExecutionError(
            "unsupported_operation",
            f"Enrichment operation '{params.operation_name}' is not supported.",
        )
