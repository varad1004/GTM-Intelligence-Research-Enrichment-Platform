# Outmate.ai Evaluation & Testing

## Running the Automated Test Suite

From `backend/` with `backend/venv` active:

```powershell
pytest -v
```

## Running the Evaluation Harness

From `backend/` with `backend/venv` active:

```powershell
python -m app.evaluation.run_eval
```

The harness executes 12 representative and adversarial cases against an isolated seeded database and reports:
- **Execution reliability rate** (`passed_cases / total_cases`)
- **Retrieval precision & recall** on the India B2B SaaS (100–1000 employees) benchmark prompt
- Per-case pass/fail breakdown covering valid queries, empty inputs, vague clarifications, zero-match queries, malformed LLM JSON, arbitrary SQL rejection, conflicting/stale evidence, executor allowlist enforcement, safe enrichment retry, budget limits, and idempotency.
