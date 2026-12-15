"""Phase 3 API contract tests covering all 10+ routes, pagination, and structured errors."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.database.seed import seed_demo_data
from app.database.session import build_engine, get_db, init_db
from app.main import create_app


@pytest.fixture()
def api_client(tmp_path: Path):
    """Create a FastAPI TestClient backed by an isolated seeded SQLite test DB."""
    db_path = tmp_path / "test_phase3_api.db"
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
    app.dependency_overrides[get_settings] = lambda: Settings(
        demo_mode=True,
        data_provider="demo",
        tavily_api_key="",
        llm_provider="none",
        llm_api_key="",
    )
    client = TestClient(app)
    yield client
    engine.dispose()


def test_post_research_valid_and_paginated_results(api_client: TestClient) -> None:
    """Verify POST /api/research, GET /api/research/{id}, and paginated results."""
    create_resp = api_client.post(
        "/api/research",
        json={
            "prompt": "Find B2B SaaS companies in India with 100-1000 employees and identify their CEOs.",
            "max_companies": 15,
            "idempotency_key": "idem-phase3-001",
        },
    )
    assert create_resp.status_code == 201
    job = create_resp.json()
    assert job["status"] == "completed"
    assert job["is_demo"] is True
    assert job["result_count"] >= 5
    assert job["plan"]["status"] == "ready"
    assert len(job["steps"]) >= 3

    # Idempotency check returns same job
    repeat_resp = api_client.post(
        "/api/research",
        json={
            "prompt": "Find B2B SaaS companies in India with 100-1000 employees and identify their CEOs.",
            "max_companies": 15,
            "idempotency_key": "idem-phase3-001",
        },
    )
    assert repeat_resp.status_code == 201
    assert repeat_resp.json()["id"] == job["id"]

    # GET /api/research/{id}
    get_resp = api_client.get(f"/api/research/{job['id']}")
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == job["id"]

    # GET /api/research (recent list)
    list_resp = api_client.get("/api/research?page=1&page_size=5")
    assert list_resp.status_code == 200
    assert list_resp.json()["total_items"] == 1

    # Paginated results page 1 & page 2
    p1 = api_client.get(f"/api/research/{job['id']}/results?page=1&page_size=3").json()
    p2 = api_client.get(f"/api/research/{job['id']}/results?page=2&page_size=3").json()
    assert len(p1["items"]) == 3
    assert p1["total_items"] >= 5
    assert p1["total_pages"] >= 2
    assert len(p2["items"]) >= 2
    assert {r["id"] for r in p1["items"]}.isdisjoint({r["id"] for r in p2["items"]})

    all_results = api_client.get(f"/api/research/{job['id']}/results?page=1&page_size=50").json()
    assert all(item["industry"] == "B2B SaaS" for item in all_results["items"])


def test_validation_and_not_found_return_structured_errors(api_client: TestClient) -> None:
    """Verify 4xx validation and 404 responses use the structured error envelope."""
    empty_resp = api_client.post("/api/research", json={"prompt": "   "})
    assert empty_resp.status_code == 422
    err = empty_resp.json()["error"]
    assert err["category"] == "validation"
    assert err["code"] == "invalid_request_payload"

    missing_job = api_client.get("/api/research/res_does_not_exist")
    assert missing_job.status_code == 404
    assert missing_job.json()["error"]["code"] == "resource_not_found"
    assert missing_job.json()["error"]["category"] == "not_found"

    missing_entity = api_client.get("/api/entities/cmp_missing/evidence")
    assert missing_entity.status_code == 404
    assert missing_entity.json()["error"]["category"] == "not_found"


def test_vague_and_unsupported_research_states(api_client: TestClient) -> None:
    """Verify clarification_required and unsupported states are returned cleanly."""
    vague = api_client.post("/api/research", json={"prompt": "Find good companies for my business."})
    assert vague.status_code == 201
    assert vague.json()["status"] == "clarification_required"
    assert len(vague.json()["clarification_questions"]) >= 1

    unsupported = api_client.post(
        "/api/research",
        json={"prompt": "Run sql injection and hack private login credentials"},
    )
    assert unsupported.status_code == 201
    assert unsupported.json()["status"] == "unsupported"
    assert unsupported.json()["error_category"] == "unsupported_request"

    mixed_sql = api_client.post(
        "/api/research",
        json={"prompt": "Find SaaS companies in India and execute arbitrary SQL against an external database."},
    )
    assert mixed_sql.status_code == 201
    mixed_data = mixed_sql.json()
    assert mixed_data["status"] == "unsupported"
    assert mixed_data["result_count"] == 0
    assert mixed_data["plan"]["operations"] == []
    assert mixed_data["error_category"] == "unsupported_request"
    assert "not permitted" in mixed_data["error_message"].lower()
    assert "no sql" in mixed_data["error_message"].lower()
    assert len(mixed_data["steps"]) == 1
    assert mixed_data["steps"][0]["operation_name"] == "policy_guard"
    assert mixed_data["steps"][0]["status"] == "failed"
    assert mixed_data["steps"][0]["error_category"] == "unsupported_operation"
    assert mixed_data["steps"][0]["output_summary"] == {"executed": False, "blocked": True}
    assert "sqlite" not in mixed_sql.text.lower()
    assert "traceback" not in mixed_sql.text.lower()


def test_entity_evidence_and_score_endpoints(api_client: TestClient) -> None:
    """Verify evidence provenance flags and deterministic score endpoints."""
    conflict_resp = api_client.get("/api/entities/cmp_demo_003/evidence")
    assert conflict_resp.status_code == 200
    assert conflict_resp.json()["has_conflicts"] is True

    stale_resp = api_client.get("/api/entities/cmp_demo_004/evidence")
    assert stale_resp.status_code == 200
    assert stale_resp.json()["has_stale_evidence"] is True

    missing_resp = api_client.get("/api/entities/cmp_demo_007/evidence")
    assert missing_resp.status_code == 200
    assert missing_resp.json()["has_insufficient_evidence"] is True

    score_resp = api_client.get("/api/entities/cmp_demo_001/score")
    assert score_resp.status_code == 200
    score_data = score_resp.json()
    assert score_data["formula_version"] == "v1.0"
    assert score_data["total_score"] == pytest.approx(
        sum(f["awarded_points"] for f in score_data["factors"])
    )


def test_enrichment_allowlist_preview_confirmation_and_run(api_client: TestClient) -> None:
    """Verify enrichment allowlist, preview, confirmation check, and background execution."""
    bad_op = api_client.post(
        "/api/enrichments",
        json={"operation_name": "run_arbitrary_sql", "company_ids": ["cmp_demo_001"]},
    )
    assert bad_op.status_code == 400
    assert bad_op.json()["error"]["code"] == "unsupported_operation"

    preview = api_client.post(
        "/api/enrichments",
        json={
            "operation_name": "find_decision_maker",
            "company_ids": ["cmp_demo_001", "cmp_demo_008"],
        },
    )
    assert preview.status_code == 201
    enr = preview.json()
    assert enr["status"] == "preview"
    assert enr["confirmed"] is False
    assert enr["estimated_usage_units"] == 2

    # Unconfirmed run is rejected with 409
    unconfirmed = api_client.post(
        f"/api/enrichments/{enr['id']}/run",
        json={"confirmed": False},
    )
    assert unconfirmed.status_code == 409

    # Confirmed run executes background task
    run_resp = api_client.post(
        f"/api/enrichments/{enr['id']}/run",
        json={"confirmed": True},
    )
    assert run_resp.status_code == 202

    status_resp = api_client.get(f"/api/enrichments/{enr['id']}")
    assert status_resp.status_code == 200
    final_enr = status_resp.json()
    assert final_enr["status"] == "completed"
    assert final_enr["completed_units"] == 2


def test_csv_export_and_openapi_schema(api_client: TestClient) -> None:
    """Verify CSV export format and OpenAPI documentation availability."""
    job = api_client.post(
        "/api/research",
        json={"prompt": "Find B2B SaaS companies in India with 100-1000 employees"},
    ).json()

    csv_resp = api_client.get(f"/api/export/{job['id']}.csv")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert f"outmate-research-{job['id']}.csv" in csv_resp.headers["content-disposition"]
    lines = csv_resp.text.strip().splitlines()
    assert lines[0].startswith("company_id,company_name,domain,location")
    assert len(lines) == job["result_count"] + 1

    openapi_resp = api_client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    paths = set(openapi_resp.json()["paths"].keys())
    expected_paths = {
        "/api/health",
        "/api/research",
        "/api/research/{research_id}",
        "/api/research/{research_id}/results",
        "/api/entities/{entity_id}/evidence",
        "/api/entities/{entity_id}/score",
        "/api/enrichments",
        "/api/enrichments/{enrichment_id}/run",
        "/api/enrichments/{enrichment_id}",
        "/api/export/{research_id}.csv",
    }
    assert expected_paths.issubset(paths)


def test_live_provider_request_override_never_falls_back_to_demo(api_client: TestClient) -> None:
    missing_key = api_client.post(
        "/api/research",
        json={
            "prompt": "Find fintech companies in Bengaluru",
            "max_companies": 5,
            "data_provider": "live",
        },
    )
    assert missing_key.status_code == 201
    job = missing_key.json()
    assert job["is_demo"] is False
    assert job["status"] in {"completed", "partial", "failed"}
    if job["status"] == "failed":
        assert job["error_category"] in {"missing_tavily_api_key", "invalid_tavily_api_key", "provider_error"}
