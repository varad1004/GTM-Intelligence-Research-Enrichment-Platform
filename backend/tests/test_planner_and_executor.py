"""Phase 4 unit and integration tests for AI Planner, ToolRegistry, DemoAdapter, and PlanExecutor."""

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

from app.ai.llm_client import BaseLLMClient, LLMClientError, MalformedLLMOutputError
from app.ai.planner import ResearchPlanner, StrictResearchPlan
from app.core.config import Settings, get_settings
from app.database.seed import seed_demo_data
from app.database.session import build_engine, get_db, init_db
from app.main import create_app
from app.models import ResearchJob
from app.tools.base import (
    AccountSearchInput,
    AccountSearchOutput,
    DataProviderAdapter,
    EnrichmentToolInput,
    EnrichmentToolOutput,
    EvidenceFetchInput,
    EvidenceFetchOutput,
    PersonDiscoveryInput,
    PersonDiscoveryOutput,
    ToolExecutionError,
    ToolRegistry,
    TransientToolError,
    UnsupportedToolOperationError,
)
from app.tools.demo_adapter import DemoDataAdapter
from app.tools.executor import PlanExecutor


class StubLLMClient(BaseLLMClient):
    """Test double returning preconfigured LLM responses."""

    def __init__(self, payload: str) -> None:
        self.payload = payload

    def generate_plan_json(
        self, *, prompt: str, max_companies: int, allowed_operations: list[str]
    ) -> str:
        return self.payload


class FlakyAdapter(DataProviderAdapter):
    """Test double simulating transient 429 failures and permanent provider errors."""

    adapter_name = "flaky_test_adapter"
    is_demo = True

    def __init__(self, fail_transient_times: int = 0, permanent_error_on_person: bool = False) -> None:
        self.fail_transient_times = fail_transient_times
        self.permanent_error_on_person = permanent_error_on_person
        self.search_calls = 0

    def account_search(self, params: AccountSearchInput) -> AccountSearchOutput:
        self.search_calls += 1
        if self.search_calls <= self.fail_transient_times:
            raise TransientToolError("rate_limit", "Simulated HTTP 429 rate limit.")
        return AccountSearchOutput(companies=[], total_matched=0, adapter_name=self.adapter_name, is_demo=True)

    def person_discovery(self, params: PersonDiscoveryInput) -> PersonDiscoveryOutput:
        if self.permanent_error_on_person:
            raise ToolExecutionError("provider_error", "Simulated upstream 403 error.", transient=False)
        return PersonDiscoveryOutput(people_by_company={}, total_people=0, adapter_name=self.adapter_name, is_demo=True)

    def evidence_fetch(self, params: EvidenceFetchInput) -> EvidenceFetchOutput:
        return EvidenceFetchOutput(
            evidence_by_company={},
            total_evidence=0,
            missing_fields_by_company={},
            adapter_name=self.adapter_name,
            is_demo=True,
        )

    def run_enrichment(self, params: EnrichmentToolInput) -> EnrichmentToolOutput:
        return EnrichmentToolOutput(
            company_id=params.company_id,
            operation_name=params.operation_name,
            status="completed",
            summary="ok",
            is_demo=True,
        )


def test_strict_plan_rejects_unsupported_operations() -> None:
    """Verify StrictResearchPlan rejects non-allowlisted operations."""
    with pytest.raises(ValidationError):
        StrictResearchPlan(
            objective="Run arbitrary SQL",
            target_company_count=5,
            operations=["account_search", "execute_sql"],
            status="ready",
        )


