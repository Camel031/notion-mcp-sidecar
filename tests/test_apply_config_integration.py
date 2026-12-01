from pathlib import Path

import pytest
from ruamel.yaml import YAML

import apply_config
from apply_config import main

TEMPLATE = """# Hermes configuration (test template)
model:
  provider: example-provider
  default: example-model
platform_toolsets:
  telegram: [hermes-telegram]
  cli:
    - hermes-cli

# =============================
# Gateway Platform Settings
# (documentation block that must survive)
# =============================
display:
  streaming: true
"""


def test_three_runs_keep_the_original_safe_and_the_result_stable(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(TEMPLATE, encoding="utf-8")
    assert main(["--mode", "base", "--config", str(config)]) == 0
    assert main(["--mode", "sidecar", "--config", str(config)]) == 0
    after_first_sidecar_run = config.read_bytes()
    assert main(["--mode", "sidecar", "--config", str(config)]) == 0
    assert config.read_bytes() == after_first_sidecar_run

    backups = sorted(tmp_path.glob("config.yaml.bak-*"))
    assert len(backups) == 3
    assert backups[0].read_text(encoding="utf-8") == TEMPLATE

    text = config.read_text(encoding="utf-8")
    assert "# Gateway Platform Settings" in text
    assert "(documentation block that must survive)" in text
    assert 'tool_progress: "off"' in text

    data = YAML(typ="safe").load(text)
    assert data["model"] == {"provider": "example-provider", "default": "example-model"}
    assert data["display"]["streaming"] is True
    assert data["platform_toolsets"]["telegram"] == ["hermes-telegram"]
    assert "sidecar" in data["platform_toolsets"]["line"]
    assert data["mcp_servers"]["sidecar"]["url"] == "http://127.0.0.1:8721/mcp"


def test_a_config_with_another_name_keeps_every_file_named_after_it(tmp_path: Path) -> None:
    config = tmp_path / "hermes.yaml"
    config.write_text(TEMPLATE, encoding="utf-8")
    assert main(["--mode", "base", "--config", str(config)]) == 0
    assert main(["--mode", "base", "--config", str(config)]) == 0
    names = sorted(path.name for path in tmp_path.iterdir())
    assert names[0] == "hermes.yaml"
    assert len(names) == 3
    assert all(name.startswith("hermes.yaml.bak-") for name in names[1:])


def test_a_failed_replace_leaves_a_temp_file_named_after_the_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "hermes.yaml"
    config.write_text(TEMPLATE, encoding="utf-8")

    def _broken_replace(*args: object, **kwargs: object) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(apply_config.os, "replace", _broken_replace)

    with pytest.raises(OSError):
        main(["--mode", "base", "--config", str(config)])

    names = sorted(path.name for path in tmp_path.iterdir())
    assert "hermes.yaml.tmp" in names
    assert "config.yaml.tmp" not in names
