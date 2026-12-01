"""MCP server exposing the three Notion tools over Streamable HTTP on loopback."""

from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from notion_mcp_sidecar.auth import BearerAuthMiddleware
from notion_mcp_sidecar.capture import CaptureError, CaptureRequest, CaptureResult, CaptureService
from notion_mcp_sidecar.notion_api import NotionError
from notion_mcp_sidecar.options import Kind, Priority, Project, Status, Urgency
from notion_mcp_sidecar.todo import TodoError, TodoItem, TodoQueryResult, TodoService

TOOL_NAMES: tuple[str, ...] = ("notion_inbox_add", "notion_todo_query", "notion_todo_set_status")


def build_server(capture: CaptureService, todos: TodoService) -> MCPServer:
    mcp = MCPServer("notion-mcp-sidecar")

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    @mcp.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
        )
    )
    async def notion_inbox_add(
        title: Annotated[str, Field(min_length=1, max_length=200, description="Short summary in the user's language.")],
        raw_text: Annotated[str, Field(min_length=1, max_length=5000, description="The user's message exactly as sent.")],
        kind: Kind,
        project: Project | None = None,
        urgency: Urgency | None = None,
        priority: Priority | None = None,
        due: Annotated[str | None, Field(description="Due date as YYYY-MM-DD in Asia/Taipei.")] = None,
    ) -> CaptureResult:
        """Record one message in the Inbox; when kind is todo, also create a linked TODO List item.

        Calling again with the same raw_text on the same day returns the existing entry.
        """
        request = CaptureRequest(
            title=title, raw_text=raw_text, kind=kind, project=project, urgency=urgency, priority=priority, due=due
        )
        try:
            return await capture.capture(request)
        except (CaptureError, NotionError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
        )
    )
    async def notion_todo_query(
        project: Project | None = None,
        due_within_days: Annotated[int, Field(ge=0, le=365)] | None = None,
        include_done: bool = False,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
    ) -> TodoQueryResult:
        """List TODO List items, soonest hard deadline first. Done items are hidden unless include_done is true.

        has_more is true when more items match than were returned.
        """
        try:
            return await todos.query(
                project=project, due_within_days=due_within_days, include_done=include_done, limit=limit
            )
        except (TodoError, NotionError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
        )
    )
    async def notion_todo_set_status(
        page_id: Annotated[
            str,
            Field(pattern=r"^[0-9a-fA-F-]{32,36}$", description="page_id from notion_todo_query"),
        ],
        status: Status,
    ) -> TodoItem:
        """Change the status of one TODO List item. Pages outside the TODO List are refused."""
        try:
            return await todos.set_status(page_id, status)
        except (TodoError, NotionError) as exc:
            raise ToolError(str(exc)) from exc

    return mcp


def build_app(mcp: MCPServer, token: str) -> Starlette:
    """Build the ASGI app once; custom routes must already be registered."""
    app = mcp.streamable_http_app(host="127.0.0.1")
    app.add_middleware(BearerAuthMiddleware, token=token)
    return app
