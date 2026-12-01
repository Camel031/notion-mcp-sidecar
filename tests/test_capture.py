import asyncio
from datetime import datetime, timezone

import pytest

from notion_mcp_sidecar.capture import CaptureError, CaptureRequest, CaptureService, dedup_key, rich_text
from notion_mcp_sidecar.clock import TAIPEI
from notion_mcp_sidecar.notion_api import NotionError
from notion_mcp_sidecar.notion_schema import resolve_inbox_schema, resolve_todo_schema
from fake_notion import INBOX_DS, TODO_DS, FakeNotion, inbox_schema_json, todo_schema_json

NOW = datetime(2026, 9, 18, 10, 30, tzinfo=TAIPEI)


def _service(fake: FakeNotion) -> CaptureService:
    return CaptureService(
        fake.client(),
        INBOX_DS,
        TODO_DS,
        resolve_inbox_schema(inbox_schema_json()),
        resolve_todo_schema(todo_schema_json()),
        clock=lambda: NOW,
    )


def _todo_request(**overrides: str | None) -> CaptureRequest:
    fields: dict[str, str | None] = {
        "title": "交工作成績",
        "raw_text": "記得下週三前交工作成績",
        "kind": "todo",
        "project": "工作",
        "due": "2026-09-23",
    }
    fields.update(overrides)
    return CaptureRequest.model_validate(fields)


def test_dedup_key_ignores_spacing_and_case_but_not_the_day() -> None:
    key = dedup_key("Buy  milk", NOW)
    assert key == dedup_key(" buy milk ", NOW)
    assert key.startswith("text:")
    assert len(key) == len("text:") + 32
    assert key != dedup_key("Buy milk", datetime(2026, 9, 19, 0, 5, tzinfo=TAIPEI))


def test_dedup_key_uses_the_taipei_calendar_day() -> None:
    one_am_taipei_as_utc = datetime(2026, 9, 18, 17, 0, tzinfo=timezone.utc)
    assert dedup_key("x", one_am_taipei_as_utc) == dedup_key("x", datetime(2026, 9, 19, 9, 0, tzinfo=TAIPEI))


def test_rich_text_splits_long_text_into_2000_character_chunks() -> None:
    parts = rich_text("a" * 4500)
    assert [len(part["text"]["content"]) for part in parts] == [2000, 2000, 500]
    assert rich_text("") == []


@pytest.mark.anyio
async def test_todo_creates_an_inbox_row_and_a_linked_todo(fake: FakeNotion) -> None:
    result = await _service(fake).capture(_todo_request())
    rows = fake.pages_in(INBOX_DS)
    todos = fake.pages_in(TODO_DS)
    assert len(rows) == 1
    assert len(todos) == 1
    row, todo = rows[0], todos[0]
    assert result.deduplicated is False
    assert result.todo_url == todo["url"]
    assert row["properties"]["Todo"]["url"] == todo["url"]
    assert row["properties"]["Kind"]["select"]["name"] == "Todo"
    assert row["properties"]["Captured At"]["date"] == {"start": "2026-09-18T10:30:00+08:00"}
    assert todo["properties"]["Project"]["select"]["name"] == "工作"
    assert todo["properties"]["Status"]["status"]["name"] == "Not Yet To Start"
    assert todo["properties"]["Hard deadline"]["date"] == {"start": "2026-09-23"}


@pytest.mark.anyio
async def test_note_creates_only_an_inbox_row(fake: FakeNotion) -> None:
    request = CaptureRequest(title="Mac mini 價格", raw_text="M6 教育價 40590", kind="note")
    result = await _service(fake).capture(request)
    assert len(fake.pages_in(INBOX_DS)) == 1
    assert fake.pages_in(TODO_DS) == []
    assert result.todo_url is None


@pytest.mark.anyio
async def test_same_message_three_times_gives_one_row_and_one_todo(fake: FakeNotion) -> None:
    service = _service(fake)
    results = [await service.capture(_todo_request()) for _ in range(3)]
    assert len(fake.pages_in(INBOX_DS)) == 1
    assert len(fake.pages_in(TODO_DS)) == 1
    assert [r.deduplicated for r in results] == [False, True, True]
    assert results[1].todo_url == results[0].todo_url


