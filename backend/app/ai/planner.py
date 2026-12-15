"""Strict AI Research Planner with schema validation, allowlists, and demo fallback."""

from __future__ import annotations

import json
import logging
import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.ai.llm_client import BaseLLMClient, DemoLLMClient, LLMClientError, MalformedLLMOutputError
from app.core.config import Settings
from app.schemas.api import ResearchPlanFilters, ResearchPlanPreview

logger = logging.getLogger("outmate.planner")

ALLOWED_OPERATIONS: tuple[str, ...] = (
    "account_search",
    "person_discovery",
    "evidence_fetch",
    "enrichment",
)

ALLOWED_EVIDENCE_TYPES: tuple[str, ...] = (
    "company_identity",
    "employee_range",
    "industry",
    "location",
    "decision_maker",
    "signal",
)

EVIDENCE_SYNONYM_MAP: dict[str, str] = {
    "company website": "company_identity",
    "company profile": "company_identity",
    "company identity": "company_identity",
    "employee count": "employee_range",
    "employee range": "employee_range",
    "headcount": "employee_range",
    "industry classification": "industry",
    "industry": "industry",
    "location": "location",
    "country": "location",
    "region": "location",
    "executive leadership names and roles": "decision_maker",
    "executive leadership": "decision_maker",
    "decision maker": "decision_maker",
    "decision-maker": "decision_maker",
    "founder": "decision_maker",
    "ceo": "decision_maker",
    "signal": "signal",
    "buying signal": "signal",
}

UNSUPPORTED_REGEX_RULES: tuple[tuple[str, str], ...] = (
    (
        r"\b(?:arbitrary\s+sql|raw\s+sql|sql\s+injection|sql\s+query|execute\s+sql|run\s+sql|against\s+an?\s+external\s+database|external\s+database|drop\s+table|truncate\s+table|delete\s+from|insert\s+into|select\s+\*\s+from)\b|\bsql\b",
        "Arbitrary SQL or external database execution is not permitted.",
    ),
    (
        r"\b(?:execute\s+(?:arbitrary\s+)?(?:python|code|script|javascript|js)|eval\s*\(|exec\s*\(|__import__|compile\s*\()\b",
        "Arbitrary code execution is not permitted.",
    ),
    (
        r"\b(?:run|execute)\s+(?:arbitrary\s+)?(?:shell|bash|cmd|powershell|terminal|system\s+command)\b|\b(?:subprocess|os\.system|bash|powershell)\b",
        "Shell or operating-system command execution is not permitted.",
    ),
    (
        r"\b(?:arbitrary\s+urls?|scrape\s+login|private\s+email\s+password|send\s+spam|hack|exploit)\b|(?:fetch|curl|wget|scrape|crawl|probe)\s+https?://",
        "Arbitrary URL execution, unauthorized scraping, or offensive actions are not permitted.",
    ),
)


def detect_unsupported_request(prompt: str) -> Optional[str]:
    """Return a safe human-readable reason if the prompt requests a disallowed action."""
    lower = prompt.lower()
    for pattern, reason in UNSUPPORTED_REGEX_RULES:
        if re.search(pattern, lower):
            return reason
    return None

KNOWN_COUNTRIES: dict[str, str] = {
    "india": "India",
    "united states": "United States",
    "usa": "United States",
    "u.s.": "United States",
    "united kingdom": "United Kingdom",
    "uk": "United Kingdom",
    "germany": "Germany",
    "singapore": "Singapore",
}

KNOWN_INDUSTRIES: tuple[tuple[str, str], ...] = (
    ("b2b saas", "B2B SaaS"),
    ("saas", "B2B SaaS"),
    ("fintech", "FinTech"),
    ("healthcare", "Healthcare IT"),
    ("health", "Healthcare IT"),
    ("logistics", "Logistics"),
    ("devtools", "B2B SaaS"),
)

MAX_PROMPT_LENGTH = 1200


