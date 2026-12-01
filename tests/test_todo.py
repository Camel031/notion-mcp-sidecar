from datetime import datetime
from typing import Any

import pytest

from notion_mcp_sidecar.clock import TAIPEI
from notion_mcp_sidecar.notion_schema import resolve_todo_schema
from notion_mcp_sidecar.todo import TodoError, TodoService
from fake_notion import INBOX_DS, TODO_DS, FakeNotion, todo_schema_json

NOW = datetime(2026, 9, 18, 10, 30, tzinfo=TAIPEI)
SCHEMA = resolve_todo_schema(todo_schema_json())


def _service(fake: FakeNotion) -> TodoService:
    return TodoService(fake.client(), TODO_DS, SCHEMA, clock=lambda: NOW)


async def _seed(fake: FakeNotion, title: str, project: str, status: str, deadline: str | None = None) -> str:
    properties: dict[str, Any] = {
        "Task": {"title": [{"text": {"content": title}}]},
        "Project": {"select": {"id": SCHEMA.project.ids[project]}},
        "Status": {"status": {"id": SCHEMA.status.ids[status]}},
    }
    if deadline is not None:
        properties["Hard deadline"] = {"date": {"start": deadline}}
    page = await fake.client().create_page(TODO_DS, properties)
    page_id: str = page["id"]
    return page_id


@pytest.mark.anyio
async def test_query_hides_done_items_and_sorts_by_deadline(fake: FakeNotion) -> None:
    await _seed(fake, "later", "工作", "not_yet_to_start", "2026-10-30")
    await _seed(fake, "sooner", "工作", "in_progress", "2026-09-20")
    await _seed(fake, "undated", "研究", "not_started")
    await _seed(fake, "finished", "工作", "done", "2026-09-19")
    items = (await _service(fake).query()).items
    assert [item.title for item in items] == ["sooner", "later", "undated"]
    assert items[0].status == "In progress"
    assert items[0].hard_deadline == "2026-09-20"


@pytest.mark.anyio
async def test_query_can_include_done_items(fake: FakeNotion) -> None:
    await _seed(fake, "finished", "工作", "done", "2026-09-19")
    items = (await _service(fake).query(include_done=True)).items
    assert [item.title for item in items] == ["finished"]


@pytest.mark.anyio
async def test_query_filters_by_project(fake: FakeNotion) -> None:
    await _seed(fake, "ta", "工作", "not_yet_to_start")
    await _seed(fake, "sinica", "研究", "not_yet_to_start")
    items = (await _service(fake).query(project="研究")).items
    assert [item.title for item in items] == ["sinica"]


@pytest.mark.anyio
async def test_query_limits_to_items_due_within_n_days(fake: FakeNotion) -> None:
    await _seed(fake, "soon", "工作", "not_yet_to_start", "2026-09-20")
    await _seed(fake, "far", "工作", "not_yet_to_start", "2026-10-30")
    items = (await _service(fake).query(due_within_days=7)).items
    assert [item.title for item in items] == ["soon"]


@pytest.mark.anyio
async def test_query_rejects_an_unknown_project(fake: FakeNotion) -> None:
    with pytest.raises(TodoError, match="project"):
        await _service(fake).query(project="不存在")


@pytest.mark.anyio
async def test_set_status_updates_only_the_status(fake: FakeNotion) -> None:
    page_id = await _seed(fake, "ta", "工作", "not_yet_to_start")
    item = await _service(fake).set_status(page_id, "done")
    assert item.status == "Done"
    patches = [body for method, _path, body in fake.requests if method == "PATCH"]
    assert patches == [{"properties": {"Status": {"status": {"id": SCHEMA.status.ids["done"]}}}}]


@pytest.mark.anyio
async def test_set_status_refuses_pages_outside_the_todo_list(fake: FakeNotion) -> None:
    inbox_page = await fake.client().create_page(INBOX_DS, {"Name": {"title": [{"text": {"content": "x"}}]}})
    with pytest.raises(TodoError, match="not an item of the TODO List"):
        await _service(fake).set_status(inbox_page["id"], "done")
    assert [method for method, _path, _body in fake.requests if method == "PATCH"] == []


@pytest.mark.anyio
async def test_set_status_rejects_an_unknown_status(fake: FakeNotion) -> None:
    page_id = await _seed(fake, "ta", "工作", "not_yet_to_start")
    with pytest.raises(TodoError, match="status"):
        await _service(fake).set_status(page_id, "archived_forever")


@pytest.mark.anyio
async def test_query_reports_when_more_items_exist(fake: FakeNotion) -> None:
    for index in range(3):
        await _seed(fake, f"item {index}", "工作", "not_yet_to_start", f"2026-09-2{index}")
    result = await _service(fake).query(limit=2)
    assert [item.title for item in result.items] == ["item 0", "item 1"]
    assert result.has_more is True
    assert (await _service(fake).query(limit=5)).has_more is False


@pytest.mark.anyio
async def test_query_breaks_ties_by_creation_time(fake: FakeNotion) -> None:
    await _service(fake).query()
    _method, _path, body = [entry for entry in fake.requests if entry[1].endswith("/query")][-1]
    assert body["sorts"] == [
        {"property": "Hard deadline", "direction": "ascending"},
        {"timestamp": "created_time", "direction": "ascending"},
    ]


@pytest.mark.anyio
async def test_query_with_exactly_limit_items_has_no_more(fake: FakeNotion) -> None:
    for index in range(3):
        await _seed(fake, f"item {index}", "工作", "not_yet_to_start", f"2026-09-2{index}")
    result = await _service(fake).query(limit=3)
    assert len(result.items) == 3
    assert result.has_more is False
