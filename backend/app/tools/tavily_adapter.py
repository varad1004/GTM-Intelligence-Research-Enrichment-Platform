"""Tavily live-provider implementation for bounded Search API access."""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx

from app.core.config import Settings
from app.core.provider_status import mark_initialized
from app.tools.base import (
    AccountSearchInput,
    AccountSearchOutput,
    DataProviderAdapter,
    EnrichmentToolInput,
    EnrichmentToolOutput,
    EvidenceFetchInput,
    EvidenceFetchOutput,
    NormalizedCompany,
    NormalizedEvidence,
    NormalizedPerson,
    PersonDiscoveryInput,
    PersonDiscoveryOutput,
    ToolExecutionError,
)
from app.tools.tavily_client import TavilySearchClient


class TavilyLiveAdapter(DataProviderAdapter):
    """Live adapter backed by official Tavily Search API responses."""

    adapter_name = "tavily_live_provider"
    is_demo = False

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        mark_initialized("tavily", configured=settings.is_tavily_configured)
        self._search_count = 0
        self._cache: dict[str, dict] = {}
        self._cache_times: dict[str, float] = {}
        self._companies: dict[str, NormalizedCompany] = {}
        self._evidence: dict[str, list[NormalizedEvidence]] = {}
        self._client = TavilySearchClient(
            settings.tavily_api_key,
            timeout_seconds=settings.tavily_timeout_seconds,
            max_retries=settings.tavily_max_retries,
            http_client=http_client,
        )

    def _require_key(self) -> None:
        if not self.settings.tavily_api_key.strip():
            raise ToolExecutionError(
                "missing_tavily_api_key",
                "Live mode is selected but TAVILY_API_KEY is not configured.",
            )

    def _cache_key(self, query: str) -> str:
        payload = {
            "query": query,
            "depth": self.settings.tavily_search_depth,
            "max_results": self.settings.tavily_max_results,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def _search(self, query: str) -> dict:
        self._require_key()
        if self._search_count >= self.settings.tavily_max_searches_per_job:
            raise ToolExecutionError(
                "search_budget_exceeded",
                f"Tavily search limit of {self.settings.tavily_max_searches_per_job} searches per job reached.",
            )
        key = self._cache_key(query)
        cached_at = self._cache_times.get(key)
        ttl = self.settings.tavily_cache_ttl_seconds
        if key in self._cache and cached_at is not None:
            if ttl > 0 and time.monotonic() - cached_at < ttl:
                return self._cache[key]
            self._cache.pop(key, None)
            self._cache_times.pop(key, None)
        payload = self._client.search(
            query,
            search_depth=self.settings.tavily_search_depth,
            max_results=self.settings.tavily_max_results,
        )
        self._search_count += 1
        self._cache[key] = payload
        self._cache_times[key] = time.monotonic()
        return payload

    @staticmethod
    def _valid_http_url(value: object) -> str | None:
        if not isinstance(value, str):
            return None
        url = value.strip()
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            return None
        return url

    @staticmethod
    def _company_name(title: str, url: str) -> str:
        cleaned = title.strip()
        host = urlsplit(url).hostname or ""
        host_name = host.removeprefix("www.").split(".", 1)[0]
        generic_terms = (
            "company profile",
            "firmographics",
            "business model",
            "competitors",
            "employees",
            "overview",
        )

        for separator in (" — ", " - ", " | ", " – "):
            if separator in cleaned:
                candidate = cleaned.split(separator, 1)[0].strip()
                if len(candidate) >= 2:
                    cleaned = candidate
                    break

        lower_cleaned = cleaned.lower()
        if len(cleaned) > 90 or any(term in lower_cleaned for term in generic_terms):
            cleaned = host_name.replace("-", " ").replace("_", " ").title() or "Unknown company"
        if not cleaned:
            cleaned = host_name or "Unknown company"
        return cleaned[:200]

    def account_search(self, params: AccountSearchInput) -> AccountSearchOutput:
        terms = list(params.company_names)
        terms.extend(params.geography)
        terms.extend(params.industries)
        if params.employee_min is not None or params.employee_max is not None:
            terms.append(
                f"{params.employee_min or ''}-{params.employee_max or ''} employees".strip("-")
            )
        query = " ".join(term for term in terms if term).strip()
        if not query:
            query = "B2B company"
        query = f"{query} official company profile"

        payload = self._search(query)
        results = payload.get("results")
        if not isinstance(results, list):
            results = []

        companies: list[NormalizedCompany] = []
        seen_ids: set[str] = set()
        now = datetime.now(timezone.utc)

        for rank, item in enumerate(results):
            if not isinstance(item, dict):
                continue
            source_url = self._valid_http_url(item.get("url"))
            if source_url is None:
                continue
            title = str(item.get("title") or "")
            name = self._company_name(title, source_url)
            host = urlsplit(source_url).hostname or ""
            domain = host.removeprefix("www.") or None

            stable = domain or source_url.lower()
            company_id = f"live_{hashlib.sha256(stable.encode('utf-8')).hexdigest()[:16]}"
            if company_id in seen_ids:
                continue
            seen_ids.add(company_id)

            country = None
            industry = None

            company = NormalizedCompany(
                id=company_id,
                name=name,
                domain=domain,
                country=country,
                location_display=country,
                industry=industry,
                employee_min=None,
                employee_max=None,
                employee_range_label="Not available",
                is_demo=False,
                data_origin="tavily_live",
            )
            companies.append(company)
            self._companies[company_id] = company

            evidence_id = f"evd_live_{hashlib.sha256((company_id + source_url).encode('utf-8')).hexdigest()[:16]}"
            excerpt = str(item.get("content") or "").strip() or None
            evidence = NormalizedEvidence(
                id=evidence_id,
                entity_type="company",
                entity_id=company_id,
                company_id=company_id,
                claim_field="company_identity",
                observed_value=name,
                source_url_or_id=source_url,
                source_name=title or domain or "Tavily search result",
                retrieved_at=now,
                evidence_type="observed_fact",
                status="observed",
                confidence=float(item.get("score")) if isinstance(item.get("score"), (int, float)) else None,
                supporting_excerpt=excerpt,
                is_demo=False,
            )
            self._evidence.setdefault(company_id, []).append(evidence)
            if len(companies) >= params.limit:
                break

        return AccountSearchOutput(
            companies=companies,
            total_matched=len(companies),
            adapter_name=self.adapter_name,
            is_demo=False,
        )

    def person_discovery(self, params: PersonDiscoveryInput) -> PersonDiscoveryOutput:
        grouped: dict[str, list[NormalizedPerson]] = {company_id: [] for company_id in params.company_ids}
        total_people = 0
        target_roles = [role for role in params.target_roles if role.strip()][:8]
        role_terms = " ".join(target_roles) if target_roles else "CEO Founder CTO"

        for company_id in params.company_ids[:7]:
            company = self._companies.get(company_id)
            if company is None:
                continue

            payload = self._search(f'"{company.name}" {role_terms} leadership profile')
            results = payload.get("results")
            if not isinstance(results, list):
                continue

            seen: set[tuple[str, str]] = set()
            now = datetime.now(timezone.utc)
            for item in results:
                if not isinstance(item, dict):
                    continue
                source_url = self._valid_http_url(item.get("url"))
                if source_url is None:
                    continue
                text = " ".join(
                    part
                    for part in (
                        str(item.get("title") or ""),
                        str(item.get("content") or ""),
                    )
                    if part
                )

                matches: list[tuple[str, str]] = []
                content_text = str(item.get("content") or "")
                allowed_role_categories = {role.upper() for role in target_roles} if target_roles else {"CEO", "FOUNDER", "CTO", "CRO"}
                role_patterns = (
                    (r"Chief Executive Officer|CEO", "CEO"),
                    (r"Founder", "Founder"),
                    (r"Chief Technology Officer|CTO", "CTO"),
                    (r"Chief Revenue Officer|CRO", "CRO"),
                )
                for role_regex, role_title in role_patterns:
                    if role_title.upper() not in allowed_role_categories:
                        continue
                    for match in re.finditer(
                        rf"\b([A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+){{1,2}})\s+(?:is|was)\s+(?:the\s+)?(?:{role_regex})\b",
                        content_text,
                    ):
                        matches.append((match.group(1).strip(), role_title))
                    for match in re.finditer(
                        rf"\b(?:{role_regex})\b\s+(?:is\s+)?([A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+){{1,2}})",
                        content_text,
                    ):
                        matches.append((match.group(1).strip(), role_title))

                for full_name, role_title in matches:
                    full_name = " ".join(full_name.split())[:200]
                    if len(full_name.split()) < 2:
                        continue
                    key = (full_name.lower(), role_title.lower())
                    if key in seen:
                        continue
                    seen.add(key)

                    person_id = f"live_person_{hashlib.sha256((company_id + full_name.lower() + role_title.lower()).encode('utf-8')).hexdigest()[:16]}"
                    person = NormalizedPerson(
                        id=person_id,
                        company_id=company_id,
                        full_name=full_name,
                        role_title=role_title,
                        role_category=role_title,
                        seniority="executive" if role_title in {"CEO", "CTO", "CRO"} else None,
                        email_status="not_available",
                        source_identifier=source_url,
                        is_decision_maker=True,
                        is_demo=False,
                    )
                    grouped[company_id].append(person)
                    total_people += 1

                    evidence_id = f"evd_live_{hashlib.sha256((person_id + source_url).encode('utf-8')).hexdigest()[:16]}"
                    title = str(item.get("title") or urlsplit(source_url).hostname or "Tavily source")
                    excerpt = str(item.get("content") or "").strip() or None
                    self._evidence.setdefault(company_id, []).append(
                        NormalizedEvidence(
                            id=evidence_id,
                            entity_type="person",
                            entity_id=person_id,
                            company_id=company_id,
                            claim_field="decision_maker",
                            observed_value=f"{full_name} — {role_title}",
                            source_url_or_id=source_url,
                            source_name=title,
                            retrieved_at=now,
                            evidence_type="person_record",
                            status="observed",
                            confidence=float(item.get("score")) if isinstance(item.get("score"), (int, float)) else None,
                            supporting_excerpt=excerpt,
                            is_demo=False,
                        )
                    )

        return PersonDiscoveryOutput(
            people_by_company=grouped,
            total_people=total_people,
            adapter_name=self.adapter_name,
            is_demo=False,
        )

    def evidence_fetch(self, params: EvidenceFetchInput) -> EvidenceFetchOutput:
        grouped: dict[str, list[NormalizedEvidence]] = {}
        missing: dict[str, list[str]] = {}
        total = 0

        for company_id in params.company_ids:
            company = self._companies.get(company_id)
            evidence = list(self._evidence.get(company_id, []))

            if company is not None:
                identity_evidence = [item for item in evidence if item.claim_field == "company_identity"]
                for identity in identity_evidence:
                    text = " ".join(part for part in (
                        identity.source_name,
                        identity.supporting_excerpt or "",
                    ) if part)

                    employee_match = re.search(
                        r"(\d[\d,]*)\s*(?:-|–|—|to)\s*(\d[\d,]*)\s*(?:employees|staff|people)",
                        text,
                        re.I,
                    )
                    if employee_match and "employee_range" in params.required_fields:
                        low = int(employee_match.group(1).replace(",", ""))
                        high = int(employee_match.group(2).replace(",", ""))
                        low, high = sorted((low, high))
                        company.employee_min = low
                        company.employee_max = high
                        company.employee_range_label = f"{low}-{high} employees"
                        evidence_id = f"evd_live_{hashlib.sha256((company_id + 'employee_range' + identity.source_url_or_id).encode('utf-8')).hexdigest()[:16]}"
                        if not any(item.claim_field == "employee_range" for item in evidence):
                            evidence.append(NormalizedEvidence(
                                id=evidence_id,
                                entity_type="company",
                                entity_id=company_id,
                                company_id=company_id,
                                claim_field="employee_range",
                                observed_value=company.employee_range_label,
                                source_url_or_id=identity.source_url_or_id,
                                source_name=identity.source_name,
                                retrieved_at=identity.retrieved_at,
                                evidence_type="observed_fact",
                                status="observed",
                                confidence=identity.confidence,
                                supporting_excerpt=identity.supporting_excerpt,
                                is_demo=False,
                            ))

                    if "location" in params.required_fields:
                        country_values = (
                            ("India", "India"),
                            ("United States", "United States"),
                            ("USA", "United States"),
                            ("United Kingdom", "United Kingdom"),
                            ("UK", "United Kingdom"),
                            ("Germany", "Germany"),
                            ("Singapore", "Singapore"),
                        )
                        for country_text, canonical in country_values:
                            if re.search(rf"\b{re.escape(country_text)}\b", text, re.I):
                                company.country = canonical
                                company.location_display = canonical
                                evidence_id = f"evd_live_{hashlib.sha256((company_id + 'location' + identity.source_url_or_id).encode('utf-8')).hexdigest()[:16]}"
                                if not any(item.claim_field == "location" for item in evidence):
                                    evidence.append(NormalizedEvidence(
                                        id=evidence_id,
                                        entity_type="company",
                                        entity_id=company_id,
                                        company_id=company_id,
                                        claim_field="location",
                                        observed_value=canonical,
                                        source_url_or_id=identity.source_url_or_id,
                                        source_name=identity.source_name,
                                        retrieved_at=identity.retrieved_at,
                                        evidence_type="observed_fact",
                                        status="observed",
                                        confidence=identity.confidence,
                                        supporting_excerpt=identity.supporting_excerpt,
                                        is_demo=False,
                                    ))
                                break

                    if "industry" in params.required_fields:
                        industry_terms = (
                            ("B2B SaaS", ("b2b saas", "saas software")),
                            ("FinTech", ("fintech", "financial technology")),
                            ("Cybersecurity", ("cybersecurity", "security software")),
                            ("Healthcare IT", ("healthcare it", "healthtech")),
                            ("Logistics", ("logistics", "supply chain")),
                        )
                        lower_text = text.lower()
                        for industry, needles in industry_terms:
                            if any(needle in lower_text for needle in needles):
                                company.industry = industry
                                evidence_id = f"evd_live_{hashlib.sha256((company_id + 'industry' + identity.source_url_or_id).encode('utf-8')).hexdigest()[:16]}"
                                if not any(item.claim_field == "industry" for item in evidence):
                                    evidence.append(NormalizedEvidence(
                                        id=evidence_id,
                                        entity_type="company",
                                        entity_id=company_id,
                                        company_id=company_id,
                                        claim_field="industry",
                                        observed_value=industry,
                                        source_url_or_id=identity.source_url_or_id,
                                        source_name=identity.source_name,
                                        retrieved_at=identity.retrieved_at,
                                        evidence_type="observed_fact",
                                        status="observed",
                                        confidence=identity.confidence,
                                        supporting_excerpt=identity.supporting_excerpt,
                                        is_demo=False,
                                    ))
                                break

            grouped[company_id] = evidence
            total += len(evidence)
            observed = {item.claim_field for item in evidence}
            missing_fields = sorted(set(params.required_fields) - observed)
            if missing_fields:
                missing[company_id] = missing_fields

        return EvidenceFetchOutput(
            evidence_by_company=grouped,
            total_evidence=total,
            missing_fields_by_company=missing,
            adapter_name=self.adapter_name,
            is_demo=False,
        )

    def run_enrichment(self, params: EnrichmentToolInput) -> EnrichmentToolOutput:
        return EnrichmentToolOutput(
            company_id=params.company_id,
            operation_name=params.operation_name,
            status="failed",
            summary="Live enrichment person extraction is not implemented in this phase.",
            data={"status": "not_available", "is_demo": False},
            is_demo=False,
        )
