"""Mocked Tavily API integration tests; no real API credits are consumed."""

import httpx
import json
import pytest

from app.core.config import Settings
from app.tools.base import (
    AccountSearchInput,
    EvidenceFetchInput,
    PersonDiscoveryInput,
    ToolExecutionError,
    TransientToolError,
)
from app.tools.tavily_adapter import TavilyLiveAdapter
from app.tools.tavily_client import TavilySearchClient


def test_successful_search_normalizes_company_and_source() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer tvly-test-key"
        assert request.url == "https://api.tavily.com/search"
        return httpx.Response(
            200,
            json={
                "query": "India B2B SaaS official company profile",
                "results": [
                    {
                        "title": "Example SaaS | Official Company",
                        "url": "https://example.com/company",
                        "content": "Example SaaS operates in India.",
                        "score": 0.91,
                    }
                ],
                "usage": {"credits": 1},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(
        data_provider="live",
        tavily_api_key="tvly-test-key",
        tavily_max_results=5,
    )
    adapter = TavilyLiveAdapter(settings, http_client=client)

    output = adapter.account_search(
        AccountSearchInput(
            geography=["India"],
            industries=["B2B SaaS"],
            limit=5,
        )
    )

    assert output.is_demo is False
    assert len(output.companies) == 1
    company = output.companies[0]
    assert company.name == "Example SaaS"
    assert company.domain == "example.com"
    assert company.employee_range_label == "Not available"

    evidence = adapter.evidence_fetch(
        EvidenceFetchInput(
            company_ids=[company.id],
            required_fields=["company_identity", "employee_range", "location"],
        )
    )
    assert evidence.total_evidence == 2
    ev = evidence.evidence_by_company[company.id][0]
    assert ev.source_url_or_id == "https://example.com/company"
    assert ev.is_demo is False
    assert "employee_range" in evidence.missing_fields_by_company[company.id]


def test_missing_api_key_is_reported_without_network() -> None:
    adapter = TavilyLiveAdapter(Settings(data_provider="live", tavily_api_key=""))
    with pytest.raises(ToolExecutionError) as exc:
        adapter.account_search(AccountSearchInput(limit=5))
    assert exc.value.category == "missing_tavily_api_key"


def test_invalid_api_key_is_not_retried() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "Unauthorized"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tavily = TavilySearchClient("bad-key", max_retries=2, http_client=client, sleep=lambda _: None)

    with pytest.raises(ToolExecutionError) as exc:
        tavily.search("test")
    assert exc.value.category == "invalid_tavily_api_key"


def test_rate_limit_is_reported_as_transient_after_retries() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, json={"error": "rate limit"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tavily = TavilySearchClient("tvly-test", max_retries=1, http_client=client, sleep=lambda _: None)

    with pytest.raises(TransientToolError) as exc:
        tavily.search("test")
    assert exc.value.category == "rate_limit"
    assert calls == 2


def test_timeout_is_transient_and_bounded() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.TimeoutException("timed out")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tavily = TavilySearchClient("tvly-test", max_retries=1, http_client=client, sleep=lambda _: None)

    with pytest.raises(TransientToolError) as exc:
        tavily.search("test")
    assert exc.value.category == "timeout"
    assert calls == 2


def test_empty_search_results_are_preserved() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"query": "no matches", "results": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(data_provider="live", tavily_api_key="tvly-test")
    adapter = TavilyLiveAdapter(settings, http_client=client)

    output = adapter.account_search(AccountSearchInput(limit=5))
    assert output.companies == []
    assert output.total_matched == 0


def test_duplicate_search_is_served_from_adapter_cache() -> None:
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"results": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(data_provider="live", tavily_api_key="tvly-test")
    adapter = TavilyLiveAdapter(settings, http_client=client)
    params = AccountSearchInput(geography=["India"], limit=5)

    adapter.account_search(params)
    adapter.account_search(params)
    assert calls == 1


def test_search_budget_is_enforced() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(
        data_provider="live",
        tavily_api_key="tvly-test",
        tavily_max_searches_per_job=1,
    )
    adapter = TavilyLiveAdapter(settings, http_client=client)

    adapter.account_search(AccountSearchInput(geography=["India"], limit=5))
    with pytest.raises(ToolExecutionError) as exc:
        adapter.account_search(AccountSearchInput(geography=["USA"], limit=5))
    assert exc.value.category == "search_budget_exceeded"


def test_person_discovery_extracts_only_explicit_role_matches() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Example SaaS leadership",
                        "url": "https://example.com/leadership",
                        "content": "Asha Rao is the CEO of Example SaaS. Example SaaS also employs 250 people.",
                        "score": 0.88,
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(data_provider="live", tavily_api_key="tvly-test")
    adapter = TavilyLiveAdapter(settings, http_client=client)

    search = adapter.account_search(AccountSearchInput(company_names=["Example SaaS"], limit=5))
    company_id = search.companies[0].id
    people = adapter.person_discovery(
        PersonDiscoveryInput(company_ids=[company_id], target_roles=["CEO", "Founder"])
    )

    assert people.total_people == 1
    person = people.people_by_company[company_id][0]
    assert person.full_name == "Asha Rao"
    assert person.role_title == "CEO"
    assert person.is_demo is False


def test_person_discovery_does_not_invent_people_from_generic_results() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Example SaaS overview",
                        "url": "https://example.com/overview",
                        "content": "Example SaaS is a software company based in India.",
                        "score": 0.70,
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(data_provider="live", tavily_api_key="tvly-test")
    adapter = TavilyLiveAdapter(settings, http_client=client)
    search = adapter.account_search(AccountSearchInput(company_names=["Example SaaS"], limit=5))

    people = adapter.person_discovery(
        PersonDiscoveryInput(company_ids=[search.companies[0].id], target_roles=["CEO"])
    )
    assert people.total_people == 0


def test_evidence_fetch_extracts_supported_employee_range_and_flags_gaps() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Example SaaS company profile",
                        "url": "https://example.com/profile",
                        "content": "Example SaaS is a B2B SaaS company based in India with 100-1000 employees.",
                        "score": 0.85,
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(data_provider="live", tavily_api_key="tvly-test")
    adapter = TavilyLiveAdapter(settings, http_client=client)
    search = adapter.account_search(AccountSearchInput(company_names=["Example SaaS"], limit=5))
    company_id = search.companies[0].id

    evidence = adapter.evidence_fetch(
        EvidenceFetchInput(
            company_ids=[company_id],
            required_fields=["employee_range", "industry", "location", "decision_maker"],
        )
    )

    fields = {item.claim_field for item in evidence.evidence_by_company[company_id]}
    assert "employee_range" in fields
    assert "industry" in fields
    assert "location" in fields
    assert "decision_maker" in evidence.missing_fields_by_company[company_id]


def test_account_search_builds_dynamic_bounded_query() -> None:
    received: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(json.loads(request.content)["query"])
        return httpx.Response(200, json={"results": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(data_provider="live", tavily_api_key="tvly-test")
    adapter = TavilyLiveAdapter(settings, http_client=client)

    adapter.account_search(
        AccountSearchInput(
            geography=["India"],
            industries=["B2B SaaS"],
            employee_min=100,
            employee_max=1000,
            limit=7,
        )
    )

    assert received == ["India B2B SaaS 100-1000 employees official company profile"]
