"""Phase 1 tests for demo/live provider selection and adapter compatibility."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.ai.llm_client import HttpLLMClient, get_llm_client
from app.database.base import Base
from app.models import Company
from app.tools.base import AccountSearchInput
from app.tools.demo_adapter import DemoDataAdapter
from app.tools.provider_factory import get_data_provider
from app.tools.tavily_adapter import TavilyLiveAdapter


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    yield session
    session.close()
    engine.dispose()


def test_demo_provider_is_selected_without_tavily_key(db) -> None:
    settings = Settings(data_provider="demo", tavily_api_key="")
    adapter = get_data_provider(db, settings)

    assert isinstance(adapter, DemoDataAdapter)
    assert adapter.is_demo is True
    assert adapter.adapter_name == "demo_corpus_adapter"


def test_live_provider_is_selected_without_silent_demo_fallback(db) -> None:
    settings = Settings(data_provider="live", tavily_api_key="")
    adapter = get_data_provider(db, settings)

    assert isinstance(adapter, TavilyLiveAdapter)
    assert adapter.is_demo is False


def test_live_provider_key_is_checked_before_search(db) -> None:
    settings = Settings(data_provider="live", tavily_api_key="")
    adapter = get_data_provider(db, settings)

    with pytest.raises(Exception) as exc:
        adapter.account_search(AccountSearchInput(limit=5))

    assert getattr(exc.value, "category", None) == "missing_tavily_api_key"


def test_live_adapter_has_live_origin_and_shared_interface(db) -> None:
    settings = Settings(data_provider="live", tavily_api_key="tvly-test-only")
    adapter = get_data_provider(db, settings)

    assert isinstance(adapter, TavilyLiveAdapter)
    assert adapter.is_demo is False
    assert adapter.adapter_name == "tavily_live_provider"


def test_demo_and_live_adapters_implement_the_shared_interface(db) -> None:
    demo = get_data_provider(db, Settings(data_provider="demo"))
    live = get_data_provider(db, Settings(data_provider="live", tavily_api_key="tvly-test-only"))

    assert hasattr(demo, "account_search")
    assert hasattr(demo, "person_discovery")
    assert hasattr(demo, "evidence_fetch")
    assert hasattr(demo, "run_enrichment")
    assert hasattr(live, "account_search")
    assert hasattr(live, "person_discovery")
    assert hasattr(live, "evidence_fetch")
    assert hasattr(live, "run_enrichment")


def test_gemini_selection_is_independent_of_demo_or_live_research_provider() -> None:
    clients = [
        get_llm_client(
            Settings(
                demo_mode=False,
                data_provider=provider,
                llm_provider="gemini",
                llm_api_key="gemini-test-key",
            )
        )
        for provider in ("demo", "live")
    ]

    assert all(isinstance(client, HttpLLMClient) for client in clients)
    assert [client.provider for client in clients] == ["gemini", "gemini"]


def test_demo_provider_excludes_live_company_rows(db) -> None:
    db.add_all(
        [
            Company(
                id="cmp_demo_boundary",
                name="Demo Boundary Company",
                country="India",
                industry="B2B SaaS",
                is_demo=True,
                data_origin="demo",
            ),
            Company(
                id="cmp_live_boundary",
                name="Live Boundary Company",
                country="India",
                industry="B2B SaaS",
                is_demo=False,
                data_origin="tavily_live",
            ),
        ]
    )
    db.flush()

    output = DemoDataAdapter(db).account_search(
        AccountSearchInput(geography=["India"], industries=["B2B SaaS"], limit=5)
    )

    assert [company.id for company in output.companies] == ["cmp_demo_boundary"]
