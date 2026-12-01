"""Minimal async client for the Notion REST API, pinned to version 2026-03-11.

Only the endpoints the sidecar needs are wrapped. Page updates can carry
properties and nothing else. Every id-accepting method validates its id
before it ever becomes part of a request path, so a crafted value cannot
redirect a request to a different endpoint.
"""

from __future__ import annotations

import asyncio
import math
import re
from typing import Any

import httpx

NOTION_VERSION = "2026-03-11"
BASE_URL = "https://api.notion.com/v1/"
MAX_RETRIES = 3
ID_CHARS = re.compile(r"[0-9a-fA-F-]{32,36}")
ALLOWED_METHODS: frozenset[str] = frozenset({"GET", "POST", "PATCH"})
MAX_RETRY_AFTER = 30.0


class NotionError(Exception):
    """Raised for a Notion API error response, a request rejected locally before it was
    sent (`invalid_id` with status 400, `method_not_allowed` with status 0), or a request
    that received no response at all (`network_error` with status 0). Status 0 means no
    HTTP response was received.
    """

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"Notion API error {status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


def compact_id(value: str) -> str:
    """Normalise a Notion id so dashed and undashed forms compare equal."""
    return value.replace("-", "").lower()


def checked_id(value: str) -> str:
    """Refuse anything that is not a Notion id, so it can never alter the request path."""
    if not ID_CHARS.fullmatch(value) or len(compact_id(value)) != 32:
        raise NotionError(400, "invalid_id", f"not a Notion id: {value!r}")
    return value


class NotionClient:
    def __init__(self, token: str, http: httpx.AsyncClient | None = None) -> None:
        self._http = http if http is not None else httpx.AsyncClient(base_url=BASE_URL, timeout=30.0)
        self._headers = {"Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def retrieve_database(self, database_id: str) -> dict[str, Any]:
        return await self._request("GET", f"databases/{checked_id(database_id)}")

    async def retrieve_data_source(self, data_source_id: str) -> dict[str, Any]:
        return await self._request("GET", f"data_sources/{checked_id(data_source_id)}")

    async def query_data_source(self, data_source_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"data_sources/{checked_id(data_source_id)}/query", body)

    async def create_page(self, data_source_id: str, properties: dict[str, Any]) -> dict[str, Any]:
        checked_id(data_source_id)
        body = {"parent": {"type": "data_source_id", "data_source_id": data_source_id}, "properties": properties}
        return await self._request("POST", "pages", body)

    async def retrieve_page(self, page_id: str) -> dict[str, Any]:
        return await self._request("GET", f"pages/{checked_id(page_id)}")

    async def update_page_properties(self, page_id: str, properties: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PATCH", f"pages/{checked_id(page_id)}", {"properties": properties})

    async def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        if method not in ALLOWED_METHODS:
            raise NotionError(0, "method_not_allowed", f"method not allowed: {method}")
        retries = 0
        while True:
            try:
                response = await self._http.request(method, path, headers=self._headers, json=body)
            except httpx.HTTPError as exc:
                raise NotionError(0, "network_error", str(exc) or type(exc).__name__) from exc
            if response.status_code == 429 and retries < MAX_RETRIES:
                retries += 1
                await asyncio.sleep(_retry_after_seconds(response))
                continue
            if response.status_code >= 400:
                raise _error_from(response)
            try:
                parsed = response.json()
            except ValueError as exc:
                raise NotionError(response.status_code, "invalid_response", "response body is not JSON") from exc
            if not isinstance(parsed, dict):
                raise NotionError(response.status_code, "invalid_response", "response body is not a JSON object")
            result: dict[str, Any] = parsed
            return result


def _retry_after_seconds(response: httpx.Response) -> float:
    try:
        value = float(response.headers.get("Retry-After", "1"))
    except ValueError:
        return 1.0
    if math.isnan(value):
        return 1.0
    return max(0.0, min(value, MAX_RETRY_AFTER))


def _error_from(response: httpx.Response) -> NotionError:
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    code = str(data.get("code", "unknown"))
    message = str(data.get("message", response.text[:200]))
    return NotionError(response.status_code, code, message)
