"""Capture flow: one Inbox row per message, plus a linked TODO List item for todos.

De-duplication uses a hash of the normalised message and the Asia/Taipei
calendar day, because Hermes does not pass the LINE message id to MCP tools.
If an earlier attempt created the Inbox row but failed before the todo was
linked, the next attempt finds the row and completes only the missing half.
The todo's Note field carries a trailing `[butler:<dedup key>]` marker so a
retry can recognise a todo an earlier, unlinked attempt already created.
The marker is its own trailing text object, so it is found whether Notion's
contains match works on the joined rich_text or compares segment by segment.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

from notion_mcp_sidecar.clock import TAIPEI, taipei_now
from notion_mcp_sidecar.notion_api import NotionClient
from notion_mcp_sidecar.notion_schema import InboxSchema, TodoSchema
from notion_mcp_sidecar.options import DEFAULT_TODO_STATUS, INBOX_PROPS, TODO_PROPS

RICH_TEXT_CHUNK = 2000
DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")


class CaptureError(Exception):
    """The request cannot be captured as given; the message is returned to the model."""


class CaptureRequest(BaseModel):
    title: str
    raw_text: str
    kind: str
    project: str | None = None
    urgency: str | None = None
    priority: str | None = None
    due: str | None = None


class CaptureResult(BaseModel):
    inbox_page_id: str
    inbox_url: str
    todo_page_id: str | None
    todo_url: str | None
    deduplicated: bool


def dedup_key(raw_text: str, now: datetime) -> str:
    normalized = " ".join(raw_text.split()).casefold()
    day = now.astimezone(TAIPEI).date().isoformat()
    digest = hashlib.sha256(f"{normalized}|{day}".encode("utf-8")).hexdigest()
    return f"text:{digest[:32]}"


def dedup_marker(key: str) -> str:
    return f"[butler:{key}]"


def rich_text(value: str) -> list[dict[str, Any]]:
    return [{"text": {"content": value[i : i + RICH_TEXT_CHUNK]}} for i in range(0, len(value), RICH_TEXT_CHUNK)]


def _check_choice(field: str, value: str | None, allowed: dict[str, str]) -> None:
    if value is not None and value not in allowed:
        raise CaptureError(f"{field} must be one of: {', '.join(allowed)}")


class CaptureService:
    def __init__(
        self,
        notion: NotionClient,
        inbox_ds: str,
        todo_ds: str,
        inbox: InboxSchema,
        todo: TodoSchema,
        clock: Callable[[], datetime] = taipei_now,
    ) -> None:
        self._notion = notion
        self._inbox_ds = inbox_ds
        self._todo_ds = todo_ds
        self._inbox = inbox
        self._todo = todo
        self._clock = clock
        self._lock = asyncio.Lock()

    async def capture(self, request: CaptureRequest) -> CaptureResult:
        """Record the message; todo_page_id is set whenever this call links the todo,
        whether it created that todo or reused one an earlier, unlinked attempt made."""
        self._validate(request)
        async with self._lock:
            now = self._clock()
            key = dedup_key(request.raw_text, now)
            existing = await self._find_inbox_row(key)
            row = existing if existing is not None else await self._create_inbox_row(request, key, now)
            todo_url: str | None = row["properties"][INBOX_PROPS["todo"]]["url"]
            todo_page_id: str | None = None
            if request.kind == "todo" and request.project is not None and todo_url is None:
                marker = dedup_marker(key)
                todo_page = await self._find_todo_by_marker(marker)
                if todo_page is None:
                    todo_page = await self._create_todo(request, request.project, marker)
                await self._notion.update_page_properties(row["id"], {INBOX_PROPS["todo"]: {"url": todo_page["url"]}})
                todo_page_id = todo_page["id"]
                todo_url = todo_page["url"]
            return CaptureResult(
                inbox_page_id=row["id"],
                inbox_url=row["url"],
                todo_page_id=todo_page_id,
                todo_url=todo_url,
                deduplicated=existing is not None,
            )

    def _validate(self, request: CaptureRequest) -> None:
        if not request.title.strip():
            raise CaptureError("title must not be empty")
        if not request.raw_text.strip():
            raise CaptureError("raw_text must not be empty")
        _check_choice("kind", request.kind, self._inbox.kind.ids)
        if request.kind == "todo" and request.project is None:
            raise CaptureError("project is required when kind is todo")
        _check_choice("project", request.project, self._todo.project.ids)
        _check_choice("urgency", request.urgency, self._todo.urgency.ids)
        _check_choice("priority", request.priority, self._todo.priority.ids)
        if request.due is not None:
            if not DATE_PATTERN.fullmatch(request.due):
                raise CaptureError("due must be a date in YYYY-MM-DD form")
            try:
                date.fromisoformat(request.due)
            except ValueError as exc:
                raise CaptureError("due must be a real calendar date in YYYY-MM-DD form") from exc

    async def _find_inbox_row(self, key: str) -> dict[str, Any] | None:
        body = {"filter": {"property": INBOX_PROPS["source_key"], "rich_text": {"equals": key}}, "page_size": 1}
        result = await self._notion.query_data_source(self._inbox_ds, body)
        rows: list[dict[str, Any]] = result.get("results", [])
        return rows[0] if rows else None

    async def _find_todo_by_marker(self, marker: str) -> dict[str, Any] | None:
        body = {"filter": {"property": TODO_PROPS["note"], "rich_text": {"contains": marker}}, "page_size": 1}
        result = await self._notion.query_data_source(self._todo_ds, body)
        rows: list[dict[str, Any]] = result.get("results", [])
        return rows[0] if rows else None

    async def _create_inbox_row(self, request: CaptureRequest, key: str, now: datetime) -> dict[str, Any]:
        properties = {
            INBOX_PROPS["title"]: {"title": rich_text(request.title)},
            INBOX_PROPS["kind"]: {"select": {"id": self._inbox.kind.ids[request.kind]}},
            INBOX_PROPS["raw"]: {"rich_text": rich_text(request.raw_text)},
            INBOX_PROPS["captured_at"]: {"date": {"start": now.astimezone(TAIPEI).isoformat(timespec="seconds")}},
            INBOX_PROPS["source_key"]: {"rich_text": rich_text(key)},
        }
        return await self._notion.create_page(self._inbox_ds, properties)

    async def _create_todo(self, request: CaptureRequest, project: str, marker: str) -> dict[str, Any]:
        properties: dict[str, Any] = {
            TODO_PROPS["title"]: {"title": rich_text(request.title)},
            TODO_PROPS["status"]: {"status": {"id": self._todo.status.ids[DEFAULT_TODO_STATUS]}},
            TODO_PROPS["project"]: {"select": {"id": self._todo.project.ids[project]}},
            TODO_PROPS["note"]: {"rich_text": rich_text(f"{request.raw_text}\n\n") + [{"text": {"content": marker}}]},
        }
        if request.urgency is not None:
            properties[TODO_PROPS["urgency"]] = {"select": {"id": self._todo.urgency.ids[request.urgency]}}
        if request.priority is not None:
            properties[TODO_PROPS["priority"]] = {"select": {"id": self._todo.priority.ids[request.priority]}}
        if request.due is not None:
            properties[TODO_PROPS["deadline"]] = {"date": {"start": request.due}}
        return await self._notion.create_page(self._todo_ds, properties)
