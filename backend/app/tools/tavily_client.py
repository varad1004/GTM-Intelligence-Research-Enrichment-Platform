"""Small Tavily Search API HTTP client using the existing httpx dependency."""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.tools.base import TransientToolError, ToolExecutionError
from app.core.provider_status import mark_test_result


class TavilySearchClient:
    """Perform bounded Tavily Search requests with retries and sanitized errors."""

    ENDPOINT = "https://api.tavily.com/search"

    def __init__(
        self,
        api_key: str,
        *,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._client = http_client
        self._sleep = sleep

    def search(
        self,
        query: str,
        *,
        search_depth: str = "basic",
        max_results: int = 5,
    ) -> dict[str, Any]:
        if not query.strip():
            raise ToolExecutionError("invalid_search_query", "Tavily search query cannot be empty.")

        body = {
            "query": query.strip()[:500],
            "search_depth": search_depth,
            "max_results": max(1, min(max_results, 20)),
            "topic": "general",
            "include_answer": False,
            "include_raw_content": False,
            "include_images": False,
            "include_usage": True,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        for attempt in range(self.max_retries + 1):
            try:
                if self._client is not None:
                    response = self._client.post(self.ENDPOINT, headers=headers, json=body)
                else:
                    with httpx.Client(timeout=self.timeout_seconds) as client:
                        response = client.post(self.ENDPOINT, headers=headers, json=body)
            except httpx.TimeoutException:
                if attempt < self.max_retries:
                    self._sleep(0.2 * (attempt + 1))
                    continue
                mark_test_result("tavily", succeeded=False, error_category="timeout")
                raise TransientToolError("timeout", "Tavily request timed out.")
            except httpx.TransportError:
                if attempt < self.max_retries:
                    self._sleep(0.2 * (attempt + 1))
                    continue
                mark_test_result("tavily", succeeded=False, error_category="provider_unavailable")
                raise TransientToolError("provider_unavailable", "Tavily network request failed.")

            if response.status_code == 401:
                mark_test_result("tavily", succeeded=False, error_category="invalid_tavily_api_key")
                raise ToolExecutionError("invalid_tavily_api_key", "Tavily rejected the API key (HTTP 401).")
            if response.status_code == 400:
                mark_test_result("tavily", succeeded=False, error_category="invalid_tavily_request")
                raise ToolExecutionError("invalid_tavily_request", "Tavily rejected the search request (HTTP 400).")
            if response.status_code == 429:
                if attempt < self.max_retries:
                    self._sleep(0.2 * (attempt + 1))
                    continue
                mark_test_result("tavily", succeeded=False, error_category="rate_limit")
                raise TransientToolError("rate_limit", "Tavily rate limit exceeded (HTTP 429).")
            if response.status_code == 434:
                if attempt < self.max_retries:
                    self._sleep(0.2 * (attempt + 1))
                    continue
                mark_test_result("tavily", succeeded=False, error_category="capacity_exhausted")
                raise TransientToolError("capacity_exhausted", "Tavily live-fetch capacity is unavailable (HTTP 434).")
            if response.status_code in {432, 433}:
                if attempt < self.max_retries:
                    self._sleep(0.2 * (attempt + 1))
                    continue
                mark_test_result("tavily", succeeded=False, error_category="provider_limit")
                raise TransientToolError("provider_limit", f"Tavily limit exceeded (HTTP {response.status_code}).")
            if response.status_code in {500, 502, 503, 504}:
                if attempt < self.max_retries:
                    self._sleep(0.2 * (attempt + 1))
                    continue
                mark_test_result("tavily", succeeded=False, error_category="provider_unavailable")
                raise TransientToolError("provider_unavailable", f"Tavily returned HTTP {response.status_code}.")
            if response.status_code == 402:
                mark_test_result("tavily", succeeded=False, error_category="credits_exhausted")
                raise ToolExecutionError("credits_exhausted", "Tavily credits are exhausted or unavailable.")
            if response.status_code >= 400:
                mark_test_result("tavily", succeeded=False, error_category="provider_error")
                raise ToolExecutionError("provider_error", f"Tavily returned HTTP {response.status_code}.")

            try:
                payload = response.json()
            except ValueError as exc:
                mark_test_result("tavily", succeeded=False, error_category="malformed_provider_response")
                raise ToolExecutionError("malformed_provider_response", "Tavily returned invalid JSON.") from exc
            if not isinstance(payload, dict):
                mark_test_result("tavily", succeeded=False, error_category="malformed_provider_response")
                raise ToolExecutionError("malformed_provider_response", "Tavily response was not a JSON object.")
            mark_test_result("tavily", succeeded=True)
            return payload

        raise ToolExecutionError("provider_error", "Tavily search ended without a response.")
