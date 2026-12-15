"""Mocked Tavily API integration tests; no real API credits are consumed."""

import httpx
import json
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.ai.llm_client import BaseLLMClient
from app.core.config import Settings, get_settings
from app.database.session import build_engine, get_db, init_db
from app.main import create_app
from app.tools.base import (
    AccountSearchInput,
    EvidenceFetchInput,
    PersonDiscoveryInput,
    ToolExecutionError,
    TransientToolError,
)
from app.tools.tavily_adapter import TavilyLiveAdapter
from app.tools.tavily_client import TavilySearchClient
from app.services import research_first_pass as research_service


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


def test_live_research_route_executes_tavily_without_demo_fallback(monkeypatch, tmp_path) -> None:
    """Exercise the complete research path with a mocked Tavily API, not demo records."""
    plan = {
        "objective": "Find B2B SaaS companies in India",
        "filters": {"geography": ["India"], "industries": ["B2B SaaS"]},
        "target_company_count": 2,
        "person_roles": ["CEO"],
        "required_evidence": ["company_identity", "employee_range", "industry", "location"],
        "operations": ["account_search", "person_discovery", "evidence_fetch"],
        "status": "ready",
        "clarification_questions": [],
    }

    class PlannerClient(BaseLLMClient):
        def generate_plan_json(self, *, prompt, max_companies, allowed_operations):
            return json.dumps(plan)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url == "https://api.tavily.com/search"
        assert request.headers["authorization"] == "Bearer tavily-test-key"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Northstar Systems | Official Company",
                        "url": "https://northstar.example/about",
                        "content": (
                            "Northstar Systems is a B2B SaaS company in India with 200-500 employees. "
                            "Aarav Mehta is the CEO."
                        ),
                        "score": 0.88,
                    }
                ]
            },
        )

    engine = build_engine(f"sqlite:///{tmp_path / 'live_research.db'}")
    init_db(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    settings = Settings(
        app_env="test",
        demo_mode=False,
        data_provider="demo",
        llm_provider="gemini",
        llm_api_key="gemini-test-key",
        tavily_api_key="tavily-test-key",
        max_candidate_companies=5,
    )
    monkeypatch.setattr(research_service, "get_llm_client", lambda _: PlannerClient())
    monkeypatch.setattr(
        research_service,
        "get_data_provider",
        lambda db, effective: TavilyLiveAdapter(
            effective,
            http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        ),
    )

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings

    def override_get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    response = client.post(
        "/api/research",
        json={
            "prompt": "Find B2B SaaS companies in India with 100-1000 employees",
            "max_companies": 2,
            "data_provider": "live",
        },
    )

    assert response.status_code == 201
    job = response.json()
    assert job["is_demo"] is False
    assert job["status"] == "completed"
    assert calls == 2  # One account search and one leadership search.
    results = client.get(f"/api/research/{job['id']}/results?page=1&page_size=5").json()
    assert len(results["items"]) == 1
    item = results["items"][0]
    assert item["is_demo"] is False
    assert item["name"] == "Northstar Systems"
    assert item["relevant_contact"].startswith("Aarav Mehta")
    evidence = client.get(f"/api/entities/{item['id']}/evidence").json()
    assert evidence["is_demo"] is False
    assert all(record["source_url_or_id"].startswith("https://northstar.example/") for record in evidence["evidence"])
    assert all(record["status"] != "verified" for record in evidence["evidence"])
    assert all(record["source_name"] for record in evidence["evidence"])
    assert all(record["retrieved_at"] for record in evidence["evidence"])
    assert any("B2B SaaS company" in record["supporting_excerpt"] for record in evidence["evidence"] if record["supporting_excerpt"])
    assert evidence["claim_coverage"]["company_identity"] == "observed"

    engine.dispose()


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
