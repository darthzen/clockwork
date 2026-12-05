from dataclasses import dataclass
from typing import Protocol

import httpx

from clockwork import config


@dataclass
class GenerationRecord:
    model: str
    cost_usd: float
    tokens_input: int
    tokens_output: int
    tokens_cache_read: int


class ProviderError(Exception):
    def __init__(self, message: str, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class KeyUsage:
    usage: float          # credit spend of the key since it was created
    usage_daily: float    # current UTC day
    usage_weekly: float   # current UTC week
    usage_monthly: float  # current UTC calendar month


class ProviderClient(Protocol):
    def fetch_generation(self, endpoint: dict, generation_id: str) -> GenerationRecord:
        """Return the record, or raise ProviderError."""

    def fetch_key_usage(self, endpoint: dict) -> KeyUsage:
        """Return the spend of the endpoint's provider key (9.7), or raise ProviderError."""

class OpenRouterClient:
    def __init__(self, base_url: str, transport=None):
        self._base_url = base_url.rstrip("/")
        self._client = httpx.Client(timeout=10, transport=transport)

    def fetch_generation(self, endpoint: dict, generation_id: str) -> GenerationRecord:
        key = config.provider_key(endpoint["name"])
        if not key:
            raise ProviderError("provider key not configured", retryable=False)
        try:
            response = self._client.get(
                self._base_url + "/generation",
                params={"id": generation_id},
                headers={"Authorization": "Bearer " + key})
        except httpx.TimeoutException:
            raise ProviderError("timeout", retryable=True)
        except httpx.TransportError:
            raise ProviderError("connection error", retryable=True)
        if response.status_code != 200:
            retryable = response.status_code in (404, 429) or response.status_code >= 500
            raise ProviderError(str(response.status_code), retryable=retryable)
        try:
            body = response.json()
        except ValueError:
            raise ProviderError("invalid provider response", retryable=False)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise ProviderError("invalid provider response", retryable=False)
        model = data.get("model")
        total_cost = data.get("total_cost")
        if not isinstance(model, str) or not isinstance(total_cost, (int, float)) or isinstance(total_cost, bool):
            raise ProviderError("invalid provider response", retryable=False)
        cached = data.get("native_tokens_cached") or 0
        prompt = data.get("native_tokens_prompt") or 0
        completion = data.get("native_tokens_completion") or 0
        return GenerationRecord(
            model=model,
            cost_usd=total_cost,
            tokens_input=max(prompt - cached, 0),
            tokens_output=completion,
            tokens_cache_read=cached)

    def fetch_key_usage(self, endpoint: dict) -> KeyUsage:
        key = config.provider_key(endpoint["name"])
        if not key:
            raise ProviderError("provider key not configured", retryable=False)
        try:
            response = self._client.get(
                self._base_url + "/key",
                headers={"Authorization": "Bearer " + key})
        except httpx.TimeoutException:
            raise ProviderError("timeout", retryable=True)
        except httpx.TransportError:
            raise ProviderError("connection error", retryable=True)
        if response.status_code != 200:
            retryable = response.status_code in (404, 429) or response.status_code >= 500
            raise ProviderError(str(response.status_code), retryable=retryable)
        try:
            body = response.json()
        except ValueError:
            raise ProviderError("invalid provider response", retryable=False)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise ProviderError("invalid provider response", retryable=False)
        values = {}
        for field in ("usage", "usage_daily", "usage_weekly", "usage_monthly"):
            value = data.get(field)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ProviderError("invalid provider response", retryable=False)
            values[field] = value
        return KeyUsage(**values)


class FakeProviderClient:
    def __init__(self, records: dict, key_usage=None):
        self._records = records
        self._key_usage = key_usage or {}

    def fetch_generation(self, endpoint: dict, generation_id: str) -> GenerationRecord:
        if generation_id not in self._records:
            raise ProviderError("404", retryable=True)
        value = self._records[generation_id]
        if isinstance(value, ProviderError):
            raise value
        return value

    def fetch_key_usage(self, endpoint: dict) -> KeyUsage:
        name = endpoint["name"]
        if name not in self._key_usage:
            raise ProviderError("provider key not configured", retryable=False)
        value = self._key_usage[name]
        if isinstance(value, ProviderError):
            raise value
        return value
