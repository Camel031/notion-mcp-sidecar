"""Fail unless Hermes exposes only the allowed built-in toolsets on a platform.

Usage: uv run python scripts/check_tool_surface.py --platform line

`hermes prompt-size --json` reports toolsets, not individual tools, and does not
include MCP tools, so this checks the built-in surface only.

Exit codes:
    0 - every exposed toolset is in the allowlist.
    1 - the report parsed cleanly but at least one toolset is not allowed.
    2 - the check could not be verified at all: Hermes is missing, Hermes
        exited non-zero, its output was not parseable JSON, or the parsed
        report did not contain a usable, non-empty `toolsets_breakdown`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from typing import Any

ALLOWED: frozenset[str] = frozenset({"clarify", "memory", "todo", "session_search", "web"})


def parse_report(stdout: str) -> dict[str, Any]:
    """Find the Hermes report in output that may carry log lines around it.

    Decoding is tried at each "{" in turn, but never inside an object that has
    already decoded, so a nested fragment cannot stand in for the report. The
    first object holding toolsets_breakdown wins; otherwise the first object.
    """
    decoder = json.JSONDecoder()
    first_dict: dict[str, Any] | None = None
    last_error: json.JSONDecodeError | None = None
    index = stdout.find("{")
    while index != -1:
        try:
            candidate, end = decoder.raw_decode(stdout, index)
        except json.JSONDecodeError as exc:
            last_error = exc
            index = stdout.find("{", index + 1)
            continue
        if isinstance(candidate, dict):
            if "toolsets_breakdown" in candidate:
                return candidate
            if first_dict is None:
                first_dict = candidate
        index = stdout.find("{", end)
    if first_dict is not None:
        return first_dict
    detail = f" (last decode error: {last_error})" if last_error is not None else ""
    raise ValueError(f"no JSON object found in hermes output{detail}")


def exposed_toolsets(report: dict[str, Any]) -> list[str]:
    return sorted(entry["toolset"] for entry in report.get("toolsets_breakdown", []))


def violations(toolsets: list[str], allowed: frozenset[str]) -> list[str]:
    return [name for name in toolsets if name not in allowed]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the Hermes built-in tool surface.")
    parser.add_argument("--platform", default="line")
    args = parser.parse_args(argv)

    hermes = shutil.which("hermes")
    if hermes is None:
        print("hermes is not on PATH", file=sys.stderr)
        return 2
    completed = subprocess.run(
        [hermes, "prompt-size", "--platform", args.platform, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        print(f"hermes exited with status {completed.returncode}", file=sys.stderr)
        print(completed.stdout, file=sys.stderr)
        print(completed.stderr, file=sys.stderr)
        return 2

    try:
        report = parse_report(completed.stdout)
    except ValueError as exc:
        print(f"cannot verify: hermes output was not parseable JSON: {exc}; output: {completed.stdout!r}", file=sys.stderr)
        return 2

    if not isinstance(report, dict):
        print(f"cannot verify: hermes report was not a JSON object: {report!r}", file=sys.stderr)
        return 2

    breakdown = report.get("toolsets_breakdown")
    if not isinstance(breakdown, list) or not breakdown:
        print(f"cannot verify: report has no non-empty toolsets_breakdown: {breakdown!r}", file=sys.stderr)
        return 2

    for entry in breakdown:
        if not isinstance(entry, dict) or not isinstance(entry.get("toolset"), str):
            print(f"cannot verify: toolsets_breakdown entry has no string 'toolset': {entry!r}", file=sys.stderr)
            return 2

    toolsets = exposed_toolsets(report)
    tools = report.get("tools")
    count = tools.get("count") if isinstance(tools, dict) else None
    print(f"platform={args.platform} tools.count={count} toolsets={toolsets}")
    bad = violations(toolsets, ALLOWED)
    if bad:
        print(f"NOT ALLOWED: {bad}", file=sys.stderr)
        return 1
    print("OK: only allowed built-in toolsets are exposed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
