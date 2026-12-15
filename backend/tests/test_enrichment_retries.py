"""Phase 7 tests for asynchronous enrichment, partial failure, and safe unit retries."""

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.database.seed import seed_demo_data
from app.database.session import build_engine, get_db, init_db
from app.main import create_app


def _setup_client(tmp_path: Path):
    db_path = tmp_path / "test_phase7.db"
    engine = build_engine(f"sqlite:///{db_path}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with session_factory() as db:
        seed_demo_data(db)

    app = create_app()

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return engine, TestClient(app)


def test_partial_failure_and_safe_retry_without_rerunning_completed_units(tmp_path: Path) -> None:
    """Verify failed unit retries independently while completed units stay at attempt_count=1."""
    engine, client = _setup_client(tmp_path)

    preview = client.post(
        "/api/enrichments",
        json={
            "operation_name": "find_decision_maker",
            "company_ids": ["cmp_demo_001", "cmp_demo_014"],
            "idempotency_key": "idem-enr-phase7-001",
        },
    ).json()
    enr_id = preview["id"]
    assert preview["status"] == "preview"
    assert preview["estimated_usage_units"] == 2

    # Idempotent create returns the same preview job
    dup = client.post(
        "/api/enrichments",
        json={
            "operation_name": "find_decision_maker",
            "company_ids": ["cmp_demo_001", "cmp_demo_014"],
            "idempotency_key": "idem-enr-phase7-001",
        },
    ).json()
    assert dup["id"] == enr_id

    # First run: cmp_demo_001 completes, cmp_demo_014 fails on attempt 1 -> partial
    run1 = client.post(f"/api/enrichments/{enr_id}/run", json={"confirmed": True})
    assert run1.status_code == 202

    after_run1 = client.get(f"/api/enrichments/{enr_id}").json()
    assert after_run1["status"] == "partial"
    assert after_run1["completed_units"] == 1
    assert after_run1["failed_units"] == 1

    units1 = {u["company_id"]: u for u in after_run1["units"]}
    assert units1["cmp_demo_001"]["status"] == "completed"
    assert units1["cmp_demo_001"]["attempt_count"] == 1
    assert units1["cmp_demo_014"]["status"] == "failed"
    assert units1["cmp_demo_014"]["attempt_count"] == 1

    # Retry failed units only: cmp_demo_001 MUST NOT rerun (attempt_count stays 1)
    retry = client.post(
        f"/api/enrichments/{enr_id}/run",
        json={"confirmed": True, "retry_failed_only": True},
    )
    assert retry.status_code == 202

    after_retry = client.get(f"/api/enrichments/{enr_id}").json()
    assert after_retry["status"] == "completed"
    assert after_retry["completed_units"] == 2
    assert after_retry["failed_units"] == 0

    units2 = {u["company_id"]: u for u in after_retry["units"]}
    assert units2["cmp_demo_001"]["attempt_count"] == 1
    assert units2["cmp_demo_014"]["attempt_count"] == 2
    assert units2["cmp_demo_014"]["status"] == "completed"

    engine.dispose()
