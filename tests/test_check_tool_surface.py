from types import SimpleNamespace

import pytest

import check_tool_surface as cts
from check_tool_surface import ALLOWED, exposed_toolsets, parse_report, violations


def test_parse_report_skips_leading_noise() -> None:
    report = parse_report('warning: something\n{"platform": "line", "toolsets_breakdown": []}\n')
    assert report["platform"] == "line"


def test_exposed_toolsets_are_sorted_names() -> None:
    report = {"toolsets_breakdown": [{"toolset": "web", "tool_count": 2}, {"toolset": "clarify", "tool_count": 1}]}
    assert exposed_toolsets(report) == ["clarify", "web"]


def test_violations_flag_anything_outside_the_allowlist() -> None:
    assert violations(["clarify", "terminal", "web"], ALLOWED) == ["terminal"]
    assert violations(sorted(ALLOWED), ALLOWED) == []


def test_parse_report_ignores_trailing_output() -> None:
    assert cts.parse_report('{"toolsets_breakdown": []}\ntrailing line\n') == {"toolsets_breakdown": []}


def _run_with(monkeypatch: pytest.MonkeyPatch, stdout: str, returncode: int = 0, which: str | None = "hermes") -> int:
    monkeypatch.setattr(cts.shutil, "which", lambda name: which)
    monkeypatch.setattr(
        cts.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=returncode, stdout=stdout, stderr="err text"),
    )
    return cts.main(["--platform", "line"])


def test_main_fails_closed_when_the_breakdown_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, '{"tools": {"count": 3}}') == 2


def test_main_fails_closed_when_the_breakdown_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, '{"toolsets_breakdown": []}') == 2


def test_main_fails_closed_when_the_output_is_not_json(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, "no json here") == 2


def test_main_reports_a_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, '{"toolsets_breakdown": [{"toolset": "terminal"}]}') == 1


def test_main_accepts_only_allowed_toolsets(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, '{"toolsets_breakdown": [{"toolset": "web"}, {"toolset": "clarify"}]}') == 0


def test_main_reports_a_missing_hermes(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, "", which=None) == 2


def test_main_shows_both_streams_when_hermes_fails(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run_with(monkeypatch, "out text", returncode=1) == 2
    err = capsys.readouterr().err
    assert "hermes exited with status 1" in err
    assert "out text" in err
    assert "err text" in err


def test_parse_report_skips_braces_in_leading_warnings() -> None:
    stdout = "warning: rejecting source {'type': 'x'}\n{\"toolsets_breakdown\": [{\"toolset\": \"web\"}]}\n"
    assert cts.parse_report(stdout) == {"toolsets_breakdown": [{"toolset": "web"}]}


def test_parse_report_prefers_the_dict_with_toolsets_breakdown_over_an_earlier_valid_dict() -> None:
    # The `{}` inside the dict-repr warning is itself valid JSON, so a decoder that
    # stopped at the first parseable dict would return it instead of the real report.
    stdout = "warning: {'extra': {}}\n" '{"toolsets_breakdown": [{"toolset": "web"}]}\n'
    assert cts.parse_report(stdout) == {"toolsets_breakdown": [{"toolset": "web"}]}


def test_parse_report_prefers_the_dict_with_toolsets_breakdown_over_a_json_log_line() -> None:
    stdout = '{"level": "warn"}\n{"toolsets_breakdown": [{"toolset": "web"}]}\n'
    assert cts.parse_report(stdout) == {"toolsets_breakdown": [{"toolset": "web"}]}


def test_main_fails_closed_when_an_entry_has_no_toolset(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run_with(monkeypatch, '{"toolsets_breakdown": [{"name": "terminal"}]}') == 2
    assert capsys.readouterr().err.startswith("cannot verify:")


def test_main_fails_closed_when_the_breakdown_is_not_a_list(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, '{"toolsets_breakdown": {"toolset": "web"}}') == 2


def test_main_fails_closed_when_the_json_is_broken(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run_with(monkeypatch, "{ broken") == 2
    err = capsys.readouterr().err
    assert err.startswith("cannot verify:")
    with pytest.raises(ValueError) as exc_info:
        cts.parse_report("{ broken")
    assert str(exc_info.value) in err


def test_main_fails_closed_when_a_toolset_name_is_not_a_string(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, '{"toolsets_breakdown": [{"toolset": null}, {"toolset": "web"}]}') == 2
    assert _run_with(monkeypatch, '{"toolsets_breakdown": [{"toolset": ["web"]}]}') == 2


def test_main_tolerates_a_tools_field_that_is_not_an_object(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_with(monkeypatch, '{"tools": null, "toolsets_breakdown": [{"toolset": "web"}]}') == 0


def test_parse_failure_names_the_decode_error_and_shows_the_output(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run_with(monkeypatch, "{ broken") == 2
    err = capsys.readouterr().err
    assert "line 1 column" in err
    assert "'{ broken'" in err


def test_parse_report_never_takes_a_nested_fragment_of_a_decoded_object() -> None:
    stdout = '{"platform": "line", "extra": {"toolsets_breakdown": [{"toolset": "web"}]}}'
    assert cts.parse_report(stdout) == {"platform": "line", "extra": {"toolsets_breakdown": [{"toolset": "web"}]}}
