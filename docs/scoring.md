# Outmate.ai Deterministic ICP Scoring & Signal Normalization (`v1.0`)

All numeric scores are calculated purely in Python inside [scoring_service.py](file:///d:/projects/outmate/backend/app/services/scoring_service.py). LLMs never decide numeric scores or generate score explanations without underlying evidence references.

## Configurable Weights (`ScoringConfig`)

| Factor | Weight (Max Points) | Config Key |
|---|---:|---|
| Employee-range fit | 30.0 | `employee_range` |
| Geography fit | 25.0 | `geography` |
| Industry fit | 25.0 | `industry` |
| Relevant signal fit | 20.0 | `signal` |
| **Total** | **100.0** | `formula_version = "v1.0"` |

---

## Factor Rules & Missing / Conflicting / Stale Handling

1. **Employee-Range Fit (0–30 pts):**
   - Full points (`30.0`) when observed `[employee_min, employee_max]` falls inside target bounds.
   - Partial overlap (`65%` = `19.5`) when ranges intersect.
   - Outside range (`15%` = `4.5`) when known but outside target bounds.
   - **Missing (`employee_min/max is None`):** `0.0` points (`status = "missing"`). Unknown headcount is never rewarded.
   - **Conflicting observations:** `40%` (`12.0` points, `status = "conflicting"`) when sources disagree.
   - **Stale evidence (>180 days):** `80%` multiplier (`24.0` points for a match, `status = "stale_match"`).

2. **Geography Fit (0–25 pts):**
   - Exact country match: `25.0` points (`80%` = `20.0` if all location evidence is stale).
   - Mismatch or missing country: `0.0` points.

3. **Industry Fit (0–25 pts):**
   - Exact industry match: `25.0` points.
   - Adjacent `business_model == "B2B SaaS"` when targeting B2B SaaS: `60%` (`15.0` points).
   - Mismatch or missing industry: `0.0` points.

4. **Relevant Signal Fit (0–20 pts):**
   - **No signals observed:** `0.0` points (`status = "missing"`).
   - Each signal's effective weight is: `strength × source_reliability × freshness_weight`, where `freshness_weight` is `1.0` (≤30d), `0.75` (31–90d), `0.50` (91–180d), or `0.25` (>180d).
   - Positive signals add effective weight; negative signals subtract; ambiguous signals contribute `0.0` directional shift.
   - Normalized around `0.50` neutral baseline: `clamp(0.0, 1.0, 0.50 + (pos_sum - neg_sum) * 0.45) × 20.0`.

## Reproducibility

Passing the same `Company`, `Signal` list, `Evidence` list, `ResearchPlanFilters`, and `ScoringConfig` to `calculate_icp_score(...)` always produces the exact same `total_score`, `factors`, and `evidence_refs`. Every persisted `Score` row records `formula_version`, `weights_json`, `factor_breakdown_json`, `evidence_refs_json`, and `generated_at`.
