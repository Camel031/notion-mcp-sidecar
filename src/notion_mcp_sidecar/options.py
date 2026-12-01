"""Fixed vocabularies shown to the model, and the Notion option labels they map to.

Project and priority values are Notion option names used as-is; edit them to
match your own database. Urgency,
status and kind use stable English keys; their labels are matched against
Notion option names after leading symbols such as emoji are removed
(see notion_schema.normalize_label). Every label is verified against the live
data source when the server starts.
"""

from __future__ import annotations

from typing import Final, Literal, get_args

Kind = Literal["todo", "note", "question"]
Urgency = Literal["today", "this_week", "next_week", "watchlist", "another_day", "finished"]
Status = Literal["not_yet_to_start", "not_started", "in_progress", "pending_check", "done"]
Project = Literal[
    "工作",
    "學業",
    "研究",
    "專案",
    "生活",
    "健康",
    "財務",
    "其他",
]
Priority = Literal["高", "中", "低", "擱置"]

KIND_LABELS: Final[dict[str, str]] = {"todo": "Todo", "note": "Note", "question": "Question"}
URGENCY_LABELS: Final[dict[str, str]] = {
    "today": "Today",
    "this_week": "This week",
    "next_week": "Next Week",
    "watchlist": "Watchlist",
    "another_day": "Another day",
    "finished": "Finished",
}
STATUS_LABELS: Final[dict[str, str]] = {
    "not_yet_to_start": "Not Yet To Start",
    "not_started": "Not Started",
    "in_progress": "In progress",
    "pending_check": "Pending Check",
    "done": "Done",
}
PROJECT_LABELS: Final[dict[str, str]] = {name: name for name in get_args(Project)}
PRIORITY_LABELS: Final[dict[str, str]] = {name: name for name in get_args(Priority)}

DEFAULT_TODO_STATUS: Final = "not_yet_to_start"
DONE_STATUS: Final = "done"

TODO_PROPS: Final[dict[str, str]] = {
    "title": "Task",
    "status": "Status",
    "urgency": "Urgency",
    "priority": "Priority",
    "project": "Project",
    "deadline": "Hard deadline",
    "note": "Note",
}
INBOX_PROPS: Final[dict[str, str]] = {
    "title": "Name",
    "kind": "Kind",
    "raw": "Raw",
    "captured_at": "Captured At",
    "source_key": "Source Key",
    "todo": "Todo",
}
