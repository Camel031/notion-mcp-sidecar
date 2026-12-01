from pathlib import Path

import pytest

from notion_mcp_sidecar.__main__ import main


def test_startup_fails_cleanly_without_an_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("NOTION_SIDECAR_ENV", str(tmp_path / "missing.env"))
    assert main() == 2
    assert "env file not found" in caplog.text
