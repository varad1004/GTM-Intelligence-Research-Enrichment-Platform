"""Bounded step-by-step PlanExecutor with transient-error retries and audit logging."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.ai.planner import ALLOWED_OPERATIONS, StrictResearchPlan
from app.database.base import utc_now
from app.models import ResearchStep
from app.tools.base import (
    AccountSearchOutput,
    EvidenceFetchOutput,
    NormalizedCompany,
    PersonDiscoveryOutput,
    ToolExecutionError,
    ToolRegistry,
    TransientToolError,
    UnsupportedToolOperationError,
)


@dataclass
class ExecutionResult:
    """Aggregated typed outputs produced by running a validated research plan."""

    status: str  # "completed" | "partial" | "failed"
    companies: list[NormalizedCompany] = field(default_factory=list)
    people_by_company: dict[str, list[Any]] = field(default_factory=dict)
    evidence_by_company: dict[str, list[Any]] = field(default_factory=dict)
    missing_fields_by_company: dict[str, list[str]] = field(default_factory=dict)
    steps: list[ResearchStep] = field(default_factory=list)
    error_category: str | None = None
    error_message: str | None = None


class PlanExecutor:
    """Executes allowlisted plan operations step-by-step and records ResearchStep rows."""

    ALLOWED_OPERATIONS: frozenset[str] = frozenset(ALLOWED_OPERATIONS)

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        max_transient_retries: int = 2,
        max_operations: int = 6,
    ) -> None:
        self.registry = registry
        self.max_transient_retries = max_transient_retries
        self.max_operations = max_operations

    def execute_operation(self, operation_name: str, params: dict[str, Any]) -> BaseModel:
        """Enforce executor-level operation allowlist before dispatching to ToolRegistry."""
        if operation_name not in self.ALLOWED_OPERATIONS or operation_name not in self.registry.allowed_operations:
            allowed = sorted(self.ALLOWED_OPERATIONS & set(self.registry.allowed_operations))
            raise UnsupportedToolOperationError(operation_name, allowed)
        return self.registry.execute(operation_name, params)

    def _build_step_params(
        self,
        op_name: str,
        plan: StrictResearchPlan,
        discovered_company_ids: list[str],
    ) -> dict[str, Any]:
        if op_name == "account_search":
            return {
                "company_names": plan.filters.company_names,
                "geography": plan.filters.geography,
                "industries": plan.filters.industries,
                "employee_min": plan.filters.employee_min,
                "employee_max": plan.filters.employee_max,
                "limit": plan.target_company_count,
            }
        if op_name == "person_discovery":
            return {
                "company_ids": discovered_company_ids,
                "target_roles": plan.person_roles,
            }
        if op_name == "evidence_fetch":
            return {
                "company_ids": discovered_company_ids,
                "required_fields": plan.required_evidence,
            }
        if op_name == "enrichment":
            first_cid = discovered_company_ids[0] if discovered_company_ids else ""
            return {
                "operation_name": "verify_company_profile",
                "company_id": first_cid,
            }
        return {}

    def execute_plan(
        self,
        db: Session,
        *,
        research_job_id: str,
        plan: StrictResearchPlan,
    ) -> ExecutionResult:
        """Execute every step in plan.operations with bounded retries on transient errors."""
        if len(plan.operations) > self.max_operations:
            msg = (
                f"Plan operation count ({len(plan.operations)}) exceeds "
                f"executor limit ({self.max_operations})."
            )
            now = utc_now()
            guard_step = ResearchStep(
                id=f"step_{uuid.uuid4().hex[:12]}",
                research_job_id=research_job_id,
                step_order=1,
                operation_name="executor_guard",
                input_summary_json={"operation_count": len(plan.operations)},
                status="failed",
                output_summary_json={"blocked": True, "operation_count": len(plan.operations)},
                error_category="operation_limit_exceeded",
                error_message=msg,
                attempt_count=0,
                started_at=now,
                completed_at=now,
            )
            db.add(guard_step)
            db.flush()
            return ExecutionResult(
                status="failed",
                steps=[guard_step],
                error_category="operation_limit_exceeded",
                error_message=msg,
            )

        result = ExecutionResult(status="completed")
        company_ids: list[str] = []
        failed_steps = 0
        completed_steps = 0

        for idx, op_name in enumerate(plan.operations, start=1):
            step_params = self._build_step_params(op_name, plan, company_ids)
            step = ResearchStep(
                id=f"step_{uuid.uuid4().hex[:12]}",
                research_job_id=research_job_id,
                step_order=idx,
                operation_name=op_name,
                input_summary_json=step_params,
                status="running",
                attempt_count=0,
                started_at=utc_now(),
            )
            db.add(step)
            db.flush()

            # Enforce allowlist independently inside the executor before any execution
            if op_name not in self.ALLOWED_OPERATIONS or op_name not in self.registry.allowed_operations:
                msg = f"Operation '{op_name}' is not in the executor allowlist and was blocked."
                step.status = "failed"
                step.error_category = "unsupported_operation"
                step.error_message = msg
                step.output_summary_json = {"blocked": True, "operation": op_name}
                step.completed_at = utc_now()
                failed_steps += 1
                result.error_category = "unsupported_operation"
                result.error_message = msg
                result.steps.append(step)
                continue

            # Skip enrichment step cleanly when no companies matched search
            if op_name == "enrichment" and not company_ids:
                step.status = "skipped"
                step.output_summary_json = {"reason": "no_candidate_companies"}
                step.completed_at = utc_now()
                result.steps.append(step)
                continue

            step_succeeded = False
            last_error: ToolExecutionError | None = None

            for attempt in range(1, self.max_transient_retries + 2):
                step.attempt_count = attempt
                try:
                    output = self.execute_operation(op_name, step_params)
                    if isinstance(output, AccountSearchOutput):
                        result.companies = output.companies
                        company_ids = [c.id for c in output.companies]
                        step.output_summary_json = {
                            "matched_companies": output.total_matched,
                            "adapter": output.adapter_name,
                        }
                    elif isinstance(output, PersonDiscoveryOutput):
                        result.people_by_company = output.people_by_company
                        step.output_summary_json = {
                            "people_found": output.total_people,
                            "adapter": output.adapter_name,
                        }
                    elif isinstance(output, EvidenceFetchOutput):
                        result.evidence_by_company = output.evidence_by_company
                        result.missing_fields_by_company = output.missing_fields_by_company
                        step.output_summary_json = {
                            "evidence_records": output.total_evidence,
                            "companies_with_gaps": len(output.missing_fields_by_company),
                            "adapter": output.adapter_name,
                        }
                    else:
                        step.output_summary_json = output.model_dump()

                    step.status = "completed"
                    step.completed_at = utc_now()
                    step_succeeded = True
                    completed_steps += 1
                    break

                except TransientToolError as exc:
                    last_error = exc
                    if attempt <= self.max_transient_retries:
                        continue
                except ToolExecutionError as exc:
                    last_error = exc
                    break
                except Exception as exc:
                    last_error = ToolExecutionError(
                        "tool_execution_error",
                        f"Unexpected tool failure ({type(exc).__name__}).",
                        transient=False,
                    )
                    break

            if not step_succeeded and last_error is not None:
                step.status = "failed"
                step.error_category = last_error.category
                step.error_message = last_error.message
                step.completed_at = utc_now()
                failed_steps += 1
                result.error_category = last_error.category
                result.error_message = last_error.message

            result.steps.append(step)

        if failed_steps == 0:
            result.status = "completed"
        elif completed_steps > 0:
            result.status = "partial"
        else:
            result.status = "failed"

        return result
