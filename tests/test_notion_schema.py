import pytest

from notion_mcp_sidecar.notion_schema import SchemaMismatch, normalize_label, resolve_inbox_schema, resolve_todo_schema
from fake_notion import inbox_schema_json, todo_schema_json


def test_normalize_label_drops_leading_emoji_and_variation_selector() -> None:
    assert normalize_label("\u2694\ufe0f Today") == "today"
    assert normalize_label("\U0001f644 Another day") == "another day"
    assert normalize_label("Not Yet To Start") == "not yet to start"
    assert normalize_label("研究") == "研究"


def test_resolve_todo_schema_maps_keys_to_option_ids() -> None:
    schema = resolve_todo_schema(todo_schema_json())
    assert schema.urgency.ids["today"] == "ur-1"
    assert schema.urgency.names["today"] == "\u2694\ufe0f Today"
    assert schema.status.ids["done"] == "st-4"
    assert schema.status.names["done"] == "Done"
    assert len(schema.project.ids) == 8
    assert schema.project.names["研究"] == "研究"
    assert schema.priority.ids["擱置"] == "pr-3"


def test_resolve_inbox_schema_maps_kinds() -> None:
    schema = resolve_inbox_schema(inbox_schema_json())
    assert schema.kind.ids == {"todo": "kd-0", "note": "kd-1", "question": "kd-2"}


def test_missing_option_is_reported_by_name() -> None:
    raw = todo_schema_json()
    options = raw["properties"]["Project"]["select"]["options"]
    raw["properties"]["Project"]["select"]["options"] = [o for o in options if o["name"] != "工作"]
    with pytest.raises(SchemaMismatch, match="工作"):
        resolve_todo_schema(raw)


def test_wrong_property_type_is_reported() -> None:
    raw = inbox_schema_json()
    raw["properties"]["Todo"]["type"] = "rich_text"
    with pytest.raises(SchemaMismatch, match="Todo"):
        resolve_inbox_schema(raw)


def test_missing_property_is_reported() -> None:
    raw = todo_schema_json()
    del raw["properties"]["Hard deadline"]
    with pytest.raises(SchemaMismatch, match="Hard deadline"):
        resolve_todo_schema(raw)


def test_ambiguous_labels_are_refused() -> None:
    raw = todo_schema_json()
    raw["properties"]["Urgency"]["select"]["options"].append({"id": "dup", "name": "Today", "color": "default", "description": None})
    with pytest.raises(SchemaMismatch, match="more than one"):
        resolve_todo_schema(raw)
