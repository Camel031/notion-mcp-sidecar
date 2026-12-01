import httpx
import pytest

from notion_mcp_sidecar.notion_api import BASE_URL, NOTION_VERSION, NotionError
from fake_notion import INBOX_DS, TODO_DS, FakeNotion


@pytest.mark.anyio
async def test_unknown_select_name_is_added_to_the_schema_like_real_notion(fake: FakeNotion) -> None:
    before = len(fake.option_names(TODO_DS, "Project"))
    await fake.client().create_page(TODO_DS, {"Task": {"title": [{"text": {"content": "x"}}]}, "Project": {"select": {"name": "brand new"}}})
    assert len(fake.option_names(TODO_DS, "Project")) == before + 1


@pytest.mark.anyio
async def test_unknown_select_id_is_rejected(fake: FakeNotion) -> None:
    with pytest.raises(NotionError) as info:
        await fake.client().create_page(TODO_DS, {"Project": {"select": {"id": "no-such-id"}}})
    assert info.value.code == "validation_error"


@pytest.mark.anyio
async def test_page_update_rejects_keys_other_than_properties_as_a_tripwire(fake: FakeNotion) -> None:
    client = fake.client()
    page = await client.create_page(TODO_DS, {"Task": {"title": [{"text": {"content": "x"}}]}})
    response = fake.handle_patch_for_test(page["id"], {"properties": {}, "in_trash": True})
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"


@pytest.mark.anyio
async def test_unknown_status_name_is_rejected_not_added(fake: FakeNotion) -> None:
    before = fake.option_names(TODO_DS, "Status")
    with pytest.raises(NotionError) as info:
        await fake.client().create_page(TODO_DS, {"Status": {"status": {"name": "Brand New"}}})
    assert info.value.code == "validation_error"
    assert fake.option_names(TODO_DS, "Status") == before


def test_writes_include_every_request_that_is_not_a_read(fake: FakeNotion) -> None:
    headers = {"Notion-Version": NOTION_VERSION}
    fake.handle(httpx.Request("GET", f"{BASE_URL}data_sources/{TODO_DS}", headers=headers))
    fake.handle(httpx.Request("POST", f"{BASE_URL}data_sources/{TODO_DS}/query", headers=headers, json={}))
    fake.handle(httpx.Request("DELETE", f"{BASE_URL}blocks/0123456789abcdef0123456789abcdef", headers=headers))
    assert [(method, path) for method, path, _body in fake.writes()] == [
        ("DELETE", "blocks/0123456789abcdef0123456789abcdef")
    ]


@pytest.mark.anyio
async def test_rich_text_contains_filter(fake: FakeNotion) -> None:
    client = fake.client()
    await client.create_page(INBOX_DS, {"Raw": {"rich_text": [{"text": {"content": "alpha [marker] omega"}}]}})
    await client.create_page(INBOX_DS, {"Raw": {"rich_text": [{"text": {"content": "nothing here"}}]}})
    result = await client.query_data_source(INBOX_DS, {"filter": {"property": "Raw", "rich_text": {"contains": "[marker]"}}})
    assert len(result["results"]) == 1
    assert result["results"][0]["properties"]["Raw"]["rich_text"][0]["plain_text"] == "alpha [marker] omega"


@pytest.mark.anyio
async def test_fail_next_update_fails_exactly_once(fake: FakeNotion) -> None:
    client = fake.client()
    page = await client.create_page(TODO_DS, {"Task": {"title": [{"text": {"content": "x"}}]}})
    fake.fail_next_update = True
    with pytest.raises(NotionError) as info:
        await client.update_page_properties(page["id"], {"Task": {"title": [{"text": {"content": "y"}}]}})
    assert info.value.status == 500
    assert fake.pages[page["id"]]["properties"]["Task"]["title"][0]["plain_text"] == "x"
    await client.update_page_properties(page["id"], {"Task": {"title": [{"text": {"content": "y"}}]}})
    assert fake.pages[page["id"]]["properties"]["Task"]["title"][0]["plain_text"] == "y"


@pytest.mark.anyio
async def test_timestamp_sorts_are_ignored_and_creation_order_kept(fake: FakeNotion) -> None:
    client = fake.client()
    for title in ("first", "second"):
        await client.create_page(TODO_DS, {"Task": {"title": [{"text": {"content": title}}]}})
    body = {"sorts": [{"timestamp": "created_time", "direction": "ascending"}]}
    result = await client.query_data_source(TODO_DS, body)
    titles = [page["properties"]["Task"]["title"][0]["plain_text"] for page in result["results"]]
    assert titles == ["first", "second"]


@pytest.mark.anyio
async def test_timestamp_sorts_other_than_a_final_ascending_created_time_are_refused(fake: FakeNotion) -> None:
    client = fake.client()
    for sorts in (
        [{"timestamp": "created_time", "direction": "descending"}],
        [{"timestamp": "last_edited_time", "direction": "ascending"}],
        [{"timestamp": "created_time", "direction": "ascending"}, {"property": "Task", "direction": "ascending"}],
    ):
        with pytest.raises(AssertionError):
            await client.query_data_source(TODO_DS, {"sorts": sorts})
