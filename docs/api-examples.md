# Outmate.ai API Reference & Examples

Interactive OpenAPI/Swagger documentation is served by FastAPI at `/docs` (and ReDoc at `/redoc`).

## Error Response Convention

All `4xx` and `5xx` responses return a consistent JSON envelope without stack traces or secrets:

```json
{
  "error": {
    "code": "resource_not_found",
    "category": "not_found",
    "message": "ResearchJob 'res_missing' was not found.",
    "details": {
      "resource": "ResearchJob",
      "id": "res_missing"
    }
  }
}
```

---

## Endpoints

### 1. Health Check
`GET /api/health`

```bash
curl http://127.0.0.1:8000/api/health
```

### 2. Submit Research Request
`POST /api/research`

```bash
curl -X POST http://127.0.0.1:8000/api/research \
  -H "Content-Type: application/json" \
  -d '{
    "prompt": "Find B2B SaaS companies in India with 100-1000 employees and identify their CEOs or founders.",
    "max_companies": 15
  }'
```

### 3. List Recent Research Jobs
`GET /api/research?page=1&page_size=10`

### 4. Get Research Job Status & Structured Plan
`GET /api/research/{research_id}`

### 5. Get Paginated, Filterable Research Results
`GET /api/research/{research_id}/results?page=1&page_size=5&sort_by=score&sort_order=desc`

Supports query parameters: `page`, `page_size`, `search`, `country`, `industry`, `evidence_status`, `sort_by` (`score` | `name` | `evidence_count`), `sort_order` (`asc` | `desc`).

### 6. Inspect Entity Evidence & Provenance
`GET /api/entities/{entity_id}/evidence`

Example: `GET /api/entities/cmp_demo_003/evidence` (shows preserved conflicting employee-range observations).

### 7. Inspect Deterministic ICP Score Rationale
`GET /api/entities/{entity_id}/score`

Example: `GET /api/entities/cmp_demo_001/score`

### 8. Validate & Preview Enrichment Job
`POST /api/enrichments`

```bash
curl -X POST http://127.0.0.1:8000/api/enrichments \
  -H "Content-Type: application/json" \
  -d '{
    "operation_name": "find_decision_maker",
    "company_ids": ["cmp_demo_001", "cmp_demo_008"]
  }'
```

Allowed `operation_name` values: `find_decision_maker`, `verify_company_profile`.

### 9. Start or Retry Enrichment Asynchronously
`POST /api/enrichments/{enrichment_id}/run`

```bash
curl -X POST http://127.0.0.1:8000/api/enrichments/enr_example/run \
  -H "Content-Type: application/json" \
  -d '{"confirmed": true, "retry_failed_only": false}'
```

### 10. Poll Enrichment Progress & Per-Row Units
`GET /api/enrichments/{enrichment_id}`

### 11. Export Research Results as CSV
`GET /api/export/{research_id}.csv`
