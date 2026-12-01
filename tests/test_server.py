from typing import get_args

import httpx
import pytest
from mcp import Client
from mcp.server import MCPServer

from notion_mcp_sidecar.capture import CaptureService
from notion_mcp_sidecar.notion_schema import resolve_inbox_schema, resolve_todo_schema
from notion_mcp_sidecar.options import Project, Urgency
from notion_mcp_sidecar.server import TOOL_NAMES, build_app, build_server
from notion_mcp_sidecar.todo import TodoService
from fake_notion import INBOX_DS, TODO_DS, FakeNotion, inbox_schema_json, todo_schema_json


def _server(fake: FakeNotion) -> MCPServer:
    notion = fake.client()
    todo_schema = resolve_todo_schema(todo_schema_json())
    capture = CaptureService(notion, INBOX_DS, TODO_DS, resolve_inbox_schema(inbox_schema_json()), todo_schema)
    todos = TodoService(notion, TODO_DS, todo_schema)
    return build_server(capture, todos)


@pytest.mark.anyio
async def test_exactly_the_three_tools_are_registered(fake: FakeNotion) -> None:
    tools = await _server(fake).list_tools()
    assert sorted(tool.name for tool in tools) == sorted(TOOL_NAMES)


@pytest.mark.anyio
async def test_inbox_add_schema_exposes_the_vocabularies_as_enums(fake: FakeNotion) -> None:
    tools = {tool.name: tool for tool in await _server(fake).list_tools()}
    schema = tools["notion_inbox_add"].input_schema
    props = schema["properties"]
    assert props["kind"]["enum"] == ["todo", "note", "question"]
    assert props["project"]["anyOf"][0]["enum"] == list(get_args(Project))
    assert props["urgency"]["anyOf"][0]["enum"] == list(get_args(Urgency))
    assert schema["required"] == ["title", "raw_text", "kind"]


@pytest.mark.anyio
async def test_only_the_query_tool_is_read_only_and_none_is_destructive(fake: FakeNotion) -> None:
    tools = {tool.name: tool for tool in await _server(fake).list_tools()}
    assert tools["notion_todo_query"].annotations.read_only_hint is True
    assert tools["notion_inbox_add"].annotations.read_only_hint is False
    assert tools["notion_todo_set_status"].annotations.read_only_hint is False
    for tool in tools.values():
        assert tool.annotations.destructive_hint is False


@pytest.mark.anyio
async def test_invented_project_is_rejected_by_the_schema(fake: FakeNotion) -> None:
    async with Client(_server(fake)) as client:
        result = await client.call_tool(
            "notion_inbox_add",
            {"title": "x", "raw_text": "x", "kind": "todo", "project": "研究研究"},
        )
    assert result.is_error is True
    assert fake.writes() == []


@pytest.mark.anyio
async def test_valid_todo_round_trips_through_the_protocol(fake: FakeNotion) -> None:
    async with Client(_server(fake)) as client:
        result = await client.call_tool(
            "notion_inbox_add",
            {"title": "交工作成績", "raw_text": "記得下週三前交工作成績", "kind": "todo", "project": "工作", "due": "2026-09-23"},
        )
    assert result.is_error is False
    assert result.structured_content is not None
    assert result.structured_content["todo_url"] == fake.pages_in(TODO_DS)[0]["url"]


@pytest.mark.anyio
async def test_service_errors_become_tool_errors(fake: FakeNotion) -> None:
    async with Client(_server(fake)) as client:
        result = await client.call_tool(
            "notion_inbox_add",
            {"title": "x", "raw_text": "x", "kind": "todo", "project": "工作", "due": "2026/09/23"},
        )
    assert result.is_error is True
    assert "due" in result.content[0].text


@pytest.mark.anyio
async def test_health_is_public_and_mcp_requires_the_token(fake: FakeNotion) -> None:
    app = build_app(_server(fake), token="s3cret")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8721") as client:
        health = await client.get("/healthz")
        mcp_response = await client.post("/mcp", json={})
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert mcp_response.status_code == 401


@pytest.mark.anyio
async def test_set_status_rejects_a_page_id_that_is_not_a_notion_id(fake: FakeNotion) -> None:
    async with Client(_server(fake)) as client:
        result = await client.call_tool(
            "notion_todo_set_status",
            {"page_id": "../users/me?aaaaaaaaaaaaaaaaaaaaaaa", "status": "done"},
        )
    assert result.is_error is True
    assert fake.requests == []


@pytest.mark.anyio
async def test_set_status_schema_limits_page_id_to_notion_id_characters(fake: FakeNotion) -> None:
    tools = {tool.name: tool for tool in await _server(fake).list_tools()}
    page_id = tools["notion_todo_set_status"].input_schema["properties"]["page_id"]
    assert page_id["pattern"] == r"^[0-9a-fA-F-]{32,36}$"
