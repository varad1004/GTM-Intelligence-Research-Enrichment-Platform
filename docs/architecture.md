# Outmate.ai System Architecture

## Overview

Outmate.ai separates **natural-language planning**, **bounded tool execution**, **evidence normalization**, **deterministic scoring**, and **asynchronous enrichment** into distinct layers:

1. **Frontend (`frontend/`):** React 19 + TypeScript + Vite analytical workspace. Communicates with FastAPI over REST/JSON and downloads CSV exports.
2. **API Layer (`backend/app/api/routes/`):** FastAPI routers with Pydantic v2 validation and a unified `{error: {code, category, message, details}}` exception handler.
3. **AI Planner (`backend/app/ai/planner.py`, `llm_client.py`):** Converts natural-language prompts into `StrictResearchPlan` (`extra="forbid"`). Supports optional OpenAI/Gemini HTTP clients with deterministic demo fallback when no API key is configured.
4. **Bounded Tool Registry & Executor (`backend/app/tools/`):** `PlanExecutor` and `ToolRegistry` enforce an explicit 4-operation allowlist (`account_search`, `person_discovery`, `evidence_fetch`, `enrichment`) and `max_operations` limit. `DemoDataAdapter` implements `DataProviderAdapter` cleanly so a live provider can be swapped in without changing orchestration.
5. **Normalization & Grounded Synthesis (`backend/app/services/normalization_service.py`, `app/ai/synthesis.py`):** Preserves conflicting observations, flags stale (>180d) and missing/insufficient evidence, and synthesizes claims citing exact `evd_*` IDs.
6. **Deterministic Scoring (`backend/app/services/scoring_service.py`):** Single-location `ScoringConfig` (`v1.0`, weights summing to `100.0`), clamping scores to `[0, 100]`, awarding `0` for missing inputs.
7. **Async Enrichment (`backend/app/services/enrichment_service.py`):** Cost preview -> explicit confirmation -> background execution with per-company `EnrichmentUnit` state so failed units retry independently without rerunning completed units.

## Key Tradeoffs & Known Limitations
- **In-process background tasks:** Phase 7 uses FastAPI `BackgroundTasks` backed by SQLite/PostgreSQL unit rows. This avoids premature Redis/Celery complexity for a single-instance deployment, though multi-worker production scaling would swap `BackgroundTasks` for a durable worker queue.
- **Regex + schema safety guard:** Deterministic regex rules catch SQL/code/shell/URL injection before any LLM call, while `StrictResearchPlan` and `PlanExecutor` enforce allowlists regardless of planner output.
