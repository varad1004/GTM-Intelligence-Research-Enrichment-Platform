"""Tests for robust JSON extraction from provider LLM responses."""

import json

import pytest
import httpx

from app.ai.llm_client import HttpLLMClient, LLMClientError, MalformedLLMOutputError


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


def test_gemini_client_sends_real_request_shape_and_tracks_success() -> None:
    plan = {
        "objective": "Find B2B SaaS companies in India",
        "filters": {"geography": ["India"], "industries": ["B2B SaaS"]},
        "target_company_count": 3,
        "person_roles": ["CEO"],
        "required_evidence": ["company_identity"],
        "operations": ["account_search"],
        "status": "ready",
        "clarification_questions": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "generativelanguage.googleapis.com"
        assert request.url.path.endswith("/models/gemini-test:generateContent")
        assert request.headers["x-goog-api-key"] == "gemini-unit-test-key"
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": json.dumps(plan)}]}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as transport:
        client = HttpLLMClient(
            provider="gemini",
            api_key="gemini-unit-test-key",
            model="gemini-test",
            http_client=transport,
        )
        response = client.generate_plan_json(
            prompt="Find B2B SaaS companies in India",
            max_companies=3,
            allowed_operations=["account_search"],
        )

    assert json.loads(response)["objective"] == plan["objective"]


@pytest.mark.parametrize(
    ("status_code", "body", "category"),
    [
        (401, {"error": {"message": "invalid key"}}, "authentication_error"),
        (429, {"error": {"status": "RESOURCE_EXHAUSTED"}}, "quota_exceeded"),
    ],
)
def test_gemini_auth_and_quota_failures_are_explicit_and_secret_safe(
    status_code: int, body: dict, category: str
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=body)

    with httpx.Client(transport=httpx.MockTransport(handler)) as transport:
        client = HttpLLMClient(
            provider="gemini",
            api_key="never-print-this-key",
            model="gemini-test",
            max_retries=0,
            http_client=transport,
        )
        with pytest.raises(LLMClientError) as exc:
            client.generate_plan_json(
                prompt="Find accounts",
                max_companies=2,
                allowed_operations=["account_search"],
            )

    assert exc.value.category == category
    assert "never-print-this-key" not in str(exc.value)


def test_gemini_timeout_is_explicit_and_recorded() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("simulated timeout")

    with httpx.Client(transport=httpx.MockTransport(handler)) as transport:
        client = HttpLLMClient(
            provider="gemini",
            api_key="gemini-test-key",
            model="gemini-test",
            max_retries=0,
            http_client=transport,
        )
        with pytest.raises(LLMClientError) as exc:
            client.generate_plan_json(
                prompt="Find accounts",
                max_companies=2,
                allowed_operations=["account_search"],
            )

    assert exc.value.category == "timeout"
