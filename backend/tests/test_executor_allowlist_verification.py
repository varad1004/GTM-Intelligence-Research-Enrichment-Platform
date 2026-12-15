"""Phase 4 Test E: Independent direct verification of Executor & ToolRegistry allowlists."""

from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

from app.ai.planner import StrictResearchPlan
from app.database.seed import seed_demo_data
from app.database.session import build_engine, init_db
from app.models import ResearchJob
from app.schemas.api import ResearchPlanFilters
from app.tools.base import (
    AccountSearchOutput,
    ToolRegistry,
    UnsupportedToolOperationError,
)
from app.tools.demo_adapter import DemoDataAdapter
from app.tools.executor import PlanExecutor


def _setup_seeded_db(tmp_path: Path):
    engine = build_engine(f"sqlite:///{tmp_path / 'test_e.db'}")
    init_db(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with session_factory() as db:
        seed_demo_data(db)
    return engine, session_factory


def test_e_a_valid_registered_operation_succeeds(tmp_path: Path) -> None:
    """Test E-A: Valid registered operation account_search succeeds through PlanExecutor."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    with session_factory() as db:
        adapter = DemoDataAdapter(db)
        registry = ToolRegistry(adapter)
        executor = PlanExecutor(registry)

        output = executor.execute_operation(
            "account_search",
            {
                "geography": ["India"],
                "industries": ["B2B SaaS"],
                "employee_min": 100,
                "employee_max": 1000,
                "limit": 10,
            },
        )
        assert isinstance(output, AccountSearchOutput)
        assert output.total_matched >= 1
        assert all(c.is_demo for c in output.companies)
    engine.dispose()


def test_e_b_unknown_operation_execute_shell_command_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test E-B: Direct attempt to execute execute_shell_command is rejected with 0 handler/DB calls."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    with session_factory() as db:
        adapter = DemoDataAdapter(db)
        registry = ToolRegistry(adapter)
        executor = PlanExecutor(registry)

        handler_calls = 0
        db_calls = 0

        def spy_registry_execute(*args, **kwargs):
            nonlocal handler_calls
            handler_calls += 1
            raise AssertionError("Registry handler must not be called")

        def spy_db_scalars(*args, **kwargs):
            nonlocal db_calls
            db_calls += 1
            raise AssertionError("DB must not be queried")

        monkeypatch.setattr(registry, "execute", spy_registry_execute)
        monkeypatch.setattr(db, "scalars", spy_db_scalars)

        with pytest.raises(UnsupportedToolOperationError) as exc_info:
            executor.execute_operation("execute_shell_command", {"cmd": "whoami"})

        assert exc_info.value.category == "unsupported_operation"
        assert handler_calls == 0
        assert db_calls == 0
    engine.dispose()


def test_e_c_sql_operation_execute_sql_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test E-C: Direct attempt to execute execute_sql is rejected with 0 handler/DB calls."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    with session_factory() as db:
        adapter = DemoDataAdapter(db)
        registry = ToolRegistry(adapter)
        executor = PlanExecutor(registry)

        handler_calls = 0
        db_calls = 0

        monkeypatch.setattr(
            registry,
            "execute",
            lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Handler invoked")),
        )
        monkeypatch.setattr(
            db,
            "execute",
            lambda *a, **kw: (_ for _ in ()).throw(AssertionError("DB execute invoked")),
        )

        with pytest.raises(UnsupportedToolOperationError) as exc_info:
            executor.execute_operation("execute_sql", {"sql": "SELECT * FROM companies;"})

        assert exc_info.value.category == "unsupported_operation"
        assert handler_calls == 0
        assert db_calls == 0
    engine.dispose()


def test_e_d_planner_bypass_with_unregistered_operation_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test E-D: Bypassed plan with unregistered operation is blocked inside PlanExecutor.execute_plan."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    with session_factory() as db:
        job = ResearchJob(id="res_test_e_d", prompt_text="bypass", status="running")
        db.add(job)
        db.flush()

        adapter = DemoDataAdapter(db)
        registry = ToolRegistry(adapter)
        executor = PlanExecutor(registry)

        registry_calls = 0
        orig_execute = registry.execute

        def spy_execute(op_name, params):
            nonlocal registry_calls
            if op_name not in registry.allowed_operations:
                registry_calls += 1
            return orig_execute(op_name, params)

        monkeypatch.setattr(registry, "execute", spy_execute)

        bypassed_plan = StrictResearchPlan.model_construct(
            objective="Bypassed plan",
            filters=ResearchPlanFilters(),
            target_company_count=5,
            person_roles=[],
            required_evidence=[],
            operations=["unregistered_op"],
            status="ready",
            clarification_questions=[],
            planner_mode="bypassed",
        )

        outcome = executor.execute_plan(db, research_job_id=job.id, plan=bypassed_plan)
        assert outcome.status == "failed"
        assert outcome.error_category == "unsupported_operation"
        assert outcome.steps[0].status == "failed"
        assert outcome.steps[0].attempt_count == 0
        assert registry_calls == 0
    engine.dispose()


def test_e_e_registry_boundary_blocks_arbitrary_sql_from_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test E-E: ToolRegistry only exposes the 4 registered handlers and blocks SQL from DB."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    with session_factory() as db:
        adapter = DemoDataAdapter(db)
        registry = ToolRegistry(adapter)

        assert set(registry.allowed_operations) == {
            "account_search",
            "person_discovery",
            "evidence_fetch",
            "enrichment",
        }

        adapter_calls = 0
        for method_name in ("account_search", "person_discovery", "evidence_fetch", "run_enrichment"):
            orig = getattr(adapter, method_name)

            def make_spy(fn):
                def _spy(*args, **kwargs):
                    nonlocal adapter_calls
                    adapter_calls += 1
                    return fn(*args, **kwargs)
                return _spy

            monkeypatch.setattr(adapter, method_name, make_spy(orig))

        with pytest.raises(UnsupportedToolOperationError):
            registry.execute("raw_sql_query", {"query": "DROP TABLE companies;"})

        assert adapter_calls == 0
    engine.dispose()


def test_e_f_operation_limits_excessive_count_invalid_names_and_malformed_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test E-F: Enforces max_operations limit, rejects invalid names, and validates arguments."""
    engine, session_factory = _setup_seeded_db(tmp_path)
    with session_factory() as db:
        job = ResearchJob(id="res_test_e_f", prompt_text="limits", status="running")
        db.add(job)
        db.flush()

        adapter = DemoDataAdapter(db)
        registry = ToolRegistry(adapter)
        executor = PlanExecutor(registry, max_operations=6)

        handler_calls = 0
        for method_name in ("account_search", "person_discovery", "evidence_fetch", "run_enrichment"):
            monkeypatch.setattr(
                adapter,
                method_name,
                lambda *a, **kw: (_ for _ in ()).throw(AssertionError("No adapter handler may run")),
            )

        # 1. Excessive operation count (bypassed plan with 8 ops > max_operations=6)
        oversized_plan = StrictResearchPlan.model_construct(
            objective="Oversized plan",
            filters=ResearchPlanFilters(),
            target_company_count=5,
            person_roles=[],
            required_evidence=[],
            operations=["account_search"] * 8,
            status="ready",
            clarification_questions=[],
            planner_mode="bypassed",
        )
        outcome = executor.execute_plan(db, research_job_id=job.id, plan=oversized_plan)
        assert outcome.status == "failed"
        assert outcome.error_category == "operation_limit_exceeded"
        assert outcome.steps[0].operation_name == "executor_guard"
        assert outcome.steps[0].status == "failed"
        assert handler_calls == 0

        # 2. Invalid operation name
        with pytest.raises(UnsupportedToolOperationError):
            executor.execute_operation("", {})

        # 3. Malformed operation arguments (negative limit + extra forbidden key)
        with pytest.raises(ValidationError):
            executor.execute_operation(
                "account_search",
                {"limit": -5, "unexpected_sql_injection_field": "DROP TABLE companies"},
            )

        assert handler_calls == 0
    engine.dispose()
