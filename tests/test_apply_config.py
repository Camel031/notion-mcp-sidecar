from pathlib import Path
from types import SimpleNamespace

from apply_config import DISABLED_TOOLSETS, backup_path, deep_merge, quote_strings, mode_settings

DANGEROUS = ("terminal", "file", "code_execution", "browser", "computer_use", "skills", "delegation", "cronjob")


def test_deep_merge_keeps_unrelated_keys_and_replaces_lists() -> None:
    target = {"agent": {"max_turns": 60, "disabled_toolsets": ["old"]}, "model": {"provider": "example-provider"}}
    deep_merge(target, {"agent": {"disabled_toolsets": ["terminal"]}})
    assert target == {"agent": {"max_turns": 60, "disabled_toolsets": ["terminal"]}, "model": {"provider": "example-provider"}}


def test_deep_merge_updates_existing_lists_in_place() -> None:
    existing = ["old"]
    target = {"platform_toolsets": {"cli": existing}}
    deep_merge(target, {"platform_toolsets": {"cli": ["clarify", "web"]}})
    assert target["platform_toolsets"]["cli"] is existing
    assert existing == ["clarify", "web"]


class _SeqWithComments(list[str]):
    """Stands in for ruamel's CommentedSeq, which keeps comments in ca.items keyed by index."""

    def __init__(self, items: list[str]) -> None:
        super().__init__(items)
        self.ca = SimpleNamespace(items={})


def test_deep_merge_moves_a_trailing_comment_to_the_new_last_item() -> None:
    seq = _SeqWithComments(["memory", "todo", "session_search"])
    seq.ca.items[2] = "comment block"
    target = {"platform_toolsets": {"cron": seq}}
    deep_merge(target, {"platform_toolsets": {"cron": ["memory", "todo", "session_search", "sidecar"]}})
    assert list(seq) == ["memory", "todo", "session_search", "sidecar"]
    assert seq.ca.items == {3: "comment block"}


def test_quote_strings_wraps_every_string_value() -> None:
    wrapped = quote_strings({"a": "off", "b": [1, "x"], "c": {"d": True}}, lambda text: f"<{text}>")
    assert wrapped == {"a": "<off>", "b": [1, "<x>"], "c": {"d": True}}


def test_backup_path_never_overwrites_an_earlier_backup(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    first = backup_path(config, "20260918-150000")
    first.write_text("original", encoding="utf-8")
    second = backup_path(config, "20260918-150000")
    assert first.name == "config.yaml.bak-20260918-150000"
    assert second.name == "config.yaml.bak-20260918-150000-1"


def test_deep_merge_does_not_share_list_objects_between_platforms() -> None:
    settings = mode_settings("sidecar")
    settings["platform_toolsets"]["line"].append("extra")
    assert "extra" not in settings["platform_toolsets"]["cli"]


def test_base_mode_has_no_sidecar() -> None:
    settings = mode_settings("base")
    assert "mcp_servers" not in settings
    for platform in ("line", "cli", "cron"):
        assert "sidecar" not in settings["platform_toolsets"][platform]
    assert "notion_inbox_add" not in settings["agent"]["system_prompt"]


def test_sidecar_mode_adds_sidecar_everywhere() -> None:
    settings = mode_settings("sidecar")
    for platform in ("line", "cli", "cron"):
        assert "sidecar" in settings["platform_toolsets"][platform]
    sidecar = settings["mcp_servers"]["sidecar"]
    assert sidecar["url"] == "http://127.0.0.1:8721/mcp"
    assert sidecar["headers"] == {"Authorization": "Bearer ${env:SIDECAR_TOKEN}"}
    assert sidecar["tools"]["include"] == ["notion_inbox_add", "notion_todo_query", "notion_todo_set_status"]
    assert sidecar["tools"]["resources"] is False
    assert sidecar["tools"]["prompts"] is False
    assert "notion_inbox_add" in settings["agent"]["system_prompt"]


def test_dangerous_toolsets_are_disabled_and_never_exposed() -> None:
    for mode in ("base", "sidecar"):
        settings = mode_settings(mode)
        for name in DANGEROUS:
            assert name in DISABLED_TOOLSETS
            for platform in ("line", "cli", "cron"):
                assert name not in settings["platform_toolsets"][platform]


def test_line_display_settings_protect_the_reply_token() -> None:
    settings = mode_settings("base")
    assert settings["display"]["interim_assistant_messages"] is False
    assert settings["display"]["platforms"]["line"]["tool_progress"] == "off"


def test_updates_are_not_checked_and_timezone_is_taipei() -> None:
    settings = mode_settings("base")
    assert settings["updates"] == {"check": False}
    assert settings["timezone"] == "Asia/Taipei"


def test_backup_name_follows_the_config_file_name(tmp_path: Path) -> None:
    assert backup_path(tmp_path / "hermes.yaml", "20260918-150000").name == "hermes.yaml.bak-20260918-150000"


def test_backup_counter_follows_the_config_file_name(tmp_path: Path) -> None:
    config = tmp_path / "hermes.yaml"
    backup_path(config, "20260918-150000").write_text("original", encoding="utf-8")
    assert backup_path(config, "20260918-150000").name == "hermes.yaml.bak-20260918-150000-1"