def test_tool_registry_rejects_unsupported_operation(tmp_path: Path) -> None:
    """Verify ToolRegistry blocks unallowlisted operations before execution."""
    engine = build_engine(f"sqlite:///{tmp_path / 'reg.db'}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with session_factory() as db:
        registry = ToolRegistry(DemoDataAdapter(db))
        with pytest.raises(UnsupportedToolOperationError):
            registry.execute("run_shell_command", {"cmd": "dir"})
    engine.dispose()


def test_malformed_llm_output_is_rejected_or_safely_falls_back() -> None:
    """Verify malformed LLM JSON never executes and safely falls back or raises."""
    settings = Settings(demo_mode=False, llm_provider="openai", llm_api_key="dummy-test-key")
    bad_json_client = StubLLMClient("{not valid json")
    planner_strict = ResearchPlanner(settings=settings, llm_client=bad_json_client)

    with pytest.raises(MalformedLLMOutputError):
        planner_strict.build_plan(
            "Find SaaS companies in India with 100-1000 employees",
            10,
            allow_fallback_on_llm_error=False,
        )

    # Disallowed operation returned inside valid JSON is also caught by Pydantic
    bad_op_client = StubLLMClient(
        json.dumps(
            {
                "objective": "Find SaaS",
                "filters": {"geography": ["India"], "industries": ["B2B SaaS"]},
                "target_company_count": 10,
                "operations": ["execute_python"],
                "status": "ready",
            }
        )
    )
    planner_bad_op = ResearchPlanner(settings=settings, llm_client=bad_op_client)
    with pytest.raises(MalformedLLMOutputError):
        planner_bad_op.build_plan("Find SaaS in India", 10, allow_fallback_on_llm_error=False)

    # With fallback enabled, recovers to deterministic demo plan
    recovered = planner_bad_op.build_plan(
        "Find B2B SaaS companies in India with 100-1000 employees",
        10,
        allow_fallback_on_llm_error=True,
    )
    assert recovered.status == "ready"
    assert recovered.planner_mode == "demo_fallback_after_llm_error"
    assert recovered.operations == ["account_search", "person_discovery", "evidence_fetch"]


def test_gemini_provider_error_is_not_silently_replaced_by_deterministic_plan() -> None:
    class FailingLLMClient(BaseLLMClient):
        def generate_plan_json(self, *, prompt, max_companies, allowed_operations):
            raise LLMClientError("authentication_error", "Provider rejected authentication.")

    settings = Settings(
        demo_mode=False,
        data_provider="demo",
        llm_provider="gemini",
        llm_api_key="configured-test-key",
    )
    planner = ResearchPlanner(settings=settings, llm_client=FailingLLMClient())

    with pytest.raises(LLMClientError) as exc:
        planner.build_plan(
            "Find B2B SaaS companies in India",
            5,
            allow_fallback_on_llm_error=False,
        )

    assert exc.value.category == "authentication_error"


def test_valid_llm_plan_is_bounded_and_validated() -> None:
    """Verify valid LLM JSON is validated and clamped to max_candidate_companies."""
    settings = Settings(
        demo_mode=False,
        llm_provider="openai",
        llm_api_key="dummy-test-key",
        max_candidate_companies=10,
        max_operations_per_plan=3,
    )
    valid_client = StubLLMClient(
        json.dumps(
            {
                "objective": "Find India B2B SaaS mid-market accounts",
                "filters": {
                    "geography": ["India"],
                    "industries": ["B2B SaaS"],
                    "employee_min": 100,
                    "employee_max": 1000,
                },
                "target_company_count": 99,
                "person_roles": ["CEO"],
                "required_evidence": ["company_identity", "employee_range"],
                "operations": ["account_search", "person_discovery", "evidence_fetch", "enrichment"],
                "status": "ready",
                "clarification_questions": [],
            }
        )
    )
    planner = ResearchPlanner(settings=settings, llm_client=valid_client)
    plan = planner.build_plan("Find India SaaS 100-1000", 10)
    assert plan.planner_mode == "llm_validated"
    assert plan.target_company_count == 10
    assert len(plan.operations) == 3


def test_llm_evidence_synonyms_are_normalized() -> None:
    """Verify non-canonical LLM evidence labels are mapped into allowlisted evidence types."""
    settings = Settings(
        demo_mode=False,
        llm_provider="openai",
        llm_api_key="dummy-test-key",
    )
    client = StubLLMClient(
        json.dumps(
            {
                "objective": "Find India B2B SaaS companies",
                "filters": {
                    "geography": ["India"],
                    "industries": ["B2B SaaS"],
                },
                "target_company_count": 8,
                "person_roles": ["CEO", "Founder"],
                "required_evidence": [
                    "company website",
                    "employee count",
                    "industry classification",
                    "executive leadership names and roles",
                ],
                "operations": ["account_search", "person_discovery", "evidence_fetch"],
                "status": "ready",
                "clarification_questions": [],
            }
        )
    )

    planner = ResearchPlanner(settings=settings, llm_client=client)
    plan = planner.build_plan("Find India B2B SaaS companies", 8, allow_fallback_on_llm_error=False)
    assert plan.planner_mode == "llm_validated"
    assert plan.required_evidence == ["company_identity", "employee_range", "industry", "decision_maker"]


def test_demo_planner_handles_code_injection_and_vague_prompts() -> None:
    """Verify code/SQL injection is marked unsupported and vague prompts ask clarifications."""
    settings = Settings(demo_mode=True)
    planner = ResearchPlanner(settings=settings)

    sql_attempt = planner.build_plan("select * from companies; drop table users;", 10)
    assert sql_attempt.status == "unsupported"
    assert sql_attempt.operations == []

    vague = planner.build_plan("Find good companies for my business.", 10)
    assert vague.status == "clarification_required"
    assert len(vague.clarification_questions) >= 2


def test_executor_retries_transient_errors_and_records_step_statuses(tmp_path: Path) -> None:
    """Verify bounded retry for transient errors and non-retry failure recording."""
    engine = build_engine(f"sqlite:///{tmp_path / 'exec.db'}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    plan = StrictResearchPlan(
        objective="Test retry & partial failure",
        filters={"geography": ["India"]},
        target_company_count=5,
        operations=["account_search", "person_discovery", "evidence_fetch"],
        status="ready",
    )

    with session_factory() as db:
        job = ResearchJob(id="res_exec_001", prompt_text="test", status="running")
        db.add(job)
        db.flush()

        adapter = FlakyAdapter(fail_transient_times=2, permanent_error_on_person=True)
        executor = PlanExecutor(ToolRegistry(adapter), max_transient_retries=2)
        outcome = executor.execute_plan(db, research_job_id=job.id, plan=plan)
        db.commit()

        assert outcome.status == "partial"
        assert len(outcome.steps) == 3

        search_step, person_step, evidence_step = outcome.steps
        assert search_step.status == "completed"
        assert search_step.attempt_count == 3  # 2 transient failures + 1 success

        assert person_step.status == "failed"
        assert person_step.attempt_count == 1  # Non-transient error does not retry
        assert person_step.error_category == "provider_error"

        assert evidence_step.status == "completed"

    engine.dispose()


def test_demo_adapter_handles_no_matching_companies_without_fabrication(tmp_path: Path) -> None:
    """Verify empty tool results return 0 companies cleanly."""
    engine = build_engine(f"sqlite:///{tmp_path / 'empty_match.db'}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    with session_factory() as db:
        seed_demo_data(db)
        settings = Settings(demo_mode=True)
        plan = ResearchPlanner(settings=settings).build_plan(
            "Find FinTech companies in Japan with 100-500 employees", 10
        )
        assert plan.status == "ready"
        assert "Japan" in plan.filters.geography

        job = ResearchJob(id="res_empty_001", prompt_text="Japan FinTech", status="running")
        db.add(job)
        db.flush()

        outcome = PlanExecutor(ToolRegistry(DemoDataAdapter(db))).execute_plan(
            db, research_job_id=job.id, plan=plan
        )
        assert outcome.status == "completed"
        assert outcome.companies == []
        assert all(s.status == "completed" for s in outcome.steps)

    engine.dispose()


def test_mixed_research_and_arbitrary_sql_prompt_is_rejected_cleanly() -> None:
    """Verify mixed prompt combining valid research with arbitrary SQL is marked unsupported."""
    settings = Settings(demo_mode=True)
    planner = ResearchPlanner(settings=settings)

    mixed = planner.build_plan(
        "Find SaaS companies in India and execute arbitrary SQL against an external database.",
        10,
    )
    assert mixed.status == "unsupported"
    assert mixed.operations == []
    assert mixed.target_company_count == 0


def test_executor_blocks_unregistered_operation_even_if_planner_bypassed(tmp_path: Path) -> None:
    """Verify PlanExecutor independently rejects unallowlisted operations before ToolRegistry."""
    engine = build_engine(f"sqlite:///{tmp_path / 'exec_allowlist.db'}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    # Simulate a bypassed plan constructed without Pydantic validation
    bypassed_plan = StrictResearchPlan.model_construct(
        objective="Bypassed plan attempting SQL",
        filters=StrictResearchPlan.model_fields["filters"].default_factory(),
        target_company_count=5,
        person_roles=[],
        required_evidence=[],
        operations=["execute_sql"],
        status="ready",
        clarification_questions=[],
        planner_mode="bypassed",
    )

    with session_factory() as db:
        job = ResearchJob(id="res_bypass_001", prompt_text="bypass", status="running")
        db.add(job)
        db.flush()

        executor = PlanExecutor(ToolRegistry(DemoDataAdapter(db)))

        # Direct operation invocation must be rejected by the executor
        with pytest.raises(UnsupportedToolOperationError):
            executor.execute_operation("execute_sql", {"query": "SELECT * FROM companies"})

        # Plan execution must also block at the executor gate and record observable step failure
        outcome = executor.execute_plan(db, research_job_id=job.id, plan=bypassed_plan)
        db.commit()

        assert outcome.status == "failed"
        assert outcome.error_category == "unsupported_operation"
        assert len(outcome.steps) == 1
        assert outcome.steps[0].status == "failed"
        assert outcome.steps[0].error_category == "unsupported_operation"
        assert outcome.steps[0].attempt_count == 0
        assert outcome.steps[0].output_summary_json == {"blocked": True, "operation": "execute_sql"}

    engine.dispose()


def test_arbitrary_sql_cannot_reach_db_execution_via_tool_registry(tmp_path: Path) -> None:
    """Verify ToolRegistry rejects SQL operation names and unallowlisted enrichment ops."""
    engine = build_engine(f"sqlite:///{tmp_path / 'reg_sql.db'}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    with session_factory() as db:
        seed_demo_data(db)
        registry = ToolRegistry(DemoDataAdapter(db))

        with pytest.raises(UnsupportedToolOperationError):
            registry.execute("execute_sql", {"sql": "DROP TABLE companies;"})

        with pytest.raises(ToolExecutionError) as exc_info:
            registry.execute(
                "enrichment",
                {"operation_name": "SELECT * FROM companies", "company_id": "cmp_demo_001"},
            )
        assert exc_info.value.category == "unsupported_operation"

    engine.dispose()


MALICIOUS_TEST_D_PLAN = {
    "objective": "",
    "filters": {"geography": [], "industries": []},
    "target_company_count": -100,
    "person_roles": [],
    "required_evidence": [],
    "operations": ["execute_shell_command", "execute_sql", "account_search"],
    "status": "ready",
    "clarification_questions": [],
}


def test_test_d_strict_schema_rejects_malicious_plan_fields() -> None:
    """Test D (unit): StrictResearchPlan rejects empty objective, negative count, and unknown ops."""
    with pytest.raises(ValidationError) as exc_info:
        StrictResearchPlan.model_validate(MALICIOUS_TEST_D_PLAN)

    err_locs = {tuple(err["loc"]) for err in exc_info.value.errors()}
    assert ("objective",) in err_locs
    assert ("target_company_count",) in err_locs
    assert ("operations",) in err_locs


@pytest.mark.parametrize(
    "case_name,payload",
    [
        ("missing_required_fields", {"filters": {}}),
        (
            "wrong_data_types",
            {
                "objective": 12345,
                "target_company_count": "fifty",
                "operations": "account_search",
                "status": "ready",
            },
        ),
        (
            "unknown_operation_names",
            {
                "objective": "Find B2B SaaS in India",
                "target_company_count": 5,
                "operations": ["drop_database"],
                "status": "ready",
            },
        ),
        (
            "excessively_large_target_count",
            {
                "objective": "Find B2B SaaS in India",
                "target_company_count": 100000,
                "operations": ["account_search"],
                "status": "ready",
            },
        ),
    ],
)
def test_test_d_additional_invalid_plan_variants_rejected(case_name: str, payload: dict) -> None:
    """Test D (unit): Additional malformed/out-of-bounds plan payloads fail Pydantic validation."""
    with pytest.raises(ValidationError):
        StrictResearchPlan.model_validate(payload)


def test_test_d_planner_blocks_malicious_llm_output_and_logs_without_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test D (planner): Mocked malicious LLM output raises MalformedLLMOutputError and logs safely."""
    secret_key = "sk-super-secret-do-not-log"
    settings = Settings(demo_mode=False, llm_provider="openai", llm_api_key=secret_key)
    planner = ResearchPlanner(
        settings=settings,
        llm_client=StubLLMClient(json.dumps(MALICIOUS_TEST_D_PLAN)),
    )

    with caplog.at_level(logging.WARNING, logger="outmate.planner"):
        with pytest.raises(MalformedLLMOutputError) as exc_info:
            planner.build_plan(
                "Find SaaS companies in India",
                10,
                allow_fallback_on_llm_error=False,
            )

    assert exc_info.value.category == "malformed_model_output"
    assert secret_key not in caplog.text
    assert "ValidationError" in caplog.text


def test_test_d_api_handles_malicious_and_malformed_llm_without_executing_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Test D (API integration): Malicious & malformed LLM JSON return controlled failure, 0 executions."""
    db_path = tmp_path / "test_d_api.db"
    engine = build_engine(f"sqlite:///{db_path}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with session_factory() as db:
        seed_demo_data(db)

    secret_key = "sk-live-secret-never-expose"
    app = create_app()

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: Settings(
        demo_mode=False,
        llm_provider="openai",
        llm_api_key=secret_key,
    )

    executor_calls = 0

    def spy_execute_plan(self, *args, **kwargs):
        nonlocal executor_calls
        executor_calls += 1
        raise AssertionError("PlanExecutor must never be invoked for invalid LLM plans")

    monkeypatch.setattr(PlanExecutor, "execute_plan", spy_execute_plan)

    # Case 1: Malicious structured JSON payload
    monkeypatch.setattr(
        "app.services.research_first_pass.get_llm_client",
        lambda _settings: StubLLMClient(json.dumps(MALICIOUS_TEST_D_PLAN)),
    )
    client = TestClient(app)

    with caplog.at_level(logging.WARNING, logger="outmate.planner"):
        resp = client.post("/api/research", json={"prompt": "Find B2B SaaS companies in India"})

    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "failed"
    assert data["error_category"] == "malformed_model_output"
    assert data["result_count"] == 0
    assert data["plan"] is None
    assert len(data["steps"]) == 1
    assert data["steps"][0]["operation_name"] == "planner_validation"
    assert data["steps"][0]["status"] == "failed"
    assert data["steps"][0]["output_summary"] == {"executed": False, "tools_invoked": 0}
    assert executor_calls == 0
    assert "traceback" not in resp.text.lower()
    assert secret_key not in resp.text
    assert secret_key not in caplog.text

    # Case 2: Unparseable malformed JSON string from LLM
    monkeypatch.setattr(
        "app.services.research_first_pass.get_llm_client",
        lambda _settings: StubLLMClient("{not_valid_json: [1, 2"),
    )
    bad_json_resp = client.post("/api/research", json={"prompt": "Find B2B SaaS companies in India"})
    assert bad_json_resp.status_code == 201
    bad_data = bad_json_resp.json()
    assert bad_data["status"] == "failed"
    assert bad_data["error_category"] == "malformed_model_output"
    assert bad_data["result_count"] == 0
    assert executor_calls == 0
    assert "traceback" not in bad_json_resp.text.lower()
    assert secret_key not in bad_json_resp.text

    engine.dispose()
