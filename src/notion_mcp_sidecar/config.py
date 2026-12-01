"""Load sidecar settings from a private env file that lives outside the repository."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ENV_PATH = Path.home() / ".config" / "notion-mcp-sidecar" / "sidecar.env"
REQUIRED_KEYS: tuple[str, ...] = ("SIDECAR_TOKEN", "NOTION_TOKEN", "NOTION_INBOX_DS_ID", "NOTION_TODO_DS_ID")
# ::1 is deliberately excluded: downstream code builds URLs as http://{host}:{port},
# and an IPv6 address needs brackets there (http://[::1]:port) or the URL is invalid.
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost"})
# Tokens travel in HTTP headers. A value httpx cannot send (a stray space, a tab,
# non-ASCII) makes it fail with the whole header, token included, in the error text.
TOKEN_CHARS = re.compile(r"[\x21-\x7e]+")


class ConfigError(Exception):
    """The env file is missing, malformed or incomplete."""


def check_token(name: str, value: str) -> str:
    """Refuse a token that cannot be sent as a header, without echoing its value."""
    if not TOKEN_CHARS.fullmatch(value):
        raise ConfigError(
            f"{name} must be printable ASCII with no spaces; look for stray quotes or spaces in the env file"
        )
    return value


@dataclass(frozen=True)
class Settings:
    sidecar_token: str = field(repr=False)
    notion_token: str = field(repr=False)
    notion_inbox_ds_id: str
    notion_todo_ds_id: str
    host: str = "127.0.0.1"
    port: int = 8721


def parse_env_file(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines; blank lines and lines starting with # are ignored."""
    values: dict[str, str] = {}
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            raise ConfigError(f"line {lineno}: expected KEY=VALUE")
        key, value = stripped.split("=", 1)
        values[key.strip()] = _unquote(value.strip())
    return values


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def env_path() -> Path:
    override = os.environ.get("NOTION_SIDECAR_ENV")
    return Path(override) if override else DEFAULT_ENV_PATH


def load_settings(path: Path | None = None) -> Settings:
    source = path if path is not None else env_path()
    try:
        if not source.is_file():
            raise ConfigError(f"env file not found: {source}")
        text = source.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{source} must be UTF-8 text") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read {source}") from exc
    values = parse_env_file(text)
    missing = [key for key in REQUIRED_KEYS if not values.get(key, "").strip()]
    if missing:
        raise ConfigError(f"missing keys in {source}: {', '.join(missing)}")
    check_token("SIDECAR_TOKEN", values["SIDECAR_TOKEN"])
    check_token("NOTION_TOKEN", values["NOTION_TOKEN"])
    host = values.get("SIDECAR_HOST", "127.0.0.1")
    if host not in LOOPBACK_HOSTS:
        raise ConfigError(f"SIDECAR_HOST must be a loopback address, got {host!r}")
    try:
        port = int(values.get("SIDECAR_PORT", "8721"))
    except ValueError as exc:
        raise ConfigError("SIDECAR_PORT must be an integer") from exc
    if not 1 <= port <= 65535:
        raise ConfigError("SIDECAR_PORT must be between 1 and 65535")
    return Settings(
        sidecar_token=values["SIDECAR_TOKEN"],
        notion_token=values["NOTION_TOKEN"],
        notion_inbox_ds_id=values["NOTION_INBOX_DS_ID"],
        notion_todo_ds_id=values["NOTION_TODO_DS_ID"],
        host=host,
        port=port,
    )
