"""Read and update items in the TODO List."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel

from notion_mcp_sidecar.clock import TAIPEI, taipei_now
from notion_mcp_sidecar.notion_api import NotionClient, compact_id
from notion_mcp_sidecar.notion_schema import TodoSchema
from notion_mcp_sidecar.options import DONE_STATUS, TODO_PROPS


class TodoError(Exception):
    """The request cannot be carried out; the message is returned to the model."""


class TodoItem(BaseModel):
    page_id: str
    title: str
    status: str | None
    project: str | None
    urgency: str | None
    priority: str | None
    hard_deadline: str | None
    url: str


class TodoQueryResult(BaseModel):
    items: list[TodoItem]
    has_more: bool


def _plain_text(prop: dict[str, Any]) -> str:
    return "".join(part.get("plain_text", "") for part in prop.get(prop["type"]) or [])


def _option_name(prop: dict[str, Any]) -> str | None:
    value = prop.get(prop["type"])
    return value.get("name") if value else None


def _date_start(prop: dict[str, Any]) -> str | None:
    value = prop.get("date")
    return value.get("start") if value else None


def to_item(page: dict[str, Any]) -> TodoItem:
    props = page["properties"]
    return TodoItem(
        page_id=page["id"],
        title=_plain_text(props[TODO_PROPS["title"]]),
        status=_option_name(props[TODO_PROPS["status"]]),
        project=_option_name(props[TODO_PROPS["project"]]),
        urgency=_option_name(props[TODO_PROPS["urgency"]]),
        priority=_option_name(props[TODO_PROPS["priority"]]),
        hard_deadline=_date_start(props[TODO_PROPS["deadline"]]),
        url=page["url"],
    )


class TodoService:
    def __init__(
        self,
        notion: NotionClient,
        todo_ds: str,
        schema: TodoSchema,
        clock: Callable[[], datetime] = taipei_now,
    ) -> None:
        self._notion = notion
        self._todo_ds = todo_ds
        self._schema = schema
        self._clock = clock

    async def query(
        self,
        project: str | None = None,
        due_within_days: int | None = None,
        include_done: bool = False,
        limit: int = 20,
    ) -> TodoQueryResult:
        filters: list[dict[str, Any]] = []
        if not include_done:
            done_name = self._schema.status.names[DONE_STATUS]
            filters.append({"property": TODO_PROPS["status"], "status": {"does_not_equal": done_name}})
        if project is not None:
            if project not in self._schema.project.names:
                raise TodoError(f"project must be one of: {', '.join(self._schema.project.names)}")
            filters.append({"property": TODO_PROPS["project"], "select": {"equals": self._schema.project.names[project]}})
        if due_within_days is not None:
            last_day = self._clock().astimezone(TAIPEI).date() + timedelta(days=due_within_days)
            filters.append({"property": TODO_PROPS["deadline"], "date": {"on_or_before": last_day.isoformat()}})
        body: dict[str, Any] = {
            "sorts": [
                {"property": TODO_PROPS["deadline"], "direction": "ascending"},
                {"timestamp": "created_time", "direction": "ascending"},
            ],
            "page_size": limit,
        }
        if len(filters) == 1:
            body["filter"] = filters[0]
        elif filters:
            body["filter"] = {"and": filters}
        result = await self._notion.query_data_source(self._todo_ds, body)
        items = [to_item(page) for page in result.get("results", [])]
        return TodoQueryResult(items=items, has_more=result.get("has_more", False))

    async def set_status(self, page_id: str, status: str) -> TodoItem:
        if status not in self._schema.status.ids:
            raise TodoError(f"status must be one of: {', '.join(self._schema.status.ids)}")
        page = await self._notion.retrieve_page(page_id)
        parent = page.get("parent", {})
        in_todo_list = parent.get("type") == "data_source_id" and compact_id(str(parent.get("data_source_id", ""))) == compact_id(self._todo_ds)
        if not in_todo_list:
            raise TodoError("page is not an item of the TODO List")
        status_value = {"status": {"id": self._schema.status.ids[status]}}
        updated = await self._notion.update_page_properties(page_id, {TODO_PROPS["status"]: status_value})
        return to_item(updated)
