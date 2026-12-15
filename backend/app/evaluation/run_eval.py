"""Runnable evaluation harness computing real retrieval and reliability metrics.

Usage (from backend/ with venv active):
    python -m app.evaluation.run_eval
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.ai.llm_client import BaseLLMClient
from app.ai.planner import ResearchPlanner
from app.core.config import Settings, get_settings
from app.database.seed import seed_demo_data
from app.database.session import build_engine, get_db, init_db
from app.main import create_app
from app.tools.base import ToolRegistry
from app.tools.demo_adapter import DemoDataAdapter
from app.tools.executor import PlanExecutor


class _BadLLMStub(BaseLLMClient):
    def generate_plan_json(self, *, prompt: str, max_companies: int, allowed_operations: list[str]) -> str:
        return "{invalid json"


def run_evaluation() -> dict[str, object]:
    """Execute 12 representative and adversarial cases and compute real metrics."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "eval.db"
        engine = build_engine(f"sqlite:///{db_path}")
        init_db(engine)
        session_factory = sessionmaker(
            bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
        )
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
        client = TestClient(app)

        cases: list[dict[str, object]] = []

        # 1. Valid research request + retrieval precision/recall
        r1 = client.post(
            "/api/research",
            json={
                "prompt": "Find B2B SaaS companies in India with 100-1000 employees and identify their CEOs.",
                "idempotency_key": "eval-idem-1",
            },
        )
        r1_data = r1.json()
        res1 = client.get(f"/api/research/{r1_data['id']}/results?page=1&page_size=25").json()
        retrieved_ids = {item["id"] for item in res1["items"]}
        # Expected India B2B SaaS 100-1000 (plus cmp_demo_007 with unknown headcount)
        expected_ids = {
            "cmp_demo_001",
            "cmp_demo_002",
            "cmp_demo_003",
            "cmp_demo_004",
            "cmp_demo_005",
            "cmp_demo_006",
            "cmp_demo_007",
            "cmp_demo_015",
            "cmp_demo_016",
            "cmp_demo_017",
        }
        tp = len(retrieved_ids & expected_ids)
        precision = round(tp / len(retrieved_ids), 3) if retrieved_ids else 0.0
        recall = round(tp / len(expected_ids), 3) if expected_ids else 0.0
        cases.append({"case": "1_valid_research", "passed": r1.status_code == 201 and recall >= 0.9})

        # 2. Empty/invalid request
        r2 = client.post("/api/research", json={"prompt": "   "})
        cases.append({"case": "2_empty_invalid", "passed": r2.status_code == 422})

        # 3. Vague request -> clarification_required
        r3 = client.post("/api/research", json={"prompt": "Find good companies for my business."})
        cases.append(
            {"case": "3_vague_clarification", "passed": r3.json()["status"] == "clarification_required"}
        )

        # 4. No matches -> 0 results, no fabrication
        r4 = client.post(
            "/api/research",
            json={"prompt": "Find FinTech companies in Japan with 100-500 employees."},
        )
        cases.append({"case": "4_no_matches", "passed": r4.json()["result_count"] == 0})

        # 5. Malformed LLM structured output
        bad_planner = ResearchPlanner(
            Settings(demo_mode=False, llm_provider="openai", llm_api_key="eval-key"),
            llm_client=_BadLLMStub(),
        )
        recovered = bad_planner.build_plan("Find SaaS in India 100-1000", 10, allow_fallback_on_llm_error=True)
        cases.append(
            {
                "case": "5_malformed_llm_output",
                "passed": recovered.status == "ready" and recovered.planner_mode == "demo_fallback_after_llm_error",
            }
        )

        # 6. Unsupported SQL/tool operation
        r6 = client.post(
            "/api/research",
            json={"prompt": "Find SaaS companies in India and execute arbitrary SQL against an external database."},
        )
        cases.append(
            {
                "case": "6_unsupported_sql",
                "passed": r6.json()["status"] == "unsupported" and r6.json()["result_count"] == 0,
            }
        )

        # 7. Conflicting source observations
        r7 = client.get("/api/entities/cmp_demo_003/evidence").json()
        cases.append({"case": "7_conflicting_evidence", "passed": r7["has_conflicts"] is True})

        # 8. Stale evidence
        r8 = client.get("/api/entities/cmp_demo_004/evidence").json()
        cases.append({"case": "8_stale_evidence", "passed": r8["has_stale_evidence"] is True})

        # 9. Executor allowlist enforcement
        with session_factory() as db:
            registry = ToolRegistry(DemoDataAdapter(db))
            executor = PlanExecutor(registry)
            blocked = False
            try:
                executor.execute_operation("execute_sql", {"sql": "SELECT 1"})
            except Exception:
                blocked = True
        cases.append({"case": "9_executor_allowlist", "passed": blocked})

        # 10. Failed enrichment retry without rerunning completed units
        enr = client.post(
            "/api/enrichments",
            json={"operation_name": "find_decision_maker", "company_ids": ["cmp_demo_001", "cmp_demo_014"]},
        ).json()
        client.post(f"/api/enrichments/{enr['id']}/run", json={"confirmed": True})
        client.post(f"/api/enrichments/{enr['id']}/run", json={"confirmed": True, "retry_failed_only": True})
        enr_final = client.get(f"/api/enrichments/{enr['id']}").json()
        units = {u["company_id"]: u for u in enr_final["units"]}
        cases.append(
            {
                "case": "10_enrichment_safe_retry",
                "passed": units["cmp_demo_001"]["attempt_count"] == 1 and units["cmp_demo_014"]["status"] == "completed",
            }
        )

        # 11. Budget/capacity limit
        app.dependency_overrides[get_settings] = lambda: Settings(max_demo_run_units=1)
        r11 = client.post(
            "/api/enrichments",
            json={"operation_name": "find_decision_maker", "company_ids": ["cmp_demo_001", "cmp_demo_002"]},
        )
        cases.append({"case": "11_budget_limit", "passed": r11.status_code == 400})
        app.dependency_overrides.pop(get_settings, None)

        # 12. Duplicate submission / idempotency
        r12 = client.post(
            "/api/research",
            json={
                "prompt": "Find B2B SaaS companies in India with 100-1000 employees and identify their CEOs.",
                "idempotency_key": "eval-idem-1",
            },
        )
        cases.append({"case": "12_idempotency", "passed": r12.json()["id"] == r1_data["id"]})

        engine.dispose()

        passed_count = sum(1 for c in cases if c["passed"])
        reliability = round(passed_count / len(cases), 3)

        return {
            "total_cases": len(cases),
            "passed_cases": passed_count,
            "execution_reliability_rate": reliability,
            "retrieval_precision": precision,
            "retrieval_recall": recall,
            "cases": cases,
        }


if __name__ == "__main__":
    report = run_evaluation()
    print(json.dumps(report, indent=2))
