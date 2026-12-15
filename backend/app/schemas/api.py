"""Pydantic v2 API contracts for research, entities, evidence, scoring, and enrichments."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


# ---------------------------------------------------------------------------
# Research Contracts
# ---------------------------------------------------------------------------


class ResearchCreateRequest(BaseModel):
    """Input payload to start a structured GTM research job."""

    prompt: str = Field(..., min_length=1, max_length=1200, description="Natural-language GTM research prompt.")
    max_companies: int = Field(default=15, ge=1, le=25, description="Bounded target candidate count.")
    data_provider: Optional[Literal["demo", "live"]] = Field(default=None, description="Optional per-request provider override.")
    idempotency_key: Optional[str] = Field(default=None, max_length=128)

    @model_validator(mode="before")
    @classmethod
    def accept_query_alias(cls, data: Any) -> Any:
        if isinstance(data, dict) and "prompt" not in data and "query" in data:
            return {**data, "prompt": data["query"]}
        return data

    @field_validator("prompt")
    @classmethod
    def prompt_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Research prompt cannot be empty or whitespace only.")
        return cleaned


class ResearchPlanFilters(BaseModel):
    """Typed search constraints extracted by the planner."""

    company_names: list[str] = Field(default_factory=list)
    geography: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    employee_min: Optional[int] = Field(default=None, ge=1)
    employee_max: Optional[int] = Field(default=None, ge=1)


class ResearchPlanPreview(BaseModel):
    """Structured, bounded research plan preview."""

    objective: str
    filters: ResearchPlanFilters
    target_company_count: int
    person_roles: list[str] = Field(default_factory=list)
    required_evidence: list[str] = Field(default_factory=list)
    operations: list[str] = Field(default_factory=list)
    status: Literal["ready", "clarification_required", "unsupported"]
    clarification_questions: list[str] = Field(default_factory=list)
    planner_mode: str = "demo_deterministic"


class ResearchStepOut(BaseModel):
    """Execution record for one step of a research job."""

    id: str
    step_order: int
    operation_name: str
    input_summary: dict[str, Any]
    status: str
    output_summary: Optional[dict[str, Any]] = None
    error_category: Optional[str] = None
    error_message: Optional[str] = None
    attempt_count: int
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class ResearchJobResponse(BaseModel):
    """Full status and plan summary for a research job."""

    id: str
    prompt_text: str
    status: str
    plan: Optional[ResearchPlanPreview] = None
    clarification_questions: list[str] = Field(default_factory=list)
    result_count: int
    summary_text: Optional[str] = None
    estimated_units: int
    actual_units: int
    usage_label: str = "demo_units"
    error_category: Optional[str] = None
    error_message: Optional[str] = None
    is_demo: bool = True
    steps: list[ResearchStepOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime] = None


class ResearchJobSummaryOut(BaseModel):
    """Compact summary item for recent research runs list."""

    id: str
    prompt_text: str
    status: str
    result_count: int
    estimated_units: int
    is_demo: bool
    created_at: datetime


class ResearchJobListResponse(BaseModel):
    """Paginated list of recent research jobs."""

    items: list[ResearchJobSummaryOut]
    page: int
    page_size: int
    total_items: int
    total_pages: int


# ---------------------------------------------------------------------------
# Results & Entity Contracts
# ---------------------------------------------------------------------------


class PersonSummaryOut(BaseModel):
    """Normalized decision-maker or contact record."""

    id: str
    full_name: str
    role_title: str
    role_category: str
    seniority: Optional[str] = None
    email_status: str
    is_decision_maker: bool
    is_demo: bool = True


class SignalSummaryOut(BaseModel):
    """Normalized GTM signal linked to a company."""

    id: str
    signal_type: str
    polarity: str
    strength: float
    freshness_days: int
    source_reliability: float
    summary: str
    evidence_id: Optional[str] = None
    observed_at: datetime


class GroundedClaimOut(BaseModel):
    """Single factual claim tied directly to supporting evidence or explicit gap state."""

    claim: str
    value: str
    status: str
    evidence_ids: list[str] = Field(default_factory=list)


class CompanyResultItem(BaseModel):
    """Structured row displayed in the intelligence results workspace."""

    id: str
    name: str
    domain: str
    location: str
    country: str
    employee_range: str
    industry: str
    relevant_contact: str
    contacts: list[PersonSummaryOut] = Field(default_factory=list)
    icp_score: Optional[float] = None
    score_formula_version: Optional[str] = None
    signals: list[SignalSummaryOut] = Field(default_factory=list)
    evidence_status: str
    evidence_count: int
    missing_claims: list[str] = Field(default_factory=list)
    has_conflicts: bool = False
    has_stale_evidence: bool = False
    grounded_claims: list[GroundedClaimOut] = Field(default_factory=list)
    fit_rationale: str
    is_demo: bool = True
    demo_label: str = "DEMO_CORPUS"


class ResearchResultsResponse(BaseModel):
    """Paginated, filterable research results collection."""

    research_id: str
    status: str
    is_demo: bool
    items: list[CompanyResultItem]
    page: int
    page_size: int
    total_items: int
    total_pages: int


# ---------------------------------------------------------------------------
# Evidence & Provenance Contracts
# ---------------------------------------------------------------------------


class EvidenceItemOut(BaseModel):
    """Traceable evidence record linking a claim to a source."""

    id: str
    entity_type: str
    entity_id: str
    claim_field: str
    observed_value: str
    source_url_or_id: str
    source_name: str
    retrieved_at: datetime
    evidence_type: str
    status: str
    is_stale: bool = False
    age_days: Optional[int] = None
    confidence: Optional[float] = None
    supporting_excerpt: Optional[str] = None
    conflict_group: Optional[str] = None
    is_demo: bool = True


class ConflictGroupOut(BaseModel):
    """Preserved contradictory observations for the same entity claim."""

    claim_field: str
    conflict_group: Optional[str] = None
    observations: list[EvidenceItemOut]


class EntityEvidenceResponse(BaseModel):
    """All evidence items and conflict/staleness flags for a company or person."""

    entity_id: str
    entity_type: str
    entity_name: str
    is_demo: bool
    has_conflicts: bool
    has_stale_evidence: bool
    has_insufficient_evidence: bool
    observed_facts: list[EvidenceItemOut] = Field(default_factory=list)
    derived_observations: list[EvidenceItemOut] = Field(default_factory=list)
    conflicts: list[ConflictGroupOut] = Field(default_factory=list)
    missing_claims: list[str] = Field(default_factory=list)
    stale_evidence_ids: list[str] = Field(default_factory=list)
    claim_coverage: dict[str, str] = Field(default_factory=dict)
    grounded_summary: str = ""
    evidence: list[EvidenceItemOut]


# ---------------------------------------------------------------------------
# Deterministic Score Contracts
# ---------------------------------------------------------------------------


class ScoreFactorOut(BaseModel):
    """One weighted factor inside a deterministic ICP score."""

    factor: str
    label: str
    awarded_points: float
    max_points: float
    status: str
    rationale: str
    evidence_ids: list[str] = Field(default_factory=list)


class EntityScoreResponse(BaseModel):
    """Deterministic score breakdown separated from observed company facts."""

    entity_id: str
    entity_name: str
    score_type: str
    total_score: float
    max_possible_score: float = 100.0
    formula_version: str
    is_derived: bool = True
    weights: dict[str, float]
    factors: list[ScoreFactorOut]
    signals: list[SignalSummaryOut] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    missing_input_policy: str = (
        "Missing inputs receive 0 points; conflicting observations are penalized; stale evidence is discounted."
    )
    evidence_refs: list[str]
    is_demo: bool
    generated_at: datetime


# ---------------------------------------------------------------------------
# Asynchronous Enrichment Contracts
# ---------------------------------------------------------------------------


class EnrichmentCreateRequest(BaseModel):
    """Request to validate and preview an enrichment job before confirmation."""

    research_job_id: Optional[str] = Field(default=None, max_length=64)
    operation_name: str = Field(..., min_length=1, max_length=64)
    company_ids: list[str] = Field(..., min_length=1, max_length=25)
    column_label: Optional[str] = Field(default=None, max_length=120)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


class EnrichmentRunRequest(BaseModel):
    """Confirmation payload to start or safely retry failed units."""

    confirmed: bool = Field(default=True)
    retry_failed_only: bool = Field(default=False)
    unit_ids: Optional[list[str]] = Field(default=None)


class EnrichmentUnitOut(BaseModel):
    """Status and partial result for a single company inside an enrichment job."""

    id: str
    company_id: str
    company_name: str
    status: str
    attempt_count: int
    result_summary: Optional[str] = None
    result_data: Optional[dict[str, Any]] = None
    error_category: Optional[str] = None
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class EnrichmentJobResponse(BaseModel):
    """Enrichment job preview, progress, and per-row status."""

    id: str
    research_job_id: Optional[str] = None
    operation_name: str
    column_label: str
    status: str
    confirmed: bool
    total_units: int
    completed_units: int
    failed_units: int
    skipped_units: int
    estimated_usage_units: int
    usage_label: str = "demo_units"
    units: list[EnrichmentUnitOut]
    created_at: datetime
    updated_at: datetime
    completed_at: Optional[datetime] = None
