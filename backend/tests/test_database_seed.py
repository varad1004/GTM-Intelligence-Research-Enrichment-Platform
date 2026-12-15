"""Tests for Phase 2 relational models, PostgreSQL URL normalization, and demo seed idempotency."""

from pathlib import Path

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.database.seed import seed_demo_data
from app.database.session import build_engine, init_db, normalize_database_url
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


def _create_test_session(tmp_path: Path):
    db_file = tmp_path / "test_phase2.db"
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return engine, session_factory


def test_normalize_database_url_supports_postgresql_variants() -> None:
    """Verify postgres:// and postgresql:// normalize to psycopg v3 driver URLs."""
    assert (
        normalize_database_url("postgres://user:pass@host:5432/db")
        == "postgresql+psycopg://user:pass@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql://user:pass@host:5432/db")
        == "postgresql+psycopg://user:pass@host:5432/db"
    )
    assert normalize_database_url("sqlite:///./outmate_dev.db") == "sqlite:///./outmate_dev.db"


def test_all_nine_tables_exist(tmp_path: Path) -> None:
    """Verify all 9 required relational tables are created."""
    engine, _ = _create_test_session(tmp_path)
    table_names = set(inspect(engine).get_table_names())
    expected = {
        "companies",
        "people",
        "evidence",
        "signals",
        "scores",
        "research_jobs",
        "research_steps",
        "enrichment_jobs",
        "enrichment_units",
    }
    assert expected.issubset(table_names)
    engine.dispose()


def test_seed_demo_data_meets_minimums_and_is_idempotent(tmp_path: Path) -> None:
    """Verify seed counts, demo flags, and zero duplicates on repeated runs."""
    engine, session_factory = _create_test_session(tmp_path)

    with session_factory() as db:
        first = seed_demo_data(db)
        second = seed_demo_data(db)

        assert first["companies_in_db"] == 20
        assert first["people_in_db"] == 34
        assert first["evidence_in_db"] == 73
        assert first["signals_in_db"] == 26
        assert first["inserted"] > 0

        assert second["inserted"] == 0
        assert second["companies_in_db"] == first["companies_in_db"]
        assert second["people_in_db"] == first["people_in_db"]
        assert second["evidence_in_db"] == first["evidence_in_db"]
        assert second["signals_in_db"] == first["signals_in_db"]

        companies = db.scalars(select(Company)).all()
        people = db.scalars(select(Person)).all()
        evidence_items = db.scalars(select(Evidence)).all()
        signals = db.scalars(select(Signal)).all()

        assert all(c.is_demo and c.data_origin == "demo" for c in companies)
        assert all(p.is_demo for p in people)
        assert all(e.is_demo and e.source_url_or_id.startswith("demo://") for e in evidence_items)
        assert {s.polarity for s in signals} == {"positive", "negative", "ambiguous"}

    engine.dispose()


def test_relationships_and_edge_case_evidence_preserved(tmp_path: Path) -> None:
    """Verify company-person-evidence links plus conflicting, stale, and missing cases."""
    engine, session_factory = _create_test_session(tmp_path)

    with session_factory() as db:
        seed_demo_data(db)

        kaveri = db.get(Company, "cmp_demo_001")
        assert kaveri is not None
        assert len(kaveri.people) >= 2
        assert len(kaveri.evidence_records) >= 5
        assert len(kaveri.signals) >= 2

        deccan = db.get(Company, "cmp_demo_003")
        assert deccan is not None
        emp_conflicts = [
            e for e in deccan.evidence_records if e.claim_field == "employee_range"
        ]
        assert len(emp_conflicts) == 2
        assert all(e.status == "conflicting" for e in emp_conflicts)
        assert len({e.observed_value for e in emp_conflicts}) == 2

        indus = db.get(Company, "cmp_demo_004")
        assert indus is not None
        assert any(e.status == "stale" for e in indus.evidence_records)

        satpura = db.get(Company, "cmp_demo_007")
        assert satpura is not None
        assert satpura.employee_range_label is None
        assert any(e.status == "insufficient" for e in satpura.evidence_records)

        brahma = db.get(Company, "cmp_demo_015")
        assert brahma is not None
        corroborated = [e for e in brahma.evidence_records if e.claim_field == "employee_range"]
        assert len(corroborated) == 2
        assert all(e.status == "demo" for e in corroborated)
        assert all(e.is_demo is True for e in corroborated)

    engine.dispose()


def test_job_score_and_enrichment_unit_uniqueness(tmp_path: Path) -> None:
    """Verify ResearchJob, ResearchStep, Score, EnrichmentJob, and unique EnrichmentUnit."""
    engine, session_factory = _create_test_session(tmp_path)

    with session_factory() as db:
        seed_demo_data(db)

        job = ResearchJob(
            id="res_test_001",
            prompt_text="Find SaaS companies in India",
            status="completed",
            plan_json={"operations": ["account_search"]},
            result_company_ids_json=["cmp_demo_001"],
        )
        db.add(job)
        db.flush()

        step = ResearchStep(
            id="step_test_001",
            research_job_id=job.id,
            step_order=1,
            operation_name="account_search",
            input_summary_json={"country": "India"},
            status="completed",
        )
        score = Score(
            id="scr_test_001",
            company_id="cmp_demo_001",
            research_job_id=job.id,
            total_score=92.0,
            formula_version="v1.0",
            factor_breakdown_json=[{"factor": "employee_range", "points": 30}],
            weights_json={"employee_range": 30, "geography": 25, "industry": 25, "signal": 20},
            evidence_refs_json=["evd_demo_002"],
        )
        enrich_job = EnrichmentJob(
            id="enr_test_001",
            research_job_id=job.id,
            operation_name="find_decision_maker",
            column_label="Decision Maker",
            status="queued",
            total_units=1,
        )
        db.add_all([step, score, enrich_job])
        db.flush()

        unit_1 = EnrichmentUnit(
            id="unit_test_001",
            enrichment_job_id=enrich_job.id,
            company_id="cmp_demo_008",
            status="queued",
        )
        db.add(unit_1)
        db.commit()

        duplicate_unit = EnrichmentUnit(
            id="unit_test_002",
            enrichment_job_id=enrich_job.id,
            company_id="cmp_demo_008",
            status="queued",
        )
        db.add(duplicate_unit)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    engine.dispose()
