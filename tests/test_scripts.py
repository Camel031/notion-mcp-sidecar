from pathlib import Path
from types import SimpleNamespace
from typing import NoReturn

import pytest

import mcp_smoke
import show_data_source
from mcp_smoke import smoke_problems


def test_smoke_accepts_the_expected_outcome() -> None:
    assert smoke_problems([(False, False), (False, True), (False, True)], invented_rejected=True) == []


def test_smoke_flags_errors_wrong_dedup_and_accepted_inventions() -> None:
    problems = smoke_problems([(True, None), (False, False), (False, True)], invented_rejected=False)
    assert len(problems) == 3
    assert problems[0].startswith("call 1")
    assert problems[1].startswith("call 2")
    assert "invented project" in problems[2]


def test_show_data_source_reports_a_missing_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NOTION_SIDECAR_ENV", str(tmp_path / "missing.env"))
    assert show_data_source.main(["schema", "a1b2c3d4e5f6471893a4b5c6d7e8f901"]) == 2
    assert "missing.env" in capsys.readouterr().err


class _FakeClient:
    """Stands in for mcp.Client and replays canned tool results in order."""

    def __init__(self, results: list[SimpleNamespace]) -> None:
        self._results = results

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def list_tools(self) -> SimpleNamespace:
        return SimpleNamespace(tools=[])

    async def call_tool(self, name: str, arguments: dict[str, object]) -> SimpleNamespace:
        return self._results.pop(0)


def _result(is_error: bool, deduplicated: bool | None = None, text: str = "") -> SimpleNamespace:
    structured = None if deduplicated is None else {"deduplicated": deduplicated}
    return SimpleNamespace(is_error=is_error, structured_content=structured, content=[SimpleNamespace(text=text)])


def _run_smoke(monkeypatch: pytest.MonkeyPatch, results: list[SimpleNamespace]) -> int:
    settings = SimpleNamespace(sidecar_token="token", host="127.0.0.1", port=8721)
    monkeypatch.setattr(mcp_smoke, "load_settings", lambda: settings)
    monkeypatch.setattr(mcp_smoke, "streamable_http_client", lambda url, http_client: None)
    monkeypatch.setattr(mcp_smoke, "Client", lambda transport: _FakeClient(results))
    return mcp_smoke.main()


def test_smoke_run_prints_ok_and_returns_zero_only_when_everything_matches(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results = [_result(False, False), _result(False, True), _result(False, True), _result(True, text="project rejected")]
    assert _run_smoke(monkeypatch, results) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[-1] == "OK"


def test_smoke_run_shows_the_error_and_returns_one_when_a_call_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results = [
        _result(True, text="Notion API error 500"),
        _result(False, True),
        _result(False, True),
        _result(True, text="project rejected"),
    ]
    assert _run_smoke(monkeypatch, results) == 1
    captured = capsys.readouterr()
    assert "Notion API error 500" in captured.out
    assert "call 1" in captured.err
    assert "OK" not in captured.out.splitlines()


def test_smoke_main_reports_a_missing_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NOTION_SIDECAR_ENV", str(tmp_path / "missing.env"))
    assert mcp_smoke.main() == 2
    assert "missing.env" in capsys.readouterr().err


def test_show_data_source_reports_a_malformed_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / "sidecar.env"
    env.write_text("this line has no equals sign\n", encoding="utf-8")
    monkeypatch.setenv("NOTION_SIDECAR_ENV", str(env))
    assert show_data_source.main(["schema", "a1b2c3d4e5f6471893a4b5c6d7e8f901"]) == 2
    assert "sidecar.env" in capsys.readouterr().err


def test_show_data_source_reports_an_env_file_that_is_not_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / "sidecar.env"
    env.write_text("NOTION_TOKEN=ntn_x\n", encoding="utf-16")
    monkeypatch.setenv("NOTION_SIDECAR_ENV", str(env))
    assert show_data_source.main(["schema", "a1b2c3d4e5f6471893a4b5c6d7e8f901"]) == 2
    assert "sidecar.env" in capsys.readouterr().err


def test_smoke_flags_a_wrong_number_of_calls() -> None:
    assert smoke_problems([(False, False), (False, True)], invented_rejected=True) != []
    assert smoke_problems([(False, False), (False, True), (False, True), (False, True)], invented_rejected=True) != []


def test_smoke_prints_every_error_content_block_and_the_rejection_reason(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results = [
        SimpleNamespace(is_error=True, structured_content=None, content=[]),
        SimpleNamespace(
            is_error=True,
            structured_content=None,
            content=[SimpleNamespace(type="image"), SimpleNamespace(text="second block detail")],
        ),
        _result(False, True),
        SimpleNamespace(
            is_error=True, structured_content=None, content=[SimpleNamespace(text="unknown project: not-a-project")]
        ),
    ]
    assert _run_smoke(monkeypatch, results) == 1
    out = capsys.readouterr().out
    assert "second block detail" in out
    assert "unknown project: not-a-project" in out


def test_smoke_run_fails_when_the_invented_project_is_accepted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results = [_result(False, False), _result(False, True), _result(False, True), _result(False)]
    assert _run_smoke(monkeypatch, results) == 1
    captured = capsys.readouterr()
    assert "invented project" in captured.err
    assert "OK" not in captured.out.splitlines()


def test_show_data_source_refuses_a_malformed_token_without_echoing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _no_client(token: str) -> NoReturn:
        raise AssertionError("a malformed token must not reach Notion")

    env = tmp_path / "sidecar.env"
    env.write_text('NOTION_TOKEN="ntn_secret "\n', encoding="utf-8")
    monkeypatch.setenv("NOTION_SIDECAR_ENV", str(env))
    monkeypatch.setattr(show_data_source, "NotionClient", _no_client)
    assert show_data_source.main(["schema", "a1b2c3d4e5f6471893a4b5c6d7e8f901"]) == 2
    err = capsys.readouterr().err
    assert "NOTION_TOKEN" in err
    assert "ntn_secret" not in err
