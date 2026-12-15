"""Typed tool interfaces, normalized adapter boundary, and allowlisted ToolRegistry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Callable, Optional

from pydantic import BaseModel, ConfigDict, Field


class ToolExecutionError(Exception):
    """Structured error raised by a tool or provider adapter."""

    def __init__(self, category: str, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.category = category
        self.message = message
        self.transient = transient


class TransientToolError(ToolExecutionError):
    """Retryable failure such as provider timeout or rate limit (HTTP 429)."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(category, message, transient=True)


class UnsupportedToolOperationError(ToolExecutionError):
    """Raised when an operation name is not in the explicit tool allowlist."""

    def __init__(self, operation: str, allowed: list[str]) -> None:
        super().__init__(
            "unsupported_operation",
            f"Operation '{operation}' is not allowlisted. Permitted: {', '.join(allowed)}.",
            transient=False,
        )


# ---------------------------------------------------------------------------
# Normalized Adapter Input / Output Schemas (shared by Demo & Live Adapters)
# ---------------------------------------------------------------------------


class NormalizedCompany(BaseModel):
    """Normalized company record returned by any DataProviderAdapter."""

    id: str
    name: str
    domain: Optional[str] = None
    country: Optional[str] = None
    location_display: Optional[str] = None
    industry: Optional[str] = None
    business_model: Optional[str] = None
    employee_min: Optional[int] = None
    employee_max: Optional[int] = None
    employee_range_label: Optional[str] = None
    is_demo: bool = True
    data_origin: str = "demo"


class NormalizedPerson(BaseModel):
    """Normalized decision-maker record returned by any DataProviderAdapter."""

    id: str
    company_id: str
    full_name: str
    role_title: str
    role_category: str
    seniority: Optional[str] = None
    email_status: str = "not_available"
    source_identifier: Optional[str] = None
    is_decision_maker: bool = True
    is_demo: bool = True


class NormalizedEvidence(BaseModel):
    """Normalized provenance item returned by any DataProviderAdapter."""

    id: str
    entity_type: str
    entity_id: str
    company_id: str
    claim_field: str
    observed_value: str
    source_url_or_id: str
    source_name: str
    retrieved_at: datetime
    evidence_type: str
    status: str
    confidence: Optional[float] = None
    supporting_excerpt: Optional[str] = None
    conflict_group: Optional[str] = None
    is_demo: bool = True


class AccountSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_names: list[str] = Field(default_factory=list)
    geography: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list)
    employee_min: Optional[int] = Field(default=None, ge=1)
    employee_max: Optional[int] = Field(default=None, ge=1)
    limit: int = Field(default=15, ge=1, le=25)


class AccountSearchOutput(BaseModel):
    companies: list[NormalizedCompany]
    total_matched: int
    adapter_name: str
    is_demo: bool = True


class PersonDiscoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_ids: list[str] = Field(default_factory=list, max_length=25)
    target_roles: list[str] = Field(default_factory=list, max_length=8)


class PersonDiscoveryOutput(BaseModel):
    people_by_company: dict[str, list[NormalizedPerson]]
    total_people: int
    adapter_name: str
    is_demo: bool = True


class EvidenceFetchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_ids: list[str] = Field(default_factory=list, max_length=25)
    required_fields: list[str] = Field(default_factory=list, max_length=8)


class EvidenceFetchOutput(BaseModel):
    evidence_by_company: dict[str, list[NormalizedEvidence]]
    total_evidence: int
    missing_fields_by_company: dict[str, list[str]]
    adapter_name: str
    is_demo: bool = True


class EnrichmentToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_name: str = Field(..., min_length=1, max_length=64)
    company_id: str = Field(..., min_length=1, max_length=64)


class EnrichmentToolOutput(BaseModel):
    company_id: str
    operation_name: str
    status: str
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    is_demo: bool = True


# ---------------------------------------------------------------------------
# Adapter Boundary & Allowlisted Registry
# ---------------------------------------------------------------------------


class DataProviderAdapter(ABC):
    """Explicit provider boundary implemented by DemoDataAdapter and future live providers."""

    adapter_name: str = "base"
    is_demo: bool = True

    @abstractmethod
    def account_search(self, params: AccountSearchInput) -> AccountSearchOutput:
        """Search candidate companies within strict bounds."""

    @abstractmethod
    def person_discovery(self, params: PersonDiscoveryInput) -> PersonDiscoveryOutput:
        """Discover decision-makers for selected company IDs."""

    @abstractmethod
    def evidence_fetch(self, params: EvidenceFetchInput) -> EvidenceFetchOutput:
        """Fetch traceable evidence records and flag missing claims."""

    @abstractmethod
    def run_enrichment(self, params: EnrichmentToolInput) -> EnrichmentToolOutput:
        """Run a single bounded enrichment operation on one company."""


class ToolRegistry:
    """Allowlisted registry mapping permitted operation names to typed adapter calls."""

    def __init__(self, adapter: DataProviderAdapter) -> None:
        self.adapter = adapter
        self._handlers: dict[str, tuple[type[BaseModel], Callable[[Any], BaseModel]]] = {
            "account_search": (AccountSearchInput, adapter.account_search),
            "person_discovery": (PersonDiscoveryInput, adapter.person_discovery),
            "evidence_fetch": (EvidenceFetchInput, adapter.evidence_fetch),
            "enrichment": (EnrichmentToolInput, adapter.run_enrichment),
        }

    @property
    def allowed_operations(self) -> list[str]:
        return list(self._handlers.keys())

    def execute(self, operation_name: str, raw_params: dict[str, Any]) -> BaseModel:
        """Validate operation name and input schema before invoking the adapter."""
        if operation_name not in self._handlers:
            raise UnsupportedToolOperationError(operation_name, self.allowed_operations)

        input_schema, handler = self._handlers[operation_name]
        validated_input = input_schema.model_validate(raw_params)
        return handler(validated_input)
