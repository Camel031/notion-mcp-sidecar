from datetime import timedelta
from typing import get_args

from notion_mcp_sidecar.clock import taipei_now
from notion_mcp_sidecar.options import (
    DEFAULT_TODO_STATUS,
    DONE_STATUS,
    KIND_LABELS,
    PRIORITY_LABELS,
    PROJECT_LABELS,
    STATUS_LABELS,
    URGENCY_LABELS,
    Kind,
    Priority,
    Project,
    Status,
    Urgency,
)


def test_every_vocabulary_key_has_exactly_one_label() -> None:
    pairs = (
        (Kind, KIND_LABELS),
        (Urgency, URGENCY_LABELS),
        (Status, STATUS_LABELS),
        (Project, PROJECT_LABELS),
        (Priority, PRIORITY_LABELS),
    )
    for literal, labels in pairs:
        assert list(labels) == list(get_args(literal))


def test_project_vocabulary_matches_the_notion_inventory() -> None:
    projects = get_args(Project)
    assert len(projects) == 8
    assert "研究" in projects
    assert "其他" in projects


def test_default_and_done_statuses_are_in_the_vocabulary() -> None:
    assert DEFAULT_TODO_STATUS in get_args(Status)
    assert DONE_STATUS in get_args(Status)


def test_clock_is_utc_plus_eight() -> None:
    assert taipei_now().utcoffset() == timedelta(hours=8)
