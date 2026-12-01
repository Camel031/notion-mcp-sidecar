"""Call the running sidecar over Streamable HTTP with the bearer token, the way Hermes does.

Usage (repository root, with the sidecar running):
    uv run python scripts/mcp_smoke.py

It writes one Inbox note titled "sidecar smoke test". Delete it in Notion afterwards.

Exit codes: 0 means every check passed, 1 means something did not match (see stderr for
which check and why), 2 means the sidecar env file itself is missing or malformed.

If the invented-project call is accepted instead of rejected, Notion will end up with an
extra TODO titled "x"; delete that one by hand too.
"""

from __future__ import annotations

import asyncio
import sys

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from notion_mcp_sidecar.config import ConfigError, load_settings

SMOKE_TEXT = "sidecar smoke test: this note can be deleted"

# The tool call is expected to deduplicate the second and third attempts but not the first.
EXPECTED_DEDUPLICATED: tuple[bool, ...] = (False, True, True)


def smoke_problems(outcomes: list[tuple[bool, bool | None]], invented_rejected: bool) -> list[str]:
    """Compare the (is_error, deduplicated) outcome of each smoke call against what is expected.

    Returns one description per mismatch, plus a note if the invented-project call was not rejected.
    """
    problems: list[str] = []
    if len(outcomes) != len(EXPECTED_DEDUPLICATED):
        problems.append(f"expected {len(EXPECTED_DEDUPLICATED)} calls but got {len(outcomes)}")
    for attempt, ((is_error, deduplicated), expected) in enumerate(zip(outcomes, EXPECTED_DEDUPLICATED), start=1):
        if is_error:
            problems.append(f"call {attempt}: expected success but the tool reported an error")
            continue
        if deduplicated != expected:
            problems.append(f"call {attempt}: expected deduplicated={expected} but got {deduplicated}")
    if not invented_rejected:
        problems.append("invented project was accepted instead of being rejected")
    return problems


def _print_content(content: list[object]) -> None:
    """Print every content block's text, without assuming the first block exists or is text."""
    for block in content:
        print(getattr(block, "text", block))


async def run() -> int:
    settings = load_settings()
    headers = {"Authorization": f"Bearer {settings.sidecar_token}"}
    url = f"http://{settings.host}:{settings.port}/mcp"
    outcomes: list[tuple[bool, bool | None]] = []
    async with httpx2.AsyncClient(headers=headers, timeout=httpx2.Timeout(30.0, read=120.0)) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            listed = await client.list_tools()
            print("tools:", sorted(tool.name for tool in listed.tools))
            for attempt in range(1, len(EXPECTED_DEDUPLICATED) + 1):
                result = await client.call_tool(
                    "notion_inbox_add", {"title": "sidecar smoke test", "raw_text": SMOKE_TEXT, "kind": "note"}
                )
                structured = result.structured_content or {}
                deduplicated = structured.get("deduplicated")
                print(f"call {attempt}: is_error={result.is_error} deduplicated={deduplicated}")
                if result.is_error:
                    _print_content(result.content)
                outcomes.append((result.is_error, deduplicated))
            bad = await client.call_tool(
                "notion_inbox_add", {"title": "x", "raw_text": "x", "kind": "todo", "project": "not-a-project"}
            )
            print(f"invented project rejected: {bad.is_error}")
            if bad.is_error:
                _print_content(bad.content)
    problems = smoke_problems(outcomes, invented_rejected=bad.is_error)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print("OK")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        return asyncio.run(run())
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
