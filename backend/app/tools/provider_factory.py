"""Provider selection for demo and live research adapters."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.tools.base import DataProviderAdapter
from app.tools.demo_adapter import DemoDataAdapter
from app.tools.tavily_adapter import TavilyLiveAdapter


def get_data_provider(db: Session, settings: Settings) -> DataProviderAdapter:
    """Return the configured provider without silently falling back to demo data."""
    provider = settings.normalized_data_provider
    if provider == "demo":
        return DemoDataAdapter(db)
    if provider == "live":
        return TavilyLiveAdapter(settings)
    raise ValueError("DATA_PROVIDER must be 'demo' or 'live'.")


def get_enrichment_adapter(db: Session, settings: Settings) -> DataProviderAdapter:
    """Select the enrichment adapter with the same provider rules as research."""
    return get_data_provider(db, settings)
