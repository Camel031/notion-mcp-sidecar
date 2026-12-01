"""Resolve the fixed vocabularies to Notion option ids when the server starts.

Writing options by id means an unexpected value can never create a new option
in the user's database. Any missing property or option stops startup.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from notion_mcp_sidecar.options import (
    INBOX_PROPS,
    KIND_LABELS,
    PRIORITY_LABELS,
    PROJECT_LABELS,
    STATUS_LABELS,
    TODO_PROPS,
    URGENCY_LABELS,
)


class SchemaMismatch(Exception):
    """The Notion data source lacks a property or option the sidecar relies on."""


def normalize_label(name: str) -> str:
    """Drop leading symbols such as emoji and variation selectors, then casefold."""
    start = 0
    while start < len(name) and unicodedata.category(name[start])[0] not in ("L", "N"):
        start += 1
    return name[start:].strip().casefold()


@dataclass(frozen=True)
class OptionSet:
    ids: dict[str, str]
    names: dict[str, str]


@dataclass(frozen=True)
class InboxSchema:
    kind: OptionSet


@dataclass(frozen=True)
class TodoSchema:
    status: OptionSet
    project: OptionSet
    urgency: OptionSet
    priority: OptionSet


def _property(schema: Mapping[str, Any], name: str, expected_type: str) -> Mapping[str, Any]:
    properties = schema.get("properties", {})
    if name not in properties:
        raise SchemaMismatch(f"property {name!r} is missing")
    prop = properties[name]
    if prop.get("type") != expected_type:
        raise SchemaMismatch(f"property {name!r} has type {prop.get('type')!r}, expected {expected_type!r}")
    result: Mapping[str, Any] = prop
    return result


def resolve_options(schema: Mapping[str, Any], prop_name: str, prop_type: str, labels: Mapping[str, str]) -> OptionSet:
    prop = _property(schema, prop_name, prop_type)
    by_label: dict[str, Mapping[str, Any]] = {}
    duplicates: set[str] = set()
    for option in prop[prop_type]["options"]:
        label = normalize_label(option["name"])
        if label in by_label:
            duplicates.add(label)
        by_label[label] = option
    ids: dict[str, str] = {}
    names: dict[str, str] = {}
    missing: list[str] = []
    for key, label in labels.items():
        wanted = normalize_label(label)
        if wanted in duplicates:
            raise SchemaMismatch(f"property {prop_name!r} has more than one option matching {label!r}")
        option = by_label.get(wanted)
        if option is None:
            missing.append(label)
            continue
        ids[key] = option["id"]
        names[key] = option["name"]
    if missing:
        raise SchemaMismatch(f"property {prop_name!r} lacks options: {', '.join(missing)}")
    return OptionSet(ids=ids, names=names)


def resolve_inbox_schema(schema: Mapping[str, Any]) -> InboxSchema:
    _property(schema, INBOX_PROPS["title"], "title")
    _property(schema, INBOX_PROPS["raw"], "rich_text")
    _property(schema, INBOX_PROPS["captured_at"], "date")
    _property(schema, INBOX_PROPS["source_key"], "rich_text")
    _property(schema, INBOX_PROPS["todo"], "url")
    return InboxSchema(kind=resolve_options(schema, INBOX_PROPS["kind"], "select", KIND_LABELS))


def resolve_todo_schema(schema: Mapping[str, Any]) -> TodoSchema:
    _property(schema, TODO_PROPS["title"], "title")
    _property(schema, TODO_PROPS["deadline"], "date")
    _property(schema, TODO_PROPS["note"], "rich_text")
    return TodoSchema(
        status=resolve_options(schema, TODO_PROPS["status"], "status", STATUS_LABELS),
        project=resolve_options(schema, TODO_PROPS["project"], "select", PROJECT_LABELS),
        urgency=resolve_options(schema, TODO_PROPS["urgency"], "select", URGENCY_LABELS),
        priority=resolve_options(schema, TODO_PROPS["priority"], "select", PRIORITY_LABELS),
    )
