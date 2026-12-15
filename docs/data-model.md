# Outmate.ai Data Model & Provenance Architecture

## Design Principles

1. **Observed facts vs. derived values:** Raw company attributes (`companies`) and source observations (`evidence`) are stored separately from GTM intent signals (`signals`) and calculated ICP-fit scores (`scores`).
2. **Explicit demo provenance:** Every seeded entity carries `is_demo=True`, `data_origin="demo"`, and `demo://` source identifiers so fictional demo fixtures are never confused with live web-retrieved records.
3. **Conflict & staleness preservation:** Multiple observations for the same `(company_id, claim_field)` are kept side-by-side in `evidence` (linked by `conflict_group` when contradictory) rather than silently overwriting earlier values. Missing evidence is recorded explicitly (`status="insufficient"`).
4. **PostgreSQL & SQLite portability:** Models use standard SQLAlchemy 2.0 types (`String`, `Integer`, `Float`, `Boolean`, `DateTime(timezone=True)`, `JSON`, `Text`). `normalize_database_url` converts `postgres://` or `postgresql://` URLs to `postgresql+psycopg://` automatically.

---

## Entity-Relationship Overview

```text
ResearchJob (1) ──< (N) ResearchStep
ResearchJob (1) ──< (N) Score

Company (1) ──< (N) Person
Company (1) ──< (N) Evidence >── (0..1) Person
Company (1) ──< (N) Signal   >── (0..1) Evidence
Company (1) ──< (N) Score
Company (1) ──< (N) EnrichmentUnit >── (1) EnrichmentJob
```

---

## Tables

| Table | Model | Purpose | Key Indexes / Constraints |
|---|---|---|---|
| `companies` | `Company` | Normalized B2B account attributes (`name`, `domain`, `country`, `industry`, `employee_min`/`max`, `is_demo`) | PK `id`; unique `domain`; indexes on `name`, `country`, `industry`, `is_demo` |
| `people` | `Person` | Decision-makers and contacts linked to a company | PK `id`; FK `company_id -> companies.id` (`CASCADE`); index on `role_category` |
| `evidence` | `Evidence` | Traceable source observation for a specific claim (`claim_field`, `observed_value`, `source_url_or_id`, `retrieved_at`, `status`, `confidence`) | PK `id`; FK `company_id`, `person_id`; composite index `(company_id, claim_field)` |
| `signals` | `Signal` | Positive, negative, or ambiguous GTM signals with `strength`, `freshness_days`, and `source_reliability` | PK `id`; FK `company_id`, `evidence_id`; indexes on `signal_type`, `polarity` |
| `scores` | `Score` | Deterministic ICP score (`total_score`, `formula_version`, `factor_breakdown_json`, `weights_json`, `evidence_refs_json`) | PK `id`; FK `company_id`, `research_job_id` |
| `research_jobs` | `ResearchJob` | Persistent natural-language research request, validated plan JSON, job status, and usage units | PK `id`; indexes on `status`, `idempotency_key` |
| `research_steps` | `ResearchStep` | Step-by-step tool execution audit (`operation_name`, `status`, `attempt_count`, timestamps, errors) | PK `id`; FK `research_job_id`; index on `status` |
| `enrichment_jobs` | `EnrichmentJob` | Async batch enrichment job with cost preview, confirmation flag, and progress counters | PK `id`; FK `research_job_id`; indexes on `status`, `idempotency_key` |
| `enrichment_units` | `EnrichmentUnit` | Per-company enrichment cell status enabling safe retries without rerunning completed units | PK `id`; FKs `enrichment_job_id`, `company_id`; unique `(enrichment_job_id, company_id)` |

---

## Deterministic Demo Corpus Summary

Running `python -m app.database.seed` creates tables (if missing) and idempotently upserts:

- **20 demo companies** (`cmp_demo_001` – `cmp_demo_020`), including India B2B SaaS mid-market matches, out-of-range size examples, US/UK/Singapore/Germany contrast examples, multi-source corroborated headcount (`cmp_demo_015`), missing headcount (`cmp_demo_007`), conflicting headcount (`cmp_demo_003`), and stale evidence (`cmp_demo_004`).
- **34 demo people** (`per_demo_001` – `per_demo_034`) across C-Suite, Founder, and VP roles, intentionally leaving selected companies (`cmp_demo_007`, `cmp_demo_008`, `cmp_demo_010`, `cmp_demo_017`) without a CEO for enrichment workflows.
- **73 demo evidence records** (`evd_demo_001` – `evd_demo_073`) spanning `verified`, `stale`, `conflicting`, and `insufficient` statuses.
- **26 demo signals** (`sig_demo_001` – `sig_demo_026`) covering `positive`, `negative`, and `ambiguous` polarities.
