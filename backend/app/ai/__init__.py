"""AI planning and optional LLM client package."""

from app.ai.llm_client import (
    BaseLLMClient,
    DemoLLMClient,
    LLMClientError,
    MalformedLLMOutputError,
    TransientLLMError,
    get_llm_client,
)
from app.ai.planner import ResearchPlanner, StrictResearchPlan, detect_unsupported_request
from app.ai.synthesis import synthesize_company_claims, synthesize_entity_evidence_summary

__all__ = [
    "BaseLLMClient",
    "DemoLLMClient",
    "LLMClientError",
    "MalformedLLMOutputError",
    "ResearchPlanner",
    "StrictResearchPlan",
    "TransientLLMError",
    "detect_unsupported_request",
    "get_llm_client",
    "synthesize_company_claims",
    "synthesize_entity_evidence_summary",
]
