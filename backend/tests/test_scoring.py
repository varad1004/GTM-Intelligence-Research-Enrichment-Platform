"""Phase 6 unit and API tests for deterministic ICP scoring and signal normalization."""

from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.database.seed import seed_demo_data
from app.database.session import build_engine, get_db, init_db
from app.main import create_app
from app.models import Company, Evidence, Score, Signal
from app.schemas.api import ResearchPlanFilters
from app.services.scoring_service import (
    ScoringConfig,
    calculate_icp_score,
    compute_freshness_weight,
    normalize_signals,
)


def _setup_seeded_db(tmp_path: Path):
    engine = build_engine(f"sqlite:///{tmp_path / 'test_phase6.db'}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with session_factory() as db:
        seed_demo_data(db)
    return engine, session_factory


def test_same_inputs_always_produce_identical_score(tmp_path: Path) -> None:
    """Verify scoring is 100% deterministic across repeated evaluations."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    filters = ResearchPlanFilters(
        geography=["India"], industries=["B2B SaaS"], employee_min=100, employee_max=1000
    )

    with session_factory() as db:
        kaveri = db.get(Company, "cmp_demo_001")
        assert kaveri is not None
        first = calculate_icp_score(kaveri, kaveri.signals, kaveri.evidence_records, filters)
        second = calculate_icp_score(kaveri, kaveri.signals, kaveri.evidence_records, filters)

        assert first.total_score == second.total_score
        assert [f.model_dump() for f in first.factors] == [f.model_dump() for f in second.factors]
        assert first.total_score > 90.0

    engine.dispose()


def test_missing_inputs_never_receive_positive_or_full_credit(tmp_path: Path) -> None:
    """Verify missing employee_range, geography, industry, and signals receive 0 points."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    filters = ResearchPlanFilters(
        geography=["India"], industries=["B2B SaaS"], employee_min=100, employee_max=1000
    )

    with session_factory() as db:
        satpura = db.get(Company, "cmp_demo_007")
        assert satpura is not None
        satpura_score = calculate_icp_score(
            satpura, satpura.signals, satpura.evidence_records, filters
        )
        emp_factor = next(f for f in satpura_score.factors if f.factor == "employee_range")
        assert emp_factor.awarded_points == 0.0
        assert emp_factor.status == "missing"
        assert "employee_range" in satpura_score.missing_inputs

    # Completely blank company with no signals or evidence
    blank = Company(id="cmp_blank", name="Blank Co", is_demo=True)
    blank_score = calculate_icp_score(blank, [], [], filters)
    assert blank_score.total_score == 0.0
    assert set(blank_score.missing_inputs) == {"employee_range", "geography", "industry", "signals"}

    engine.dispose()


def test_observed_live_evidence_is_discounted_and_demo_is_not_verified(tmp_path: Path) -> None:
    """Observed claims get partial credit; seeded demo evidence remains explicitly demo."""
    now = datetime.now(timezone.utc)
    company = Company(
        id="cmp_observed_live",
        name="Observed Example Ltd",
        country="India",
        industry="B2B SaaS",
        employee_min=200,
        employee_max=500,
        employee_range_label="200-500 employees",
        is_demo=False,
    )
    observations = [
        Evidence(
            id=f"ev_{claim}",
            entity_type="company",
            entity_id=company.id,
            company_id=company.id,
            claim_field=claim,
            observed_value=value,
            source_url_or_id=f"https://example.test/{claim}",
            source_name="Test source",
            retrieved_at=now,
            evidence_type="observed_fact",
            status="observed",
            is_demo=False,
        )
        for claim, value in (
            ("employee_range", "200-500 employees"),
            ("location", "India"),
            ("industry", "B2B SaaS"),
        )
    ]

    score = calculate_icp_score(company, [], observations)
    assert score.total_score == 56.0
    assert all("observed" in factor.status for factor in score.factors[:3])
    assert next(f for f in score.factors if f.factor == "signal").awarded_points == 0

    demo_engine, demo_factory = _setup_seeded_db(tmp_path)
    with demo_factory() as db:
        demo_company = db.get(Company, "cmp_demo_001")
        assert demo_company is not None
        demo_score = calculate_icp_score(
            demo_company, demo_company.signals, demo_company.evidence_records
        )
        assert all(e.status != "verified" for e in demo_company.evidence_records)
        assert demo_company.is_demo is True
        assert "demo" in next(f for f in demo_score.factors if f.factor == "employee_range").status
    demo_engine.dispose()


def test_research_result_score_matches_persisted_and_entity_score(tmp_path: Path) -> None:
    """Verify a research result score, stored Score row, and score API stay identical."""
    engine, session_factory = _setup_seeded_db(tmp_path)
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
    client = TestClient(app)
    job = client.post(
        "/api/research",
        json={"prompt": "Find B2B SaaS companies in India with 100-1000 employees", "max_companies": 10},
    ).json()
    result_payload = client.get(
        f"/api/research/{job['id']}/results?page=1&page_size=20"
    ).json()

    assert result_payload["items"]
    for item in result_payload["items"]:
        score_row = client.get(f"/api/entities/{item['id']}/score").json()
        assert item["icp_score"] == score_row["total_score"]
        assert item["score_formula_version"] == score_row["formula_version"] == "v1.1"
        assert item["icp_score"] == pytest.approx(
            sum(factor["awarded_points"] for factor in score_row["factors"])
        )

    with session_factory() as db:
        stored = db.scalar(select(Score).where(Score.research_job_id == job["id"]))
        assert stored is not None
        assert stored.total_score == result_payload["items"][0]["icp_score"]
        assert len(stored.factor_breakdown_json) == 4

    engine.dispose()