@pytest.mark.anyio
async def test_retry_after_a_failed_todo_completes_only_the_missing_half(fake: FakeNotion) -> None:
    service = _service(fake)
    fake.fail_create_once.add(TODO_DS)
    with pytest.raises(NotionError):
        await service.capture(_todo_request())
    rows = fake.pages_in(INBOX_DS)
    assert len(rows) == 1
    assert rows[0]["properties"]["Todo"]["url"] is None

    result = await service.capture(_todo_request())
    assert len(fake.pages_in(INBOX_DS)) == 1
    assert len(fake.pages_in(TODO_DS)) == 1
    assert result.deduplicated is True
    assert fake.pages_in(INBOX_DS)[0]["properties"]["Todo"]["url"] == result.todo_url


@pytest.mark.anyio
async def test_unknown_project_is_rejected_before_any_write(fake: FakeNotion) -> None:
    with pytest.raises(CaptureError, match="project"):
        await _service(fake).capture(_todo_request(project="研究研究"))
    assert fake.writes() == []
    assert "研究研究" not in fake.option_names(TODO_DS, "Project")


@pytest.mark.anyio
async def test_todo_without_project_is_rejected(fake: FakeNotion) -> None:
    with pytest.raises(CaptureError, match="project is required"):
        await _service(fake).capture(_todo_request(project=None))
    assert fake.writes() == []


@pytest.mark.anyio
@pytest.mark.parametrize("due", ["2026/09/23", "20260923", "2026-13-01"])
async def test_malformed_due_date_is_rejected(fake: FakeNotion, due: str) -> None:
    with pytest.raises(CaptureError, match="due"):
        await _service(fake).capture(_todo_request(due=due))
    assert fake.writes() == []


@pytest.mark.anyio
async def test_options_are_written_by_id_only(fake: FakeNotion) -> None:
    await _service(fake).capture(_todo_request(urgency="today", priority="高"))
    todo = fake.pages_in(TODO_DS)[0]
    assert todo["properties"]["Urgency"]["select"]["name"] == "\u2694\ufe0f Today"
    for _method, _path, body in fake.writes():
        for value in body.get("properties", {}).values():
            for key in ("select", "status"):
                if key in value and value[key] is not None:
                    assert set(value[key]) == {"id"}


@pytest.mark.anyio
async def test_concurrent_captures_of_one_message_create_one_row_and_one_todo(fake: FakeNotion) -> None:
    fake.delay = 0.01
    service = _service(fake)
    results = await asyncio.gather(*(service.capture(_todo_request()) for _ in range(3)))
    assert len(fake.pages_in(INBOX_DS)) == 1
    assert len(fake.pages_in(TODO_DS)) == 1
    assert sorted(result.deduplicated for result in results) == [False, True, True]
    assert len({result.inbox_page_id for result in results}) == 1
    assert len({result.todo_url for result in results}) == 1


@pytest.mark.anyio
async def test_failed_link_then_retry_reuses_the_todo_it_already_created(fake: FakeNotion) -> None:
    service = _service(fake)
    fake.fail_next_update = True
    with pytest.raises(NotionError):
        await service.capture(_todo_request())
    assert len(fake.pages_in(TODO_DS)) == 1
    assert fake.pages_in(INBOX_DS)[0]["properties"]["Todo"]["url"] is None

    result = await service.capture(_todo_request())
    todos = fake.pages_in(TODO_DS)
    assert len(todos) == 1
    assert result.deduplicated is True
    assert result.todo_page_id == todos[0]["id"]
    assert result.todo_url == todos[0]["url"]
    assert fake.pages_in(INBOX_DS)[0]["properties"]["Todo"]["url"] == todos[0]["url"]


@pytest.mark.anyio
async def test_todo_note_keeps_the_message_and_ends_with_the_dedup_marker(fake: FakeNotion) -> None:
    request = _todo_request()
    await _service(fake).capture(request)
    note = "".join(part["plain_text"] for part in fake.pages_in(TODO_DS)[0]["properties"]["Note"]["rich_text"])
    marker = f"[butler:{dedup_key(request.raw_text, NOW)}]"
    assert note.startswith(request.raw_text)
    assert note.endswith(marker)


@pytest.mark.anyio
async def test_marker_is_its_own_text_object_even_for_long_messages(fake: FakeNotion) -> None:
    request = _todo_request(raw_text="長" * 1990)
    await _service(fake).capture(request)
    parts = fake.pages_in(TODO_DS)[0]["properties"]["Note"]["rich_text"]
    assert parts[-1]["plain_text"] == f"[butler:{dedup_key(request.raw_text, NOW)}]"
    assert "".join(part["plain_text"] for part in parts[:-1]) == request.raw_text + "\n\n"
