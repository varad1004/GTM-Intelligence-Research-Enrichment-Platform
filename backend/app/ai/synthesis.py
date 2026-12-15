"""Evidence-grounded synthesis utilities.

All synthesized claims must trace directly to retrieved Evidence/Signal records
or state explicitly that evidence is missing, conflicting, or stale.
"""

from __future__ import annotations

from app.models import Company, Person, Score, Signal
from app.schemas.api import GroundedClaimOut
from app.services.normalization_service import ProvenanceAnalysis


def synthesize_company_claims(
    *,
    company: Company,
    people: list[Person],
    signals: list[Signal],
    provenance: ProvenanceAnalysis,
    score_row: Score | None,
) -> tuple[list[GroundedClaimOut], str]:
    """Generate grounded per-claim statements and a deterministic rationale."""
    claims: list[GroundedClaimOut] = []
    by_field: dict[str, list] = {}
    for ev in provenance.items:
        by_field.setdefault(ev.claim_field, []).append(ev)

    field_values = {
        "company_identity": f"{company.name} ({company.domain or 'domain not available'})",
        "location": company.location_display or "Not available",
        "industry": company.industry or "Not available",
        "employee_range": company.employee_range_label or "Not available",
    }

    for field_name, display_val in field_values.items():
        evs = by_field.get(field_name, [])
        ev_ids = [e.id for e in evs]
        cov_status = provenance.claim_coverage.get(field_name, "missing")

        if cov_status == "conflicting":
            distinct = " vs ".join(dict.fromkeys(e.observed_value for e in evs))
            claims.append(
                GroundedClaimOut(
                    claim=field_name,
                    value=f"Conflicting observations: {distinct}",
                    status="conflicting",
                    evidence_ids=ev_ids,
                )
            )
        elif cov_status in {"missing", "insufficient"} or display_val == "Not available":
            claims.append(
                GroundedClaimOut(
                    claim=field_name,
                    value="Not available (insufficient evidence)",
                    status="insufficient" if evs else "missing",
                    evidence_ids=ev_ids,
                )
            )
        elif cov_status == "stale":
            claims.append(
                GroundedClaimOut(
                    claim=field_name,
                    value=f"{display_val} (stale evidence)",
                    status="stale",
                    evidence_ids=ev_ids,
                )
            )
        elif cov_status == "demo":
            claims.append(
                GroundedClaimOut(
                    claim=field_name,
                    value=f"{display_val} (demo data; not independently verified)",
                    status="demo",
                    evidence_ids=ev_ids,
                )
            )
        elif cov_status == "observed":
            claims.append(
                GroundedClaimOut(
                    claim=field_name,
                    value=f"{display_val} (observed in live sources)",
                    status="observed",
                    evidence_ids=ev_ids,
                )
            )
        elif cov_status == "verified":
            claims.append(
                GroundedClaimOut(
                    claim=field_name,
                    value=display_val,
                    status="verified",
                    evidence_ids=ev_ids,
                )
            )
        else:
            claims.append(
                GroundedClaimOut(
                    claim=field_name,
                    value=f"{display_val} (unverified)",
                    status="unverified",
                    evidence_ids=ev_ids,
                )
            )

    # Decision-maker claim grounded in Person records and any decision_maker evidence
    dm_evs = by_field.get("decision_maker", [])
    if people:
        lead = people[0]
        decision_status = (
            "conflicting"
            if any(e.status == "conflicting" for e in dm_evs)
            else "demo"
            if lead.is_demo
            else "verified"
            if dm_evs and all(e.status == "verified" and not e.is_demo for e in dm_evs)
            else "observed"
            if dm_evs
            else "observed_unlinked"
        )
        claims.append(
            GroundedClaimOut(
                claim="decision_maker",
                value=(
                    "Conflicting observations: "
                    + " vs ".join(dict.fromkeys(e.observed_value for e in dm_evs))
                    if decision_status == "conflicting"
                    else f"{lead.full_name} — {lead.role_title} (demo data)"
                    if decision_status == "demo"
                    else f"{lead.full_name} — {lead.role_title}"
                ),
                status=decision_status,
                evidence_ids=[e.id for e in dm_evs],
            )
        )
    else:
        claims.append(
            GroundedClaimOut(
                claim="decision_maker",
                value="Not available (no decision-maker retrieved)",
                status="missing",
                evidence_ids=[],
            )
        )

    # Compose deterministic grounded rationale citing only observed records
    notes: list[str] = []
    if score_row is not None:
        notes.append(f"ICP Score {score_row.total_score}/100 ({score_row.formula_version}).")
    if provenance.has_conflicts:
        conflict_fields = ", ".join(c.claim_field for c in provenance.conflicts)
        notes.append(f"Conflicting sources preserved for: {conflict_fields}.")
    if provenance.has_stale_evidence:
        notes.append(f"Contains stale evidence ({len(provenance.stale_evidence_ids)} record(s)).")
    if provenance.missing_claims:
        notes.append(f"Missing/insufficient evidence for: {', '.join(provenance.missing_claims)}.")
    if signals:
        pos = sum(1 for s in signals if s.polarity == "positive")
        neg = sum(1 for s in signals if s.polarity == "negative")
        amb = sum(1 for s in signals if s.polarity == "ambiguous")
        notes.append(f"Signals: {pos} positive, {neg} negative, {amb} ambiguous.")
    if not notes:
        notes.append("Insufficient evidence retrieved to synthesize fit rationale.")

    return claims, " ".join(notes)


def synthesize_entity_evidence_summary(
    *, entity_name: str, provenance: ProvenanceAnalysis
) -> str:
    """Create a concise grounded summary for EntityEvidenceResponse."""
    if not provenance.items:
        return f"Insufficient evidence retrieved for {entity_name}."

    parts = [
        f"{len(provenance.observed_facts)} observed fact(s) and "
        f"{len(provenance.derived_observations)} derived observation(s) for {entity_name}."
    ]
    if provenance.conflicts:
        parts.append(f"Preserved {len(provenance.conflicts)} conflict group(s).")
    if provenance.stale_evidence_ids:
        parts.append(f"Flagged {len(provenance.stale_evidence_ids)} stale record(s).")
    if provenance.missing_claims:
        parts.append(f"Gaps on: {', '.join(provenance.missing_claims)}.")
    return " ".join(parts)
