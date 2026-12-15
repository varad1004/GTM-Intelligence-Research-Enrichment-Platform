"""Phase 5 tests for evidence normalization, conflict preservation, staleness, gaps, and synthesis."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.ai.planner import StrictResearchPlan
from app.core.config import Settings, get_settings
from app.database.seed import seed_demo_data
from app.database.session import build_engine, get_db, init_db
from app.main import create_app
from app.models import Company, Evidence, Person, ResearchJob
from app.schemas.api import ResearchPlanFilters
from app.services.normalization_service import (
    analyze_entity_provenance,
    upsert_normalized_results,
)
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
    ToolRegistry,
)
from app.tools.executor import ExecutionResult, PlanExecutor


class MockProductionAdapter(DataProviderAdapter):
    """Non-demo adapter implementing the exact same DataProviderAdapter boundary."""

    adapter_name = "mock_live_provider"
    is_demo = False

    def account_search(self, params: AccountSearchInput) -> AccountSearchOutput:
        return AccountSearchOutput(
            companies=[
                NormalizedCompany(
                    id="cmp_live_001",
                    name="TestLive SaaS Corp",
                    domain="testlive.example",
                    country="India",
                    location_display="Bengaluru, India",
                    industry="B2B SaaS",
                    business_model="B2B SaaS",
                    employee_min=200,
                    employee_max=400,
                    employee_range_label="200-400",
                    is_demo=False,
                    data_origin="live",
                )
            ],
            total_matched=1,
            adapter_name=self.adapter_name,
            is_demo=False,
        )

    def person_discovery(self, params: PersonDiscoveryInput) -> PersonDiscoveryOutput:
        return PersonDiscoveryOutput(
            people_by_company={
                "cmp_live_001": [
                    NormalizedPerson(
                        id="per_live_001",
                        company_id="cmp_live_001",
                        full_name="Riya Sen",
                        role_title="CEO",
                        role_category="CEO",
                        seniority="C-Suite",
                        email_status="verified",
                        source_identifier="https://example.org/leadership/riya",
                        is_decision_maker=True,
                        is_demo=False,
                    )
                ]
            },
            total_people=1,
            adapter_name=self.adapter_name,
            is_demo=False,
        )

    def evidence_fetch(self, params: EvidenceFetchInput) -> EvidenceFetchOutput:
        now = datetime.now(timezone.utc)
        return EvidenceFetchOutput(
            evidence_by_company={
                "cmp_live_001": [
                    NormalizedEvidence(
                        id="evd_live_001",
                        entity_type="company",
                        entity_id="cmp_live_001",
                        company_id="cmp_live_001",
                        claim_field="employee_range",
                        observed_value="200-400 employees",
                        source_url_or_id="https://example.org/filings/cmp_live_001",
                        source_name="Public Filing Registry",
                        retrieved_at=now - timedelta(days=3),
                        evidence_type="observed_fact",
                        status="verified",
                        confidence=0.95,
                        is_demo=False,
                    )
                ]
            },
            total_evidence=1,
            missing_fields_by_company={},
            adapter_name=self.adapter_name,
            is_demo=False,
        )

    def run_enrichment(self, params: EnrichmentToolInput) -> EnrichmentToolOutput:
        return EnrichmentToolOutput(
            company_id=params.company_id,
            operation_name=params.operation_name,
            status="completed",
            summary="verified",
            is_demo=False,
        )


def _setup_api_client(tmp_path: Path):
    db_path = tmp_path / "test_phase5.db"
    engine = build_engine(f"sqlite:///{db_path}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with session_factory() as db:
        seed_demo_data(db)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        demo_mode=True,
        data_provider="demo",
        llm_provider="none",
        llm_api_key="",
    )

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return engine, session_factory, TestClient(app)


def test_evidence_endpoint_separates_observed_vs_derived_and_preserves_conflicts(
    tmp_path: Path,
) -> None:
    """Verify observed vs derived split and preserved conflict groups on cmp_demo_001 & cmp_demo_003."""
    engine, _, client = _setup_api_client(tmp_path)

    # cmp_demo_001 has both observed facts and signal_observation (derived)
    kaveri = client.get("/api/entities/cmp_demo_001/evidence").json()
    assert len(kaveri["observed_facts"]) >= 4
    assert len(kaveri["derived_observations"]) >= 1
    assert all(i["evidence_type"] in {"observed_fact", "person_record"} for i in kaveri["observed_facts"])
    assert all(
        i["evidence_type"] in {"derived_value", "signal_observation"}
        for i in kaveri["derived_observations"]
    )
    assert kaveri["conflicts"] == []
    assert kaveri["missing_claims"] == []

    # cmp_demo_003 preserves both conflicting employee_range observations
    deccan = client.get("/api/entities/cmp_demo_003/evidence").json()
    assert deccan["has_conflicts"] is True
    assert len(deccan["conflicts"]) == 1
    conflict = deccan["conflicts"][0]
    assert conflict["claim_field"] == "employee_range"
    assert conflict["conflict_group"] == "cg_cmp_demo_003_emp"
    assert {obs["observed_value"] for obs in conflict["observations"]} == {
        "400-600 employees",
        "850-1100 employees",
    }

    engine.dispose()


def test_missing_and_stale_evidence_explicitly_reported(tmp_path: Path) -> None:
    """Verify stale evidence (age > 180d) and missing/insufficient claims are surfaced explicitly."""
    engine, session_factory, client = _setup_api_client(tmp_path)

    # cmp_demo_004 has stale evidence
    indus = client.get("/api/entities/cmp_demo_004/evidence").json()
    assert indus["has_stale_evidence"] is True
    assert len(indus["stale_evidence_ids"]) >= 3
    assert any(item["is_stale"] and item["age_days"] > 180 for item in indus["evidence"])

    # cmp_demo_007 has explicit insufficient employee_range evidence
    satpura = client.get("/api/entities/cmp_demo_007/evidence").json()
    assert satpura["has_insufficient_evidence"] is True
    assert "employee_range" in satpura["missing_claims"]
    assert satpura["claim_coverage"]["employee_range"] == "insufficient"

    # Age-based staleness check even if DB status was originally "verified"
    ref_time = datetime(2026, 12, 10, tzinfo=timezone.utc)
    aged_ev = Evidence(
        id="evd_age_test",
        entity_type="company",
        entity_id="cmp_demo_001",
        company_id="cmp_demo_001",
        claim_field="industry",
        observed_value="B2B SaaS",
        source_url_or_id="demo://corpus/age_test",
        source_name="Demo Registry",
        retrieved_at=ref_time - timedelta(days=200),
        evidence_type="observed_fact",
        status="verified",
        is_demo=True,
    )
    analysis = analyze_entity_provenance([aged_ev], entity_type="company", reference_time=ref_time)
    assert analysis.has_stale_evidence is True
    assert analysis.stale_evidence_ids == ["evd_age_test"]
    assert analysis.items[0].status == "stale"

    # Company with zero evidence records reports all required claims missing
    empty_analysis = analyze_entity_provenance([], entity_type="company", reference_time=ref_time)
    assert empty_analysis.overall_status == "insufficient"
    assert set(empty_analysis.missing_claims) == {
        "company_identity",
        "employee_range",
        "industry",
        "location",
    }

    engine.dispose()


def test_grounded_synthesis_on_research_results_cites_evidence_and_gaps(tmp_path: Path) -> None:
    """Verify /results returns grounded_claims tied to evidence IDs and explicit missing gaps."""
    engine, _, client = _setup_api_client(tmp_path)

    job = client.post(
        "/api/research",
        json={"prompt": "Find B2B SaaS companies in India with 100-1000 employees"},
    ).json()
    results = client.get(f"/api/research/{job['id']}/results?page=1&page_size=20").json()
    by_id = {item["id"]: item for item in results["items"]}

    satpura = by_id["cmp_demo_007"]
    kaveri = by_id["cmp_demo_001"]
    assert kaveri["is_demo"] is True
    assert kaveri["evidence_status"] == "demo"
    assert all(claim["status"] != "verified" for claim in kaveri["grounded_claims"])
    assert any("demo data" in claim["value"].lower() for claim in kaveri["grounded_claims"])
    assert satpura["employee_range"] == "Not available"
    assert "employee_range" in satpura["missing_claims"]
    emp_claim = next(c for c in satpura["grounded_claims"] if c["claim"] == "employee_range")
    assert emp_claim["status"] == "insufficient"
    assert "Not available" in emp_claim["value"]

    deccan = by_id["cmp_demo_003"]
    assert deccan["has_conflicts"] is True
    deccan_emp = next(c for c in deccan["grounded_claims"] if c["claim"] == "employee_range")
    assert deccan_emp["status"] == "conflicting"
    assert set(deccan_emp["evidence_ids"]) == {"evd_demo_014", "evd_demo_015"}

    engine.dispose()


def test_normalization_persists_live_adapter_and_preserves_new_conflicts(tmp_path: Path) -> None:
    """Verify non-demo adapter uses identical interface and conflicting observations are never overwritten."""
    engine, session_factory, _ = _setup_api_client(tmp_path)

    plan = StrictResearchPlan(
        objective="Live adapter parity test",
        filters=ResearchPlanFilters(geography=["India"], industries=["B2B SaaS"]),
        target_company_count=5,
        operations=["account_search", "person_discovery", "evidence_fetch"],
        status="ready",
    )

    with session_factory() as db:
        job = ResearchJob(id="res_live_parity", prompt_text="live test", status="running", is_demo=False)
        db.add(job)
        db.flush()

        executor = PlanExecutor(ToolRegistry(MockProductionAdapter()))
        exec_result = executor.execute_plan(db, research_job_id=job.id, plan=plan)
        persisted = upsert_normalized_results(db, exec_result)
        db.commit()

        assert len(persisted) == 1
        assert persisted[0].id == "cmp_live_001"
        assert persisted[0].is_demo is False
        assert persisted[0].people[0].full_name == "Riya Sen"

        # Now feed a conflicting observation from a second source for the same company & claim_field
        second_exec = ExecutionResult(
            status="completed",
            companies=exec_result.companies,
            evidence_by_company={
                "cmp_live_001": [
                    NormalizedEvidence(
                        id="evd_live_002",
                        entity_type="company",
                        entity_id="cmp_live_001",
                        company_id="cmp_live_001",
                        claim_field="employee_range",
                        observed_value="500-900 employees",
                        source_url_or_id="https://example.org/other-source/cmp_live_001",
                        source_name="Secondary Workforce Report",
                        retrieved_at=datetime.now(timezone.utc),
                        evidence_type="observed_fact",
                        status="verified",
                        confidence=0.80,
                        is_demo=False,
                    )
                ]
            },
        )
        upsert_normalized_results(db, second_exec)
        db.commit()

        ev_rows = db.scalars(
            select(Evidence).where(Evidence.company_id == "cmp_live_001")
        ).all()
        assert len(ev_rows) == 2
        assert all(e.status == "conflicting" for e in ev_rows)
        assert {e.observed_value for e in ev_rows} == {
            "200-400 employees",
            "500-900 employees",
        }

    engine.dispose()


def test_named_company_lookup_from_demo_corpus_and_non_existent_company(tmp_path: Path) -> None:
    """Verify named-company query returns exact demo match and 0 matches for absent external companies."""
    engine, _, client = _setup_api_client(tmp_path)

    # 1. Existing demo company lookup using {"query": ...}
    kaveri_job = client.post(
        "/api/research",
        json={
            "query": "Find information about KaveriFlow Systems, including its company profile, industry, employee range, website, and available supporting evidence."
        },
    )
    assert kaveri_job.status_code == 201
    job_data = kaveri_job.json()
    assert job_data["status"] == "completed"
    assert job_data["result_count"] == 1
    assert job_data["plan"]["filters"]["company_names"] == ["KaveriFlow Systems"]

    results = client.get(f"/api/research/{job_data['id']}/results").json()
    assert results["items"][0]["id"] == "cmp_demo_001"
    assert results["items"][0]["domain"] == "kaveriflow-demo.example"

    # 2. Absent company ("Microsoft") returns 0 matches honestly without fabrication
    ms_job = client.post(
        "/api/research",
        json={
            "query": "Find information about Microsoft, including its company profile, industry, employee range, website, and available supporting evidence."
        },
    ).json()
    assert ms_job["status"] == "completed"
    assert ms_job["result_count"] == 0

    engine.dispose()


def test_live_normalization_persists_entities_evidence_and_conflicts(tmp_path: Path) -> None:
    engine, session_factory, _ = _setup_api_client(tmp_path)

    company_id = "cmp_live_phase4"
    person_id = "per_live_phase4"
    retrieved = datetime.now(timezone.utc)

    first = ExecutionResult(
        status="completed",
        companies=[
            NormalizedCompany(
                id=company_id,
                name="Live SaaS Example",
                domain="live-example.com",
                country="India",
                location_display="Bengaluru, India",
                industry="B2B SaaS",
                employee_min=100,
                employee_max=1000,
                employee_range_label="100-1000 employees",
                is_demo=False,
                data_origin="tavily_live",
            )
        ],
        people_by_company={
            company_id: [
                NormalizedPerson(
                    id=person_id,
                    company_id=company_id,
                    full_name="Asha Rao",
                    role_title="CEO",
                    role_category="CEO",
                    seniority="executive",
                    email_status="not_available",
                    source_identifier="https://example.com/leadership",
                    is_decision_maker=True,
                    is_demo=False,
                )
            ]
        },
        evidence_by_company={
            company_id: [
                NormalizedEvidence(
                    id="evd_live_phase4_employee",
                    entity_type="company",
                    entity_id=company_id,
                    company_id=company_id,
                    claim_field="employee_range",
                    observed_value="100-1000 employees",
                    source_url_or_id="https://example.com/profile",
                    source_name="Example Company Profile",
                    retrieved_at=retrieved,
                    evidence_type="observed_fact",
                    status="observed",
                    confidence=0.88,
                    supporting_excerpt="The company has 100-1000 employees.",
                    is_demo=False,
                ),
                NormalizedEvidence(
                    id="evd_live_phase4_person",
                    entity_type="person",
                    entity_id=person_id,
                    company_id=company_id,
                    claim_field="decision_maker",
                    observed_value="Asha Rao — CEO",
                    source_url_or_id="https://example.com/leadership",
                    source_name="Leadership Profile",
                    retrieved_at=retrieved,
                    evidence_type="person_record",
                    status="observed",
                    confidence=0.91,
                    supporting_excerpt="Asha Rao is the CEO.",
                    is_demo=False,
                ),
            ]
        },
    )

    with session_factory() as db:
        persisted = upsert_normalized_results(db, first)
        db.commit()

        company = db.get(Company, company_id)
        assert company is not None
        assert company.is_demo is False
        assert company.data_origin == "tavily_live"
        assert company.employee_min == 100
        assert company.employee_max == 1000

        person = db.get(Person, person_id)
        assert person is not None
        assert person.company_id == company_id
        assert person.full_name == "Asha Rao"

        evidence_rows = db.scalars(select(Evidence).where(Evidence.company_id == company_id)).all()
        assert len(evidence_rows) == 2
        assert all(row.is_demo is False for row in evidence_rows)
        assert all(row.retrieved_at is not None for row in evidence_rows)
        assert {row.source_url_or_id for row in evidence_rows} == {
            "https://example.com/profile",
            "https://example.com/leadership",
        }

        second = ExecutionResult(
            status="completed",
            evidence_by_company={
                company_id: [
                    NormalizedEvidence(
                        id="evd_live_phase4_employee_conflict",
                        entity_type="company",
                        entity_id=company_id,
                        company_id=company_id,
                        claim_field="employee_range",
                        observed_value="500-2000 employees",
                        source_url_or_id="https://example.org/other-profile",
                        source_name="Secondary Profile",
                        retrieved_at=datetime.now(timezone.utc),
                        evidence_type="observed_fact",
                        status="observed",
                        is_demo=False,
                    )
                ]
            },
        )
        upsert_normalized_results(db, second)
        db.commit()

        conflict_rows = db.scalars(
            select(Evidence).where(
                Evidence.company_id == company_id,
                Evidence.claim_field == "employee_range",
            )
        ).all()
        assert len(conflict_rows) == 2
        assert all(row.status == "conflicting" for row in conflict_rows)
        assert len({row.conflict_group for row in conflict_rows}) == 1

        missing_only = ExecutionResult(status="completed", evidence_by_company={company_id: []})
        upsert_normalized_results(db, missing_only)
        provenance = analyze_entity_provenance(company.evidence_records, entity_type="company")
        assert provenance.has_conflicts is True
        assert provenance.claim_coverage["employee_range"] == "conflicting"

    engine.dispose()