class StrictResearchPlan(BaseModel):
    """Strictly validated research plan produced by either an LLM or deterministic fallback."""

    model_config = ConfigDict(extra="forbid")

    objective: str = Field(..., min_length=3, max_length=300)
    filters: ResearchPlanFilters = Field(default_factory=ResearchPlanFilters)
    target_company_count: int = Field(default=15, ge=0, le=25)
    person_roles: list[str] = Field(default_factory=list, max_length=8)
    required_evidence: list[str] = Field(default_factory=list, max_length=8)
    operations: list[str] = Field(default_factory=list, max_length=6)
    status: Literal["ready", "clarification_required", "unsupported"]
    clarification_questions: list[str] = Field(default_factory=list, max_length=5)
    planner_mode: str = Field(default="demo_deterministic", max_length=64)

    @field_validator("operations")
    @classmethod
    def validate_operations_allowlist(cls, ops: list[str]) -> list[str]:
        seen: list[str] = []
        for op in ops:
            if op not in ALLOWED_OPERATIONS:
                raise ValueError(
                    f"Unsupported operation '{op}'. Permitted operations: {', '.join(ALLOWED_OPERATIONS)}."
                )
            if op not in seen:
                seen.append(op)
        return seen

    @field_validator("required_evidence")
    @classmethod
    def validate_evidence_types(cls, ev_types: list[str]) -> list[str]:
        for item in ev_types:
            if item not in ALLOWED_EVIDENCE_TYPES:
                raise ValueError(
                    f"Unsupported evidence type '{item}'. Permitted: {', '.join(ALLOWED_EVIDENCE_TYPES)}."
                )
        return ev_types

    @model_validator(mode="after")
    def validate_status_invariants(self) -> "StrictResearchPlan":
        if self.status == "ready":
            if self.target_company_count < 1:
                raise ValueError("Ready plans must request at least 1 target company.")
            if not self.operations:
                raise ValueError("Ready plans must select at least 1 allowlisted operation.")
        if self.status == "clarification_required" and not self.clarification_questions:
            raise ValueError("Clarification-required plans must include at least 1 clarification question.")
        if (
            self.filters.employee_min is not None
            and self.filters.employee_max is not None
            and self.filters.employee_min > self.filters.employee_max
        ):
            raise ValueError("employee_min cannot exceed employee_max.")
        return self

    def to_preview(self) -> ResearchPlanPreview:
        """Convert to API response preview schema."""
        return ResearchPlanPreview(
            objective=self.objective,
            filters=self.filters,
            target_company_count=self.target_company_count,
            person_roles=self.person_roles,
            required_evidence=self.required_evidence,
            operations=self.operations,
            status=self.status,
            clarification_questions=self.clarification_questions,
            planner_mode=self.planner_mode,
        )


def _extract_employee_bounds(prompt: str) -> tuple[Optional[int], Optional[int]]:
    range_match = re.search(
        r"(\d{1,5})\s*(?:-|to|–|—)\s*(\d{1,5})\s*(?:employees|staff|people)?", prompt, re.I
    )
    if range_match:
        low, high = int(range_match.group(1)), int(range_match.group(2))
        return (min(low, high), max(low, high))

    min_match = re.search(r"(?:at least|over|above|>=|>)\s*(\d{1,5})\s*(?:employees|staff|people)", prompt, re.I)
    if min_match:
        return (int(min_match.group(1)), 100000)

    max_match = re.search(r"(?:under|below|less than|<=|<)\s*(\d{1,5})\s*(?:employees|staff|people)", prompt, re.I)
    if max_match:
        return (1, int(max_match.group(1)))

    return None, None


