import errno
from pathlib import Path
from typing import NoReturn

import pytest

from notion_mcp_sidecar.config import ConfigError, load_settings, parse_env_file

VALID = "SIDECAR_TOKEN=abc\nNOTION_TOKEN=ntn_x\nNOTION_INBOX_DS_ID=inbox\nNOTION_TODO_DS_ID=todo\n"


def test_parse_env_file_skips_comments_blank_lines_and_strips_quotes() -> None:
    values = parse_env_file("# comment\n\nA=1\nB = \"two\"\nC='three'\nD=x=y\n")
    assert values == {"A": "1", "B": "two", "C": "three", "D": "x=y"}


def test_parse_env_file_rejects_lines_without_equals() -> None:
    with pytest.raises(ConfigError, match="line 1"):
        parse_env_file("NOT_A_PAIR\n")


def test_load_settings_reads_required_keys_and_defaults(tmp_path: Path) -> None:
    path = tmp_path / "sidecar.env"
    path.write_text(VALID, encoding="utf-8")
    settings = load_settings(path)
    assert settings.sidecar_token == "abc"
    assert settings.notion_token == "ntn_x"
    assert settings.notion_inbox_ds_id == "inbox"
    assert settings.notion_todo_ds_id == "todo"
    assert settings.host == "127.0.0.1"
    assert settings.port == 8721


def test_load_settings_accepts_a_byte_order_mark(tmp_path: Path) -> None:
    path = tmp_path / "sidecar.env"
    path.write_text("﻿" + VALID, encoding="utf-8")
    assert load_settings(path).sidecar_token == "abc"


def test_load_settings_names_missing_keys(tmp_path: Path) -> None:
    path = tmp_path / "sidecar.env"
    path.write_text("SIDECAR_TOKEN=abc\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="NOTION_TOKEN"):
        load_settings(path)


def test_load_settings_refuses_a_non_loopback_host(tmp_path: Path) -> None:
    path = tmp_path / "sidecar.env"
    path.write_text(VALID + "SIDECAR_HOST=0.0.0.0\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="loopback"):
        load_settings(path)


def test_load_settings_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "missing.env")


def test_load_settings_honours_the_env_var_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "elsewhere.env"
    path.write_text(VALID, encoding="utf-8")
    monkeypatch.setenv("NOTION_SIDECAR_ENV", str(path))
    assert load_settings().notion_todo_ds_id == "todo"


def _write(tmp_path: Path, extra: str = "", base: str = VALID, encoding: str = "utf-8") -> Path:
    path = tmp_path / "sidecar.env"
    path.write_text(base + extra, encoding=encoding)
    return path


def test_custom_port_is_used(tmp_path: Path) -> None:
    assert load_settings(_write(tmp_path, "SIDECAR_PORT=9000\n")).port == 9000


def test_port_must_be_an_integer(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="integer"):
        load_settings(_write(tmp_path, "SIDECAR_PORT=abc\n"))


@pytest.mark.parametrize("port", ["0", "70000", "-5"])
def test_port_must_be_a_valid_tcp_port(tmp_path: Path, port: str) -> None:
    with pytest.raises(ConfigError, match="between 1 and 65535"):
        load_settings(_write(tmp_path, f"SIDECAR_PORT={port}\n"))


def test_localhost_is_accepted(tmp_path: Path) -> None:
    assert load_settings(_write(tmp_path, "SIDECAR_HOST=localhost\n")).host == "localhost"


def test_ipv6_loopback_is_refused_because_urls_are_built_without_brackets(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="loopback"):
        load_settings(_write(tmp_path, "SIDECAR_HOST=::1\n"))


def test_blank_values_count_as_missing(tmp_path: Path) -> None:
    base = 'SIDECAR_TOKEN=abc\nNOTION_TOKEN="  "\nNOTION_INBOX_DS_ID=inbox\nNOTION_TODO_DS_ID=todo\n'
    with pytest.raises(ConfigError, match="NOTION_TOKEN"):
        load_settings(_write(tmp_path, base=base))


def test_settings_repr_hides_tokens(tmp_path: Path) -> None:
    text = repr(load_settings(_write(tmp_path)))
    assert "abc" not in text
    assert "ntn_x" not in text
    assert "inbox" in text


def test_a_file_that_is_not_utf8_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="UTF-8"):
        load_settings(_write(tmp_path, encoding="utf-16"))


def test_an_unreadable_file_is_a_config_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write(tmp_path)
    permission_error = PermissionError(errno.EACCES, "Permission denied")

    def _raise(self: Path, *args: object, **kwargs: object) -> NoReturn:
        raise permission_error

    monkeypatch.setattr(Path, "read_text", _raise)
    with pytest.raises(ConfigError, match="cannot read") as excinfo:
        load_settings(path)
    assert excinfo.value.__cause__ is permission_error


def test_a_file_that_cannot_be_inspected_is_a_config_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write(tmp_path)
    permission_error = PermissionError(errno.EACCES, "Permission denied")

    def _raise(self: Path) -> NoReturn:
        raise permission_error

    monkeypatch.setattr(Path, "is_file", _raise)
    with pytest.raises(ConfigError, match="cannot read") as excinfo:
        load_settings(path)
    assert excinfo.value.__cause__ is permission_error


@pytest.mark.parametrize("key", ["SIDECAR_TOKEN", "NOTION_TOKEN"])
@pytest.mark.parametrize("value", ['"secret-value "', "secret\tvalue", "秘密token"])
def test_a_token_that_cannot_be_a_header_is_refused_without_echoing_it(tmp_path: Path, key: str, value: str) -> None:
    lines = [line for line in VALID.splitlines() if not line.startswith(f"{key}=")]
    path = _write(tmp_path, base="\n".join([*lines, f"{key}={value}"]) + "\n")
    with pytest.raises(ConfigError, match=key) as excinfo:
        load_settings(path)
    assert "secret" not in str(excinfo.value)
    assert "秘密" not in str(excinfo.value)
