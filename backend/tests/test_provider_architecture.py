"""Phase 1 tests for demo/live provider selection and adapter compatibility."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.database.base import Base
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