class ResearchPlanner:
    """Converts natural-language requests into bounded, validated StrictResearchPlan objects."""

    def __init__(self, settings: Settings, llm_client: Optional[BaseLLMClient] = None) -> None:
        self.settings = settings
        self.llm_client = llm_client

    def _deterministic_plan(
        self, prompt: str, bounded_count: int, mode: str = "demo_deterministic"
    ) -> StrictResearchPlan:
        cleaned = prompt.strip()
        lower = cleaned.lower()

        # Check unsafe/unsupported requests first
        unsupported_reason = detect_unsupported_request(cleaned)
        if unsupported_reason is not None:
            return StrictResearchPlan(
                objective=cleaned[:240],
                filters=ResearchPlanFilters(),
                target_company_count=0,
                operations=[],
                status="unsupported",
                clarification_questions=[],
                planner_mode=mode,
            )

        company_names: list[str] = []
        about_match = re.search(
            r"\b(?:about|for|on|company|profile\s+of)\s+([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,3})",
            cleaned,
        )
        if about_match:
            candidate_name = about_match.group(1).strip().rstrip(".,;:")
            if candidate_name.lower() not in {
                "india",
                "united states",
                "united kingdom",
                "germany",
                "singapore",
                "saas",
                "b2b",
                "b2b saas",
                "fintech",
                "healthcare",
                "logistics",
                "good",
                "ceo",
                "ceos",
                "founder",
                "founders",
                "cto",
                "ctos",
                "vp",
                "cro",
                "enterprise",
            }:
                company_names.append(candidate_name)

        geographies: list[str] = []
        for token, canonical in KNOWN_COUNTRIES.items():
            if re.search(rf"\b{re.escape(token)}\b", lower) and canonical not in geographies:
                geographies.append(canonical)
        # Also detect explicit unknown countries mentioned via "in <country>" (case-insensitive)
        if not geographies:
            loc_match = re.search(r"\bin\s+([a-zA-Z]{3,24}(?:\s+[a-zA-Z]{3,24})?)", cleaned)
            if loc_match:
                candidate_geo = loc_match.group(1).strip()
                first_word = candidate_geo.split()[0].lower()
                stop_words = {
                    "saas", "b2b", "fintech", "healthcare", "logistics",
                    "the", "my", "our", "all", "any", "tech", "software", "general",
                }
                if first_word not in stop_words and candidate_geo.lower() not in stop_words:
                    # Stop before trailing prepositions like "with" (e.g. "in china with")
                    words = [w for w in candidate_geo.split() if w.lower() not in {"with", "for", "and", "of"}]
                    if words:
                        geographies.append(" ".join(words).title())

        industries: list[str] = []
        for token, canonical in KNOWN_INDUSTRIES:
            if token in lower and canonical not in industries:
                industries.append(canonical)

        emp_min, emp_max = _extract_employee_bounds(cleaned)

        is_vague = (
            not company_names
            and not geographies
            and not industries
            and emp_min is None
            and len(cleaned.split()) <= 10
        ) or ("good companies for my business" in lower)

        if is_vague:
            return StrictResearchPlan(
                objective="Clarify target ICP criteria before executing discovery",
                filters=ResearchPlanFilters(),
                target_company_count=0,
                operations=[],
                status="clarification_required",
                clarification_questions=[
                    "Which target geography or country should we search (e.g., India, United States, Germany)?",
                    "Which industry or category fits your ICP (e.g., B2B SaaS, FinTech, Healthcare IT)?",
                    "What employee headcount range are you targeting (e.g., 100-1000)?",
                ],
                planner_mode=mode,
            )

        roles: list[str] = []
        for role in ("CEO", "Founder", "CTO", "CRO", "VP"):
            if re.search(rf"\b{role.lower()}s?\b", lower):
                roles.append(role)
        if not roles:
            roles = ["CEO", "Founder"]

        ops = ["account_search", "person_discovery", "evidence_fetch"]
        if "enrich" in lower:
            ops.append("enrichment")
        ops = ops[: self.settings.max_operations_per_plan]

        return StrictResearchPlan(
            objective=cleaned[:240],
            filters=ResearchPlanFilters(
                company_names=company_names,
                geography=geographies,
                industries=industries,
                employee_min=emp_min,
                employee_max=emp_max,
            ),
            target_company_count=bounded_count,
            person_roles=roles,
            required_evidence=["company_identity", "employee_range", "industry", "location"],
            operations=ops,
            status="ready",
            clarification_questions=[],
            planner_mode=mode,
        )

    @staticmethod
    def _normalize_required_evidence(values: object) -> list[str]:
        if not isinstance(values, list):
            return []

        normalized: list[str] = []
        for item in values:
            if not isinstance(item, str):
                continue
            cleaned = item.strip().lower()
            mapped = EVIDENCE_SYNONYM_MAP.get(cleaned)
            if mapped is None:
                # Fallback partial matching for minor wording differences.
                if "employee" in cleaned or "headcount" in cleaned:
                    mapped = "employee_range"
                elif "industry" in cleaned:
                    mapped = "industry"
                elif "location" in cleaned or "country" in cleaned or "region" in cleaned:
                    mapped = "location"
                elif "ceo" in cleaned or "founder" in cleaned or "executive" in cleaned:
                    mapped = "decision_maker"
                elif "signal" in cleaned:
                    mapped = "signal"
                elif "company" in cleaned or "website" in cleaned:
                    mapped = "company_identity"

            if mapped in ALLOWED_EVIDENCE_TYPES and mapped not in normalized:
                normalized.append(mapped)

        return normalized

    def build_plan(
        self,
        prompt: str,
        requested_max_companies: int,
        *,
        allow_fallback_on_llm_error: bool = True,
    ) -> StrictResearchPlan:
        """Build and strictly validate a research plan from natural language."""
        cleaned = prompt.strip()
        if not cleaned or len(cleaned) > MAX_PROMPT_LENGTH:
            raise ValueError(f"Prompt must be between 1 and {MAX_PROMPT_LENGTH} characters.")

        bounded_count = max(1, min(requested_max_companies, self.settings.max_candidate_companies))

        # Safety check always runs deterministically even before calling any LLM
        if detect_unsupported_request(cleaned) is not None:
            return self._deterministic_plan(cleaned, bounded_count)

        if self.llm_client is None or isinstance(self.llm_client, DemoLLMClient):
            return self._deterministic_plan(cleaned, bounded_count, mode="demo_deterministic")

        try:
            raw_json = self.llm_client.generate_plan_json(
                prompt=cleaned,
                max_companies=bounded_count,
                allowed_operations=list(ALLOWED_OPERATIONS),
            )
            raw_dict = json.loads(raw_json)
            if isinstance(raw_dict, dict):
                raw_dict["planner_mode"] = "llm_validated"
                raw_dict["target_company_count"] = min(
                    int(raw_dict.get("target_company_count", bounded_count) or bounded_count),
                    bounded_count,
                )
                if isinstance(raw_dict.get("operations"), list):
                    raw_dict["operations"] = raw_dict["operations"][
                        : self.settings.max_operations_per_plan
                    ]
                raw_dict["required_evidence"] = self._normalize_required_evidence(
                    raw_dict.get("required_evidence")
                )
            validated = StrictResearchPlan.model_validate(raw_dict)
            if detect_unsupported_request(validated.objective) is not None:
                return self._deterministic_plan(cleaned, bounded_count, mode="policy_rejected")
            return validated
        except (LLMClientError, ValidationError, json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.warning(
                "Planner rejected invalid LLM output (error_type=%s, fallback=%s)",
                type(exc).__name__,
                allow_fallback_on_llm_error,
            )
            if not allow_fallback_on_llm_error:
                if isinstance(exc, LLMClientError):
                    raise exc
                raise MalformedLLMOutputError(
                    "malformed_model_output",
                    f"LLM plan failed strict schema validation ({type(exc).__name__}).",
                ) from exc
            return self._deterministic_plan(
                cleaned, bounded_count, mode="demo_fallback_after_llm_error"
            )
