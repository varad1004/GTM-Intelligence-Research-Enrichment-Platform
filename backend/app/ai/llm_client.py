"""LLM client abstraction with bounded retries and safe fallback."""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from contextlib import nullcontext
from typing import Any

import httpx

from app.core.config import Settings
from app.core.provider_status import mark_initialized, mark_test_result


class LLMClientError(Exception):
    """Base error raised when an LLM provider call fails."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category
        self.message = message


class TransientLLMError(LLMClientError):
    """Retryable transient provider error (timeout or rate limit)."""


class MalformedLLMOutputError(LLMClientError):
    """Raised when model output is not valid JSON or violates the strict schema."""


class BaseLLMClient(ABC):
    """Abstract interface for natural-language-to-plan JSON generation."""

    @abstractmethod
    def generate_plan_json(
        self,
        *,
        prompt: str,
        max_companies: int,
        allowed_operations: list[str],
    ) -> str:
        """Return a raw JSON string representing a structured research plan."""


class DemoLLMClient(BaseLLMClient):
    """No-op marker client used in deterministic demo mode without external API keys."""

    def generate_plan_json(
        self,
        *,
        prompt: str,
        max_companies: int,
        allowed_operations: list[str],
    ) -> str:
        raise RuntimeError("DemoLLMClient does not call an external LLM; planner handles demo mode directly.")


class UnavailableLLMClient(BaseLLMClient):
    """Explicit failure client used outside demo mode when an LLM is not configured."""

    def generate_plan_json(
        self,
        *,
        prompt: str,
        max_companies: int,
        allowed_operations: list[str],
    ) -> str:
        raise LLMClientError(
            "llm_not_configured",
            "A non-demo LLM provider and LLM_API_KEY must be configured.",
        )


class HttpLLMClient(BaseLLMClient):
    """Bounded HTTP LLM client supporting OpenAI-compatible and Gemini endpoints."""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 12.0,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.provider = provider.lower().strip()
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._http_client = http_client
        if self.provider == "gemini":
            mark_initialized("gemini", configured=bool(self.api_key.strip()))

    def _client_context(self):
        """Use injected HTTP transport for tests or own a bounded client in production."""
        return nullcontext(self._http_client) if self._http_client is not None else httpx.Client(timeout=self.timeout_seconds)

    def _build_system_prompt(self, max_companies: int, allowed_operations: list[str]) -> str:
        return (
            "You are a bounded B2B GTM research planner. Convert the user's request into a single JSON object. "
            "Never output SQL, Python, shell commands, or URLs. "
            f"Allowed operations are strictly: {allowed_operations}. "
            f"target_company_count must be between 1 and {max_companies}. "
            "If the prompt is too vague to determine geography, industry, or size, set status='clarification_required' "
            "and provide clarification_questions. "
            "If the prompt asks for disallowed actions (hacking, scraping private logins, executing code/SQL, sending spam), "
            "set status='unsupported'. "
            "Return JSON matching keys: objective, filters (geography, industries, employee_min, employee_max), "
            "target_company_count, person_roles, required_evidence, operations, status, clarification_questions."
        )

    def _request_once(self, prompt: str, max_companies: int, allowed_operations: list[str]) -> str:
        system_msg = self._build_system_prompt(max_companies, allowed_operations)

        if self.provider == "openai":
            url = "https://api.openai.com/v1/chat/completions"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            body: dict[str, Any] = {
                "model": self.model,
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": prompt},
                ],
            }
            with self._client_context() as client:
                assert client is not None
                resp = client.post(url, headers=headers, json=body)
            self._check_http_status(resp)
            data = resp.json()
            return str(data["choices"][0]["message"]["content"])

        if self.provider == "gemini":
            headers = {
                "x-goog-api-key": self.api_key,
                "Content-Type": "application/json",
            }
            body = {
                "systemInstruction": {"parts": [{"text": system_msg}]},
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0,
                    "responseMimeType": "application/json",
                },
            }
            with self._client_context() as client:
                assert client is not None
                configured_model = self._normalize_gemini_model_name(self.model)
                data, suggested_model = self._request_gemini_generate_content(
                    client=client,
                    headers=headers,
                    body=body,
                    model_name=configured_model,
                )
                if data is None and suggested_model is not None and suggested_model != configured_model:
                    data, _ = self._request_gemini_generate_content(
                        client=client,
                        headers=headers,
                        body=body,
                        model_name=suggested_model,
                    )
                if data is None:
                    discovered_model = self._discover_gemini_model(client, headers, configured_model)
                    if discovered_model is not None and discovered_model != configured_model:
                        data, _ = self._request_gemini_generate_content(
                            client=client,
                            headers=headers,
                            body=body,
                            model_name=discovered_model,
                        )

            if data is None:
                raise LLMClientError(
                    "provider_error",
                    (
                        f"Gemini model '{self.model}' was not found for generateContent "
                        "on v1beta or v1."
                    ),
                )
            return self._extract_gemini_text(data)

        raise LLMClientError("unsupported_provider", f"Unsupported LLM_PROVIDER '{self.provider}'.")

    def _check_http_status(self, resp: httpx.Response) -> None:
        if resp.status_code == 429:
            if "quota" in resp.text.lower() or "resource_exhausted" in resp.text.lower():
                raise LLMClientError("quota_exceeded", "Gemini quota is exhausted or unavailable (HTTP 429).")
            raise TransientLLMError("rate_limit", "LLM provider rate limit exceeded (HTTP 429).")
        if resp.status_code in {401, 403}:
            raise LLMClientError("authentication_error", f"LLM provider rejected authentication (HTTP {resp.status_code}).")
        if resp.status_code == 408:
            raise TransientLLMError("timeout", "LLM provider request timed out (HTTP 408).")
        if resp.status_code in {500, 502, 503, 504}:
            raise TransientLLMError("provider_unavailable", f"LLM provider transient HTTP {resp.status_code}.")
        if resp.status_code >= 400:
            raise LLMClientError("provider_error", f"LLM provider returned HTTP {resp.status_code}.")

    @staticmethod
    def _normalize_gemini_model_name(model: str) -> str:
        normalized = model.strip()
        if normalized.startswith("models/"):
            return normalized.split("/", 1)[1]
        return normalized

    def _request_gemini_generate_content(
        self,
        *,
        client: httpx.Client,
        headers: dict[str, str],
        body: dict[str, Any],
        model_name: str,
    ) -> tuple[dict[str, Any] | None, str | None]:
        suggested_model: str | None = None
        for api_version in ("v1beta", "v1"):
            url = f"https://generativelanguage.googleapis.com/{api_version}/models/{model_name}:generateContent"
            resp = client.post(url, headers=headers, json=body)
            if resp.status_code == 404:
                if suggested_model is None:
                    suggested_model = self._extract_gemini_suggested_model(resp.text, model_name)
                continue
            self._check_http_status(resp)
            return resp.json(), None
        return None, suggested_model

    @staticmethod
    def _extract_gemini_suggested_model(response_text: str, current_model: str) -> str | None:
        candidates = re.findall(r"models/([A-Za-z0-9._-]+)", response_text)
        if not candidates:
            return None
        current = HttpLLMClient._normalize_gemini_model_name(current_model).lower()
        for candidate in candidates:
            if candidate.lower() != current:
                return candidate
        return None

    @staticmethod
    def _select_gemini_model_from_catalog(
        catalog: list[dict[str, Any]],
        preferred_model: str,
    ) -> str | None:
        if not catalog:
            return None

        preferred = HttpLLMClient._normalize_gemini_model_name(preferred_model).lower()
        allowed: list[str] = []
        for item in catalog:
            name_raw = str(item.get("name", ""))
            methods = item.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            model_name = HttpLLMClient._normalize_gemini_model_name(name_raw)
            if model_name:
                allowed.append(model_name)

        if not allowed:
            return None

        for candidate in allowed:
            if candidate.lower() == preferred:
                return candidate

        for candidate in allowed:
            if preferred and preferred in candidate.lower():
                return candidate

        preferred_prefixes = (
            "gemini-2.5-flash",
            "gemini-2.5",
            "gemini-2.0-flash",
            "gemini-1.5-flash",
            "gemini-flash",
            "gemini-pro",
        )
        for prefix in preferred_prefixes:
            for candidate in allowed:
                if candidate.lower().startswith(prefix):
                    return candidate

        return allowed[0]

    def _discover_gemini_model(
        self,
        client: httpx.Client,
        headers: dict[str, str],
        preferred_model: str,
    ) -> str | None:
        for api_version in ("v1beta", "v1"):
            url = f"https://generativelanguage.googleapis.com/{api_version}/models"
            resp = client.get(url, headers=headers)
            if resp.status_code == 404:
                continue
            self._check_http_status(resp)
            payload = resp.json()
            catalog = payload.get("models") or []
            selected = self._select_gemini_model_from_catalog(catalog, preferred_model)
            if selected is not None:
                return selected
        return None

    @staticmethod
    def _extract_gemini_text(data: dict[str, Any]) -> str:
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise MalformedLLMOutputError(
                "malformed_model_output",
                "Gemini response did not contain candidates.",
            )

        first = candidates[0]
        content = first.get("content") if isinstance(first, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list) or not parts:
            raise MalformedLLMOutputError(
                "malformed_model_output",
                "Gemini response did not contain content parts.",
            )

        text = parts[0].get("text") if isinstance(parts[0], dict) else None
        if not isinstance(text, str) or not text.strip():
            raise MalformedLLMOutputError(
                "malformed_model_output",
                "Gemini response text was empty.",
            )
        return text

    @staticmethod
    def _extract_json_object(text: str) -> dict[str, Any]:
        """Extract the first valid JSON object from raw model text.

        Some providers occasionally wrap JSON in markdown fences or prepend short text.
        This keeps strict schema validation intact while tolerating harmless formatting noise.
        """
        normalized = text.strip()

        # Fast path: raw JSON object text.
        try:
            parsed = json.loads(normalized)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        # Common markdown fence wrapper.
        if normalized.startswith("```"):
            lines = normalized.splitlines()
            if lines:
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
            normalized = "\n".join(lines).strip()
            try:
                parsed = json.loads(normalized)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass

        # Fallback: find first decodable JSON object within surrounding prose.
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(normalized):
            if ch != "{":
                continue
            try:
                parsed, _ = decoder.raw_decode(normalized[idx:])
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue

        raise MalformedLLMOutputError(
            "malformed_model_output",
            "Model returned invalid JSON object text.",
        )

    def generate_plan_json(
        self,
        *,
        prompt: str,
        max_companies: int,
        allowed_operations: list[str],
    ) -> str:
        last_error: LLMClientError | None = None
        for attempt in range(self.max_retries + 1):
            try:
                raw = self._request_once(prompt, max_companies, allowed_operations)
                parsed = self._extract_json_object(raw)
                if self.provider == "gemini":
                    mark_test_result("gemini", succeeded=True)
                # Return canonical object JSON to guarantee downstream strict parser compatibility.
                return json.dumps(parsed)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = TransientLLMError("timeout", f"LLM request timed out or network failed: {type(exc).__name__}")
            except TransientLLMError as exc:
                last_error = exc
            except LLMClientError as exc:
                if self.provider == "gemini":
                    mark_test_result("gemini", succeeded=False, error_category=exc.category)
                raise
            except (KeyError, IndexError, TypeError) as exc:
                raise MalformedLLMOutputError(
                    "malformed_model_output",
                    f"Model returned invalid JSON structure: {type(exc).__name__}",
                ) from exc

            if attempt < self.max_retries:
                time.sleep(0.2 * (attempt + 1))

        assert last_error is not None
        if self.provider == "gemini":
            mark_test_result("gemini", succeeded=False, error_category=last_error.category)
        raise last_error


def get_llm_client(settings: Settings) -> BaseLLMClient:
    """Return configured LLM client independently of the selected research data source."""
    gemini_selected = settings.llm_provider.strip().lower() == "gemini"
    mark_initialized(
        "gemini",
        configured=gemini_selected and settings.is_llm_configured and not settings.demo_mode,
    )
    if settings.demo_mode:
        return DemoLLMClient()
    if not settings.is_llm_configured:
        return UnavailableLLMClient()
    return HttpLLMClient(
        provider=settings.llm_provider,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
    )
