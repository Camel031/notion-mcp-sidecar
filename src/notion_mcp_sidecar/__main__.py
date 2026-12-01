"""Entry point: uv run python -m notion_mcp_sidecar

Loads the private env file, verifies both Notion data sources against the
fixed vocabularies, then serves MCP on loopback. Any mismatch stops startup.
"""

import asyncio
import logging
import sys

import uvicorn

from notion_mcp_sidecar.capture import CaptureService
from notion_mcp_sidecar.config import ConfigError, Settings, load_settings
from notion_mcp_sidecar.notion_api import NotionClient, NotionError
from notion_mcp_sidecar.notion_schema import (
    InboxSchema,
    SchemaMismatch,
    TodoSchema,
    resolve_inbox_schema,
    resolve_todo_schema,
)
from notion_mcp_sidecar.server import build_app, build_server
from notion_mcp_sidecar.todo import TodoService

log = logging.getLogger("notion_mcp_sidecar")


async def resolve_schemas(settings: Settings) -> tuple[InboxSchema, TodoSchema]:
    client = NotionClient(settings.notion_token)
    try:
        inbox = resolve_inbox_schema(await client.retrieve_data_source(settings.notion_inbox_ds_id))
        todo = resolve_todo_schema(await client.retrieve_data_source(settings.notion_todo_ds_id))
    finally:
        await client.aclose()
    return inbox, todo


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        settings = load_settings()
        inbox_schema, todo_schema = asyncio.run(resolve_schemas(settings))
    except (ConfigError, SchemaMismatch, NotionError) as exc:
        log.error("startup failed: %s", exc)
        return 2
    notion = NotionClient(settings.notion_token)
    capture = CaptureService(notion, settings.notion_inbox_ds_id, settings.notion_todo_ds_id, inbox_schema, todo_schema)
    todos = TodoService(notion, settings.notion_todo_ds_id, todo_schema)
    app = build_app(build_server(capture, todos), settings.sidecar_token)
    log.info("schemas verified; serving MCP on http://%s:%d/mcp", settings.host, settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port, lifespan="on")
    return 0


if __name__ == "__main__":
    sys.exit(main())
