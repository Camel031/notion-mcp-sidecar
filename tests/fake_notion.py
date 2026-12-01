"""In-memory stand-in for the parts of the Notion API that the sidecar uses.

It mirrors a behaviour that matters for the sidecar's safety checks:
writing a select value by an unknown name adds that option to the schema.

This fake is deliberately stricter than the real Notion API in one place:
page updates here only accept properties. The real API actually accepts
keys such as in_trash and is_locked too, so this is a tripwire meant to
make any such attempt fail loudly in a test, not a description of what
Notion itself does.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, get_args

import httpx

from notion_mcp_sidecar.notion_api import BASE_URL, NOTION_VERSION, NotionClient, compact_id
from notion_mcp_sidecar.options import Priority, Project

TODO_DS = "a1b2c3d4e5f6471893a4b5c6d7e8f901"
INBOX_DS = "11111111111111111111111111111111"

URGENCY_NAMES = [
    "\U0001f4dd Finished",
    "\u2694\ufe0f Today",
    "\U0001f552 This week",
    "\U0001f4c5 Next Week",
    "\U0001f440 Watchlist",
    "\U0001f644 Another day",
]
STATUS_NAMES = ["Not Yet To Start", "Pending Check", "In progress", "Not Started", "Done"]


def _options(names: list[str], prefix: str) -> list[dict[str, Any]]:
    return [
        {"id": f"{prefix}-{index}", "name": name, "color": "default", "description": None}
        for index, name in enumerate(names)
    ]


def _prop(prop_id: str, name: str, prop_type: str, config: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"id": prop_id, "name": name, "description": None, "type": prop_type, prop_type: config if config is not None else {}}


def todo_schema_json() -> dict[str, Any]:
    groups = [
        {"id": "g-todo", "name": "To-do", "color": "gray", "option_ids": ["st-0"]},
        {"id": "g-doing", "name": "In progress", "color": "blue", "option_ids": ["st-1", "st-2", "st-3"]},
        {"id": "g-done", "name": "Complete", "color": "green", "option_ids": ["st-4"]},
    ]
    properties = [
        _prop("title", "Task", "title"),
        _prop("st", "Status", "status", {"options": _options(STATUS_NAMES, "st"), "groups": groups}),
        _prop("ur", "Urgency", "select", {"options": _options(URGENCY_NAMES, "ur")}),
        _prop("pr", "Priority", "select", {"options": _options(list(get_args(Priority)), "pr")}),
        _prop("pj", "Project", "select", {"options": _options(list(get_args(Project)), "pj")}),
        _prop("hd", "Hard deadline", "date"),
        _prop("nt", "Note", "rich_text"),
    ]
    return {"object": "data_source", "id": TODO_DS, "properties": {p["name"]: p for p in properties}}


def inbox_schema_json() -> dict[str, Any]:
    properties = [
        _prop("title", "Name", "title"),
        _prop("kd", "Kind", "select", {"options": _options(["Todo", "Note", "Question"], "kd")}),
        _prop("rw", "Raw", "rich_text"),
        _prop("ca", "Captured At", "date"),
        _prop("sk", "Source Key", "rich_text"),
        _prop("td", "Todo", "url"),
    ]
    return {"object": "data_source", "id": INBOX_DS, "properties": {p["name"]: p for p in properties}}


def _error(status: int, code: str, message: str) -> httpx.Response:
    headers = {"Retry-After": "0"} if status == 429 else {}
    return httpx.Response(status, headers=headers, json={"object": "error", "status": status, "code": code, "message": message})


def _empty(prop: dict[str, Any]) -> dict[str, Any]:
    prop_type = prop["type"]
    value: Any = [] if prop_type in ("title", "rich_text") else None
    return {"id": prop["id"], "type": prop_type, prop_type: value}


def _sort_key(page: dict[str, Any], prop_name: str) -> tuple[bool, str]:
    value = page["properties"][prop_name].get("date")
    start = value.get("start") if value else None
    return (start is None, start or "")


def _matches(page: dict[str, Any], flt: dict[str, Any] | None) -> bool:
    if flt is None:
        return True
    if "and" in flt:
        return all(_matches(page, part) for part in flt["and"])
    if "or" in flt:
        return any(_matches(page, part) for part in flt["or"])
    prop = page["properties"][flt["property"]]
    prop_type = prop["type"]
    if "rich_text" in flt or "title" in flt:
        condition = flt.get("rich_text") or flt.get("title")
        text = "".join(item["plain_text"] for item in prop[prop_type])
        if "equals" in condition:
            return text == condition["equals"]
        if "contains" in condition:
            return condition["contains"] in text
        raise AssertionError(f"fake does not support filter {flt}")
    if "select" in flt or "status" in flt:
        condition = flt.get("select") or flt.get("status")
        current = prop[prop_type]["name"] if prop[prop_type] else None
        if "equals" in condition:
            return current == condition["equals"]
        if "does_not_equal" in condition:
            return current != condition["does_not_equal"]
    if "date" in flt:
        start = prop["date"]["start"] if prop["date"] else None
        return start is not None and start[:10] <= flt["date"]["on_or_before"][:10]
    raise AssertionError(f"fake does not support filter {flt}")


class FakeNotion:
    def __init__(self) -> None:
        self.schemas: dict[str, dict[str, Any]] = {TODO_DS: todo_schema_json(), INBOX_DS: inbox_schema_json()}
        self.pages: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[str, str, Any]] = []
        self.fail_create_once: set[str] = set()
        self.fail_next_update: bool = False
        self.delay: float = 0.0
        self._counter = 0

    def client(self) -> NotionClient:
        async def _handle(request: httpx.Request) -> httpx.Response:
            if self.delay > 0:
                await asyncio.sleep(self.delay)
            return self.handle(request)

        http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(_handle))
        return NotionClient("test-token", http=http)

    def pages_in(self, data_source_id: str) -> list[dict[str, Any]]:
        wanted = compact_id(data_source_id)
        return [page for page in self.pages.values() if page["parent"]["data_source_id"] == wanted]

    def option_names(self, data_source_id: str, prop_name: str) -> list[str]:
        prop = self.schemas[compact_id(data_source_id)]["properties"][prop_name]
        return [option["name"] for option in prop[prop["type"]]["options"]]

    def writes(self) -> list[tuple[str, str, Any]]:
        return [entry for entry in self.requests if entry[0] != "GET" and not entry[1].endswith("/query")]

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path.removeprefix("/v1/")
        self.requests.append((request.method, path, body))
        if request.headers.get("Notion-Version") != NOTION_VERSION:
            return _error(400, "missing_version", "Notion-Version header is required")
        parts = path.split("/")
        if parts[0] == "data_sources" and len(parts) == 2 and request.method == "GET":
            schema = self.schemas.get(compact_id(parts[1]))
            return httpx.Response(200, json=schema) if schema else _error(404, "object_not_found", "not shared")
        if parts[0] == "data_sources" and len(parts) == 3 and parts[2] == "query" and request.method == "POST":
            return self._query(compact_id(parts[1]), body or {})
        if path == "pages" and request.method == "POST":
            return self._create(body or {})
        if parts[0] == "pages" and len(parts) == 2:
            page = self.pages.get(compact_id(parts[1]))
            if page is None:
                return _error(404, "object_not_found", "not shared")
            if request.method == "GET":
                return httpx.Response(200, json=page)
            if request.method == "PATCH":
                return self._update(page, body or {})
        return _error(400, "invalid_request_url", f"unsupported {request.method} {path}")

    def _query(self, data_source_id: str, body: dict[str, Any]) -> httpx.Response:
        if data_source_id not in self.schemas:
            return _error(404, "object_not_found", "not shared")
        results = [page for page in self.pages_in(data_source_id) if _matches(page, body.get("filter"))]
        sorts = body.get("sorts", [])
        for index, sort in enumerate(sorts):
            if "timestamp" in sort and (
                sort != {"timestamp": "created_time", "direction": "ascending"} or index != len(sorts) - 1
            ):
                raise AssertionError(f"fake does not support sort {sort}")
        for sort in reversed(sorts):
            if "timestamp" in sort:
                continue
            results.sort(key=lambda page: _sort_key(page, sort["property"]), reverse=sort.get("direction") == "descending")
        size = int(body.get("page_size", 100))
        payload = {"object": "list", "type": "page_or_data_source", "results": results[:size], "has_more": len(results) > size, "next_cursor": None}
        return httpx.Response(200, json=payload)

    def _create(self, body: dict[str, Any]) -> httpx.Response:
        data_source_id = compact_id(body.get("parent", {}).get("data_source_id", ""))
        schema = self.schemas.get(data_source_id)
        if schema is None:
            return _error(404, "object_not_found", "parent not shared")
        if data_source_id in self.fail_create_once:
            self.fail_create_once.discard(data_source_id)
            return _error(500, "internal_server_error", "injected failure")
        self._counter += 1
        page_id = f"{self._counter:032x}"
        page: dict[str, Any] = {
            "object": "page",
            "id": page_id,
            "url": f"https://app.notion.com/p/{page_id}",
            "parent": {"type": "data_source_id", "data_source_id": data_source_id, "database_id": "d" * 32},
            "properties": {name: _empty(prop) for name, prop in schema["properties"].items()},
        }
        error = self._apply(page, schema, body.get("properties", {}))
        if error is not None:
            return error
        self.pages[page_id] = page
        return httpx.Response(200, json=page)

    def _update(self, page: dict[str, Any], body: dict[str, Any]) -> httpx.Response:
        extra = sorted(set(body) - {"properties"})
        if extra:
            return _error(400, "validation_error", f"unexpected keys in page update: {extra}")
        if self.fail_next_update:
            self.fail_next_update = False
            return _error(500, "internal_server_error", "injected failure")
        schema = self.schemas[page["parent"]["data_source_id"]]
        error = self._apply(page, schema, body.get("properties", {}))
        return error if error is not None else httpx.Response(200, json=page)

    def _apply(self, page: dict[str, Any], schema: dict[str, Any], properties: dict[str, Any]) -> httpx.Response | None:
        for name, value in properties.items():
            prop = schema["properties"].get(name)
            if prop is None:
                return _error(400, "validation_error", f"{name} is not a property that exists")
            prop_type = prop["type"]
            if prop_type in ("title", "rich_text"):
                page["properties"][name][prop_type] = [
                    {"type": "text", "text": {"content": item["text"]["content"]}, "plain_text": item["text"]["content"]}
                    for item in value[prop_type]
                ]
            elif prop_type in ("select", "status"):
                chosen = value[prop_type]
                if chosen is None:
                    page["properties"][name][prop_type] = None
                    continue
                option = self._find_option(prop, chosen)
                if option is None:
                    return _error(400, "validation_error", f"unknown option for {name}: {chosen}")
                page["properties"][name][prop_type] = {"id": option["id"], "name": option["name"], "color": option["color"]}
            elif prop_type in ("date", "url"):
                page["properties"][name][prop_type] = value[prop_type]
            else:
                return _error(400, "validation_error", f"fake does not support {prop_type}")
        return None

    @staticmethod
    def _find_option(prop: dict[str, Any], chosen: dict[str, Any]) -> dict[str, Any] | None:
        prop_type = prop["type"]
        options: list[dict[str, Any]] = prop[prop_type]["options"]
        if "id" in chosen:
            return next((option for option in options if option["id"] == chosen["id"]), None)
        match = next((option for option in options if option["name"] == chosen.get("name")), None)
        if match is None and prop_type == "select":
            match = {"id": f"auto-{len(options)}", "name": chosen["name"], "color": "default", "description": None}
            options.append(match)
        return match

    def handle_patch_for_test(self, page_id: str, body: dict[str, Any]) -> httpx.Response:
        """Send an arbitrary update body; NotionClient deliberately cannot."""
        return self._update(self.pages[page_id], body)
