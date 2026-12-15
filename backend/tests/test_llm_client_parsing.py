"""Tests for robust JSON extraction from provider LLM responses."""

import pytest

from app.ai.llm_client import HttpLLMClient, MalformedLLMOutputError


def test_extract_json_object_accepts_markdown_fenced_json() -> None:
    raw = """```json
{
  \"objective\": \"Find B2B SaaS companies in India\",
  \"filters\": {\"geography\": [\"India\"], \"industries\": [\"B2B SaaS\"]},
  \"target_company_count\": 10,
  \"operations\": [\"account_search\", \"person_discovery\"],
  \"status\": \"ready\",
  \"clarification_questions\": []
}
```"""

    parsed = HttpLLMClient._extract_json_object(raw)
    assert parsed["status"] == "ready"
    assert parsed["target_company_count"] == 10


def test_extract_json_object_accepts_prefixed_text() -> None:
    raw = (
        "Here is the structured plan you asked for:\n"
        "{\"objective\":\"Find B2B SaaS\",\"filters\":{},\"target_company_count\":5,"
        "\"operations\":[\"account_search\"],\"status\":\"ready\",\"clarification_questions\":[]}"
    )

    parsed = HttpLLMClient._extract_json_object(raw)
    assert parsed["objective"] == "Find B2B SaaS"


def test_extract_json_object_rejects_non_object_json() -> None:
    with pytest.raises(MalformedLLMOutputError):
        HttpLLMClient._extract_json_object("[1, 2, 3]")


def test_normalize_gemini_model_name_strips_models_prefix() -> None:
    assert HttpLLMClient._normalize_gemini_model_name("models/gemini-2.5-flash") == "gemini-2.5-flash"


def test_select_gemini_model_prefers_generate_content_and_best_match() -> None:
    catalog = [
        {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/gemini-1.5-flash", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
    ]
    selected = HttpLLMClient._select_gemini_model_from_catalog(catalog, "gemini-2.5-flash")
    assert selected == "gemini-2.5-flash"


def test_extract_gemini_suggested_model_from_404_message() -> None:
    message = (
        "This model models/gemini-2.5-flash is no longer available to new users. "
        "Please update your code to use models/gemini-3.5-flash-lite for the latest features."
    )
    suggested = HttpLLMClient._extract_gemini_suggested_model(message, "gemini-2.5-flash")
    assert suggested == "gemini-3.5-flash-lite"
