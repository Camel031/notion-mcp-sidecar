import json
from collections.abc import Callable

import httpx
import pytest

from notion_mcp_sidecar.notion_api import BASE_URL, NOTION_VERSION, NotionClient, NotionError, compact_id

Handler = Callable[[httpx.Request], httpx.Response]

DS = "a1b2c3d4e5f6471893a4b5c6d7e8f901"
PAGE = "0123456789abcdef0123456789abcdef"


def _client(handler: Handler) -> NotionClient:
    http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(handler))
    return NotionClient("secret-token", http=http)


@pytest.mark.anyio
async def test_requests_carry_version_and_bearer_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"object": "data_source", "id": DS})

    result = await _client(handler).retrieve_data_source(DS)
    assert result["object"] == "data_source"
    assert seen[0].method == "GET"
    assert seen[0].url == httpx.URL(f"https://api.notion.com/v1/data_sources/{DS}")
    assert NOTION_VERSION == "2026-03-11"
    assert seen[0].headers["Notion-Version"] == NOTION_VERSION
    assert seen[0].headers["Authorization"] == "Bearer secret-token"


@pytest.mark.anyio
async def test_create_page_uses_a_data_source_parent() -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/v1/pages"
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"object": "page", "id": PAGE})

    properties = {"Name": {"title": [{"text": {"content": "hi"}}]}}
    await _client(handler).create_page(DS, properties)
    assert bodies == [{"parent": {"type": "data_source_id", "data_source_id": DS}, "properties": properties}]


@pytest.mark.anyio
async def test_update_sends_properties_and_nothing_else() -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PATCH"
        assert request.url.path == f"/v1/pages/{PAGE}"
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"object": "page", "id": PAGE})

    properties = {"Status": {"status": {"id": "s1"}}}
    await _client(handler).update_page_properties(PAGE, properties)
    assert bodies == [{"properties": properties}]


@pytest.mark.anyio
async def test_rate_limit_is_retried_after_the_given_delay() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"object": "error", "status": 429, "code": "rate_limited", "message": "slow down"})
        return httpx.Response(200, json={"object": "page", "id": PAGE})

    result = await _client(handler).retrieve_page(PAGE)
    assert result["id"] == PAGE
    assert len(calls) == 2


@pytest.mark.anyio
async def test_persistent_rate_limit_raises_after_three_retries() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "0"}, json={"object": "error", "status": 429, "code": "rate_limited", "message": "slow down"})

    with pytest.raises(NotionError) as info:
        await _client(handler).retrieve_page(PAGE)
    assert info.value.code == "rate_limited"
    assert len(calls) == 4


@pytest.mark.anyio
async def test_errors_carry_status_and_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"object": "error", "status": 404, "code": "object_not_found", "message": "not shared"})

    with pytest.raises(NotionError) as info:
        await _client(handler).retrieve_page(PAGE)
    assert info.value.status == 404
    assert info.value.code == "object_not_found"


def test_compact_id_removes_dashes_and_lowercases() -> None:
    assert compact_id("A1B2C3D4-E5F6-4718-93A4-B5C6D7E8F901") == "a1b2c3d4e5f6471893a4b5c6d7e8f901"


from notion_mcp_sidecar.notion_api import _retry_after_seconds


@pytest.mark.anyio
async def test_values_that_are_not_notion_ids_are_refused_before_any_request() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"object": "page", "id": PAGE})

    client = _client(handler)
    bad_ids = [
        "../data_sources/abc",
        "p1",
        "0123456789abcdef0123456789abcdeg",
        "0123456789abcdef0123456789abcdef?x=1",
        "0123456789abcdef/0123456789abcdef",
    ]
    for bad in bad_ids:
        with pytest.raises(NotionError) as info:
            await client.retrieve_page(bad)
        assert info.value.code == "invalid_id"
    for method_call in (
        lambda: client.retrieve_data_source("../pages"),
        lambda: client.query_data_source("x", {}),
        lambda: client.create_page("x", {}),
        lambda: client.update_page_properties("x", {}),
        lambda: client.retrieve_database("x"),
    ):
        with pytest.raises(NotionError):
            await method_call()
    assert calls == []


@pytest.mark.anyio
async def test_dashed_ids_are_accepted() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"object": "page", "id": PAGE})

    result = await _client(handler).retrieve_page("01234567-89ab-cdef-0123-456789abcdef")
    assert result["id"] == PAGE


def test_retry_after_is_finite_and_bounded() -> None:
    def seconds(value: str | None) -> float:
        headers = {"Retry-After": value} if value is not None else {}
        return _retry_after_seconds(httpx.Response(429, headers=headers))

    assert seconds("7") == 7.0
    assert seconds("1000") == 30.0
    assert seconds("inf") == 30.0
    assert seconds("nan") == 1.0
    assert seconds("-5") == 0.0
    assert seconds("-inf") == 0.0
    assert seconds("soon") == 1.0
    assert seconds(None) == 1.0


@pytest.mark.anyio
async def test_error_body_that_is_not_an_object_still_raises_notion_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json=["bad gateway"])

    with pytest.raises(NotionError) as info:
        await _client(handler).retrieve_page(PAGE)
    assert info.value.status == 502
    assert info.value.code == "unknown"


@pytest.mark.anyio
async def test_network_errors_become_notion_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(NotionError) as info:
        await _client(handler).retrieve_page(PAGE)
    assert info.value.code == "network_error"
    assert info.value.status == 0


@pytest.mark.anyio
async def test_success_without_a_json_object_becomes_notion_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>maintenance</html>")

    with pytest.raises(NotionError) as info:
        await _client(handler).retrieve_page(PAGE)
    assert info.value.code == "invalid_response"


@pytest.mark.anyio
async def test_only_read_create_and_update_methods_can_be_sent() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={})

    with pytest.raises(NotionError) as info:
        await _client(handler)._request("PUT", f"pages/{PAGE}")
    assert info.value.code == "method_not_allowed"
    assert calls == []


@pytest.mark.anyio
async def test_success_with_a_json_array_becomes_notion_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    with pytest.raises(NotionError) as info:
        await _client(handler).retrieve_page(PAGE)
    assert info.value.code == "invalid_response"
