"""Run the sidecar against the in-memory Notion fake and call each tool over HTTP.

Usage (repository root):
    uv run python scripts/demo_fake_notion.py

Nothing leaves the machine: the Notion client talks to tests/fake_notion.py through
httpx.MockTransport, and the MCP server listens on a free loopback port for the
duration of the script. Used to produce the README screenshot.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import socket
import sys
from pathlib import Path
from typing import Any

import httpx2
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from fake_notion import INBOX_DS, TODO_DS, FakeNotion, inbox_schema_json, todo_schema_json  # noqa: E402

from notion_mcp_sidecar.capture import CaptureService  # noqa: E402
from notion_mcp_sidecar.notion_schema import resolve_inbox_schema, resolve_todo_schema  # noqa: E402
from notion_mcp_sidecar.server import build_app, build_server  # noqa: E402
from notion_mcp_sidecar.todo import TodoService  # noqa: E402


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _show(label: str, result: Any) -> None:
    print(f"\n$ {label}")
    if result.is_error:
        text = " ".join(getattr(block, "text", str(block)) for block in result.content)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        print(f"  error: {lines[0]}")
        for line in lines[1:3]:
            print(f"         {line[:110]}")
    else:
        data = _drop_urls(result.structured_content)
        print("  " + json.dumps(data, ensure_ascii=False))


def _drop_urls(value: Any) -> Any:
    """Leave out the url fields so each result fits on a terminal line."""
    if isinstance(value, dict):
        return {k: _drop_urls(v) for k, v in value.items() if not k.endswith("url")}
    if isinstance(value, list):
        return [_drop_urls(v) for v in value]
    return value


async def run() -> None:
    fake = FakeNotion()
    options_before = {name: fake.option_names(TODO_DS, name) for name in ("Project", "Status", "Priority", "Urgency")}
    notion = fake.client()
    todo_schema = resolve_todo_schema(todo_schema_json())
    capture = CaptureService(notion, INBOX_DS, TODO_DS, resolve_inbox_schema(inbox_schema_json()), todo_schema)
    todos = TodoService(notion, TODO_DS, todo_schema)
    token = secrets.token_urlsafe(24)
    port = _free_port()
    app = build_app(build_server(capture, todos), token)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on"))
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    url = f"http://127.0.0.1:{port}/mcp"

    async with httpx2.AsyncClient() as anonymous:
        response = await anonymous.post(url, json={})
    print(f"$ POST /mcp without a bearer token\n  HTTP {response.status_code}")

    headers = {"Authorization": f"Bearer {token}"}
    async with httpx2.AsyncClient(headers=headers, timeout=30.0) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            listed = await client.list_tools()
            print("\n$ list_tools\n  " + ", ".join(sorted(tool.name for tool in listed.tools)))
            todo_args = {
                "title": "交期末報告",
                "raw_text": "提醒我週五前交期末報告",
                "kind": "todo",
                "project": "學業",
                "due": "2026-12-04",
            }
            _show("notion_inbox_add (todo)", await client.call_tool("notion_inbox_add", todo_args))
            _show("notion_inbox_add (same message again)", await client.call_tool("notion_inbox_add", todo_args))
            invented = dict(todo_args, raw_text="另一則", project="不存在的專案")
            _show("notion_inbox_add (project not in the list)", await client.call_tool("notion_inbox_add", invented))
            query = await client.call_tool("notion_todo_query", {"due_within_days": 7})
            _show("notion_todo_query due_within_days=7", query)
            page_id = query.structured_content["items"][0]["page_id"]
            _show(
                "notion_todo_set_status done",
                await client.call_tool("notion_todo_set_status", {"page_id": page_id, "status": "done"}),
            )
    options_after = {name: fake.option_names(TODO_DS, name) for name in options_before}
    unchanged = "unchanged" if options_after == options_before else "CHANGED"
    print(f"\nfake Notion received {len(fake.writes())} writes; TODO List select options {unchanged}")
    server.should_exit = True
    await serving
    await notion.aclose()


def main() -> int:
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("mcp").setLevel(logging.WARNING)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
