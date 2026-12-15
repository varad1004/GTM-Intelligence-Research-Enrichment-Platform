# Outmate Project Presentation Guide

## 1) What is this project?

Outmate is an evidence-backed B2B GTM research and enrichment workspace.

In simple words:
- A user gives a plain English research request.
- The system understands the request and converts it into a structured plan.
- The system runs safe, bounded operations to find matching companies and decision makers.
- The system shows evidence for claims and computes deterministic ICP scores.
- The system can run asynchronous enrichment jobs in the background.

This is not only a chat UI. It is an orchestrated workflow system with planning, execution, evidence, scoring, and job tracking.

---

## 2) Problem statement

### Real-world problem
GTM and sales teams face these issues:
- Research is manual and slow.
- Different team members produce inconsistent outputs.
- Most tools show results but not traceable reasons.
- It is hard to verify data quality (stale, conflicting, missing fields).
- Long-running enrichment tasks block users or fail as all-or-nothing jobs.

### Why this matters
Poor research quality leads to:
- Bad targeting.
- Wasted outreach effort.
- Low conversion.
- No confidence in decisions.

---

## 3) Goal of this project

Build a reliable workflow where:
- Natural language requests become structured plans.
- Only safe allowlisted operations can execute.
- Every output can be traced to evidence.
- ICP scoring is deterministic and explainable.
- Enrichment can run asynchronously with safe retries.

---

## 4) High-level solution

Outmate solves the problem with a layered architecture:

1. Frontend workspace (React + TypeScript)
- Submit research requests.
- View recent runs and run status.
- Inspect results, evidence, and score details.
- Trigger and monitor enrichment.
- Export results to CSV.

2. API layer (FastAPI)
- Validates input and output contracts.
- Exposes research, entity, enrichment, export, and health routes.
- Returns structured error envelopes.

3. AI planner layer
- Converts user prompt into a strict structured research plan.
- Supports Gemini/OpenAI for plan generation.
- Enforces policy constraints and strict schema validation.

4. Bounded execution layer
- Executes only explicit allowlisted operations:
  - account_search
  - person_discovery
  - evidence_fetch
  - enrichment
- Records step-by-step job execution status.

5. Data and normalization layer
- Normalizes provider outputs.
- Preserves conflicting observations.
- Flags stale and insufficient evidence.

6. Deterministic scoring layer
- Computes ICP score using fixed weighted formula.
- Produces factor-level rationale for explainability.

7. Async enrichment layer
- Uses preview and confirmation before spend.
- Runs per-company units in background with retry support.

---

## 5) End-to-end flow (what happens after prompt submit)

Example prompt:
Find B2B SaaS companies in India with 100-1000 employees and identify their CEOs or founders.

Flow:
1. User submits prompt and max company count.
2. Planner builds a strict plan:
- objective
- filters (geography, industry, employee range)
- person roles
- required evidence
- operations
3. Executor runs plan operations step-by-step.
4. Adapter returns normalized company/person/evidence outputs.
5. Normalization persists entities and preserves evidence quality states.
6. Scoring computes deterministic ICP score with factor breakdown.
7. API returns job, steps, result count, and details.
8. User inspects results and optionally runs enrichment.
9. User exports CSV.

---

## 6) Evidence model explained (very important)

Evidence is the trust layer.

Each company claim should be backed by evidence records with:
- claim field
- observed value
- source URL or source identifier
- retrieval time
- confidence
- status

Evidence status can be:
- verified
- stale
- conflicting
- insufficient

Why this is useful:
- Team can see exactly why a company is considered a fit.
- Team can detect low-quality data before acting.
- Conflicts are preserved, not hidden.

---

## 7) ICP score explained

ICP score is deterministic, not random.

Current formula version uses fixed weighted factors:
- Employee range fit: 30
- Geography fit: 25
- Industry fit: 25
- Signal fit: 20
- Total: 100

Why deterministic is better:
- Same inputs always give same score.
- Easy to compare runs over time.
- Easy to explain ranking to stakeholders.

---

## 8) What is "Inspect" in the product?

Inspect is where you explain trust and transparency.

Inspect shows:
- Structured plan generated for this job.
- Execution steps and statuses.
- Evidence details and quality indicators.
- Score factor breakdown.
- Missing claims and conflicts.

Use this line when presenting:
Inspect turns AI output into an auditable decision trail.

---

## 9) What is a job ID (example: res_79785ed740a5)?

A research job ID is the unique run identifier.

What it represents:
- One user request lifecycle from prompt to results.
- Stored status, steps, errors, result IDs, timestamps.
- Reproducible reference for debugging and audits.

Use this line when presenting:
Job ID is like a transaction ID for research workflows.