def test_conflicting_and_stale_evidence_are_penalized_and_explained(tmp_path: Path) -> None:
    """Verify conflicting headcount receives 40% penalty and stale evidence receives 80% discount."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    filters = ResearchPlanFilters(
        geography=["India"], industries=["B2B SaaS"], employee_min=100, employee_max=1000
    )

    with session_factory() as db:
        deccan = db.get(Company, "cmp_demo_003")
        assert deccan is not None
        deccan_score = calculate_icp_score(
            deccan, deccan.signals, deccan.evidence_records, filters
        )
        deccan_emp = next(f for f in deccan_score.factors if f.factor == "employee_range")
        assert deccan_emp.status == "conflicting"
        assert deccan_emp.awarded_points == 12.0  # 40% of 30

        indus = db.get(Company, "cmp_demo_004")
        assert indus is not None
        indus_score = calculate_icp_score(
            indus, indus.signals, indus.evidence_records, filters
        )
        indus_emp = next(f for f in indus_score.factors if f.factor == "employee_range")
        indus_geo = next(f for f in indus_score.factors if f.factor == "geography")
        assert indus_emp.status == "stale_match"
        assert indus_emp.awarded_points == 24.0  # 80% of 30
        assert indus_geo.status == "stale_match"
        assert indus_geo.awarded_points == 20.0  # 80% of 25

    engine.dispose()


def test_signal_freshness_decay_and_polarity_normalization() -> None:
    """Verify signal normalization decays older signals and differentiates positive/negative/ambiguous."""
    assert compute_freshness_weight(10) == 1.0
    assert compute_freshness_weight(60) == 0.75
    assert compute_freshness_weight(120) == 0.50
    assert compute_freshness_weight(220) == 0.25

    pos_fresh = Signal(
        id="s1",
        company_id="c1",
        signal_type="funding_round",
        polarity="positive",
        strength=0.9,
        freshness_days=10,
        source_reliability=0.9,
        summary="Fresh Series B",
        observed_at=None,
    )
    neg_fresh = Signal(
        id="s2",
        company_id="c1",
        signal_type="layoffs_or_contraction",
        polarity="negative",
        strength=0.8,
        freshness_days=15,
        source_reliability=0.9,
        summary="Recent layoffs",
        observed_at=None,
    )
    amb_old = Signal(
        id="s3",
        company_id="c1",
        signal_type="market_rumor",
        polarity="ambiguous",
        strength=0.6,
        freshness_days=200,
        source_reliability=0.5,
        summary="Old rumor",
        observed_at=None,
    )

    details, pos_sum, neg_sum = normalize_signals([pos_fresh, neg_fresh, amb_old])
    assert len(details) == 3
    assert pos_sum == pytest.approx(0.81, abs=1e-4)
    assert neg_sum == pytest.approx(0.72, abs=1e-4)
    amb_detail = next(d for d in details if d.signal_id == "s3")
    assert amb_detail.freshness_weight == 0.25


def test_configurable_weights_and_score_api_contract(tmp_path: Path) -> None:
    """Verify single-location ScoringConfig overrides and GET /api/entities/{id}/score UI contract."""
    engine, session_factory = _setup_seeded_db(tmp_path)

    custom_cfg = ScoringConfig(
        formula_version="v1.0-custom",
        weights={
            "employee_range": 40.0,
            "geography": 20.0,
            "industry": 20.0,
            "signal": 20.0,
        },
    )
    with session_factory() as db:
        kaveri = db.get(Company, "cmp_demo_001")
        assert kaveri is not None
        custom_score = calculate_icp_score(
            kaveri, kaveri.signals, kaveri.evidence_records, config=custom_cfg
        )
        emp_factor = next(f for f in custom_score.factors if f.factor == "employee_range")
        assert emp_factor.max_points == 40.0
        assert emp_factor.awarded_points == 40.0
        assert custom_score.formula_version == "v1.0-custom"

    app = create_app()

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    resp = client.get("/api/entities/cmp_demo_006/score")
    assert resp.status_code == 200
    data = resp.json()
    assert data["is_derived"] is True
    assert data["formula_version"] == "v1.1"
    assert len(data["factors"]) == 4
    assert len(data["signals"]) == 2
    assert {s["polarity"] for s in data["signals"]} == {"positive", "negative"}
    assert "missing_input_policy" in data
    assert data["total_score"] == pytest.approx(sum(f["awarded_points"] for f in data["factors"]))

    engine.dispose()


def test_scoring_config_rejects_invalid_weights() -> None:
    """Verify ScoringConfig rejects negative weights, sums != 100, and missing keys."""
    with pytest.raises(ValueError, match="non-negative"):
        ScoringConfig(
            weights={
                "employee_range": -10.0,
                "geography": 40.0,
                "industry": 40.0,
                "signal": 30.0,
            }
        )

    with pytest.raises(ValueError, match="sum to 100.0"):
        ScoringConfig(
            weights={
                "employee_range": 50.0,
                "geography": 30.0,
                "industry": 30.0,
                "signal": 20.0,
            }
        )

    with pytest.raises(ValueError, match="exact keys"):
        ScoringConfig(weights={"employee_range": 50.0, "geography": 50.0})
