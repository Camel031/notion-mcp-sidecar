from collections.abc import MutableMapping
from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from notion_mcp_sidecar.auth import BearerAuthMiddleware


async def _ok(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def _app() -> Starlette:
    app = Starlette(routes=[Route("/mcp", _ok, methods=["GET", "POST"]), Route("/healthz", _ok)])
    app.add_middleware(BearerAuthMiddleware, token="s3cret")
    return app


async def _get(path: str, headers: dict[str, str] | None = None) -> httpx.Response:
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8721") as client:
        return await client.get(path, headers=headers)


@pytest.mark.anyio
async def test_missing_token_is_rejected() -> None:
    response = await _get("/mcp")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.anyio
async def test_wrong_token_is_rejected() -> None:
    response = await _get("/mcp", {"Authorization": "Bearer nope"})
    assert response.status_code == 401


@pytest.mark.anyio
async def test_right_token_passes() -> None:
    response = await _get("/mcp", {"Authorization": "Bearer s3cret"})
    assert response.status_code == 200
    assert response.text == "ok"


@pytest.mark.anyio
async def test_health_route_is_public() -> None:
    response = await _get("/healthz")
    assert response.status_code == 200


@pytest.mark.anyio
async def test_lifespan_scope_passes_through_untouched() -> None:
    seen: list[str] = []

    async def inner(scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        seen.append(scope["type"])

    async def receive() -> dict[str, Any]:
        return {"type": "lifespan.startup"}

    async def send(message: MutableMapping[str, Any]) -> None:
        return None

    await BearerAuthMiddleware(inner, token="x")({"type": "lifespan"}, receive, send)
    assert seen == ["lifespan"]


def test_empty_token_is_refused() -> None:
    async def inner(scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        return None

    with pytest.raises(ValueError):
        BearerAuthMiddleware(inner, token="")


@pytest.mark.anyio
async def test_websocket_connections_are_closed_without_reaching_the_app() -> None:
    reached: list[str] = []
    sent: list[MutableMapping[str, Any]] = []

    async def inner(scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        reached.append(scope["type"])

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    scope = {"type": "websocket", "path": "/mcp", "headers": [(b"authorization", b"Bearer x")]}
    await BearerAuthMiddleware(inner, token="x")(scope, receive, send)
    assert reached == []
    assert sent == [{"type": "websocket.close", "code": 1008}]


@pytest.mark.anyio
async def test_unknown_scope_types_are_refused_without_reaching_the_app() -> None:
    reached: list[str] = []
    sent: list[MutableMapping[str, Any]] = []

    async def inner(scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        reached.append(scope["type"])

    async def receive() -> dict[str, Any]:
        return {"type": "webtransport.connect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    scope = {"type": "webtransport"}
    await BearerAuthMiddleware(inner, token="x")(scope, receive, send)
    assert reached == []
    assert sent == []