---

## 10) Asynchronous enrichment explained

### What it is
Asynchronous enrichment is background data enhancement run after initial research.

### What it shows in UI
- Estimated usage preview.
- Explicit confirmation step.
- Unit-level progress per company.
- Completed and failed unit counts.
- Retry failed units without rerunning successful ones.

### Why it was added
- Long operations should not block the interface.
- Partial failure should be recoverable.
- Cost and usage should be controlled and visible.

Use this line when presenting:
Async enrichment changes enrichment from fragile all-or-nothing to reliable unit-level recovery.

---

## 11) Current project status and realism

Current project status:
- Phases 0-9 complete.
- Full-stack app with research, scoring, evidence, enrichment, CSV export.
- 49+ automated tests.
- Evaluation harness included.

Current data mode:
- Built-in seeded corpus available for deterministic demo and testing.
- Seeded counts in local environment:
  - 20 companies
  - 34 people
  - 73 evidence records
  - 26 signals

Important nuance for interviews:
- Planning can use live LLM (Gemini/OpenAI).
- Retrieval currently uses adapter-backed data source (demo corpus unless live adapter is plugged in).

---

## 12) Is this production-level?

Best honest answer:
This is a production-style architecture and a strong pre-production system.

What is production-ready in design:
- Planner/executor separation.
- Safety guardrails and allowlists.
- Evidence-grounded model.
- Deterministic scoring.
- Async enrichment job structure.
- Good automated test coverage.

What is still needed for full production:
- Live provider adapters at scale.
- Durable distributed worker queue.
- Auth, RBAC, and multi-tenant controls.
- Full observability, SLOs, and incident readiness.
- Compliance and deployment hardening.

---

## 13) Why this project is strong for resume

It demonstrates:
- AI orchestration beyond prompt-response demos.
- System design and clean architecture.
- Data modeling for provenance and trust.
- Production thinking: retries, idempotency, async jobs, bounded execution.
- Measurable quality via tests and eval harness.

---

## 14) Resume-ready bullet points

Use or adapt these:

- Built an evidence-backed B2B GTM research workspace using React, FastAPI, SQLAlchemy, and Pydantic with strict API contracts and structured error handling.
- Designed a planner-executor architecture that converts natural language prompts into strict allowlisted operations, preventing unsafe execution.
- Implemented deterministic ICP scoring with weighted factors, factor-level rationale, and reproducible score outputs.
- Developed evidence normalization and provenance tracking to preserve stale, conflicting, and insufficient claims for auditability.
- Built asynchronous enrichment with preview-confirm-run workflow and unit-level retries for resilient long-running operations.
- Added CSV export, evaluation harness, and 49+ automated tests to validate reliability and adversarial behavior.

---

## 15) 5-minute presentation script (simple words)

1. Problem
Sales research is slow, inconsistent, and hard to trust.

2. Goal
I wanted a workflow that is fast, safe, and explainable.

3. What I built
A full-stack workspace that takes plain-English requests, creates a strict plan, executes bounded operations, and returns evidence-backed results with deterministic ICP scoring.

4. Why it is different
It is not a black-box chatbot. Every result can be inspected with plan details, execution steps, evidence quality, and score breakdown.

5. Reliability features
It supports asynchronous enrichment with confirmation and per-unit retries, so failures are recoverable and do not block users.

6. Current status
The architecture is production-style and tested. Data retrieval currently runs through a demo adapter and is ready to be extended with live provider adapters.

7. Impact
This design improves trust, repeatability, and operational usability of GTM research workflows.

---

## 16) Q and A cheat sheet

Q: Is this just database retrieval?
A: No. LLM is used to understand prompt and build strict plan. Execution then runs bounded operations against adapter-backed data source.

Q: Why not let LLM do everything?
A: For trust and safety. Planning can be LLM-driven, but execution and scoring stay deterministic and auditable.

Q: Why evidence and score breakdown?
A: To make decisions explainable and defensible for real GTM operations.

Q: Why async enrichment?
A: To handle long-running jobs with better UX and safe retries.

Q: Is this production?
A: Production-style architecture and pre-production implementation. Live provider integration and infra hardening are next.

---

## 17) Suggested next milestone plan

1. Add one live provider adapter behind existing DataProviderAdapter interface.
2. Add provider-specific normalization and confidence tuning.
3. Add queue-based workers for enrichment and retries.
4. Add auth/RBAC and tenant scoping.
5. Add observability dashboards and SLO monitoring.

---

## 18) One-line summary

Outmate is an AI-orchestrated, evidence-grounded GTM research system that combines natural-language planning with safe deterministic execution, explainable scoring, and resilient asynchronous enrichment.
