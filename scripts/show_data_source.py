"""Print a Notion data source schema, or the data sources of a database.

Usage (repository root):
    uv run python scripts/show_data_source.py schema <data_source_id>
    uv run python scripts/show_data_source.py database <database_id>

The token is read from the sidecar env file (NOTION_TOKEN).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any

from notion_mcp_sidecar.config import ConfigError, check_token, env_path, parse_env_file
from notion_mcp_sidecar.notion_api import NotionClient, NotionError


def describe_schema(schema: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for name, prop in sorted(schema.get("properties", {}).items()):
        prop_type = prop["type"]
        line = f"{name} [{prop_type}]"
        config = prop.get(prop_type)
        options = config.get("options") if isinstance(config, dict) else None
        if options:
            line += f" ({len(options)} options): " + ", ".join(option["name"] for option in options)
        lines.append(line)
    return lines


async def run(kind: str, object_id: str) -> int:
    path = env_path()
    try:
        token = parse_env_file(path.read_text(encoding="utf-8-sig")).get("NOTION_TOKEN")
    except (OSError, UnicodeDecodeError, ConfigError) as exc:
        print(f"cannot read {path}: {exc}", file=sys.stderr)
        return 2
    if not token:
        print(f"NOTION_TOKEN missing in {path}", file=sys.stderr)
        return 2
    try:
        check_token("NOTION_TOKEN", token)
    except ConfigError as exc:
        print(f"{exc} ({path})", file=sys.stderr)
        return 2
    client = NotionClient(token)
    try:
        if kind == "database":
            database = await client.retrieve_database(object_id)
            for source in database.get("data_sources", []):
                print(f"{source['id']}  {source['name']}")
        else:
            for line in describe_schema(await client.retrieve_data_source(object_id)):
                print(line)
    except NotionError as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        await client.aclose()
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Show a Notion data source schema or a database's data sources.")
    parser.add_argument("kind", choices=["schema", "database"])
    parser.add_argument("object_id")
    args = parser.parse_args(argv)
    return asyncio.run(run(args.kind, args.object_id))


if __name__ == "__main__":
    raise SystemExit(main())
