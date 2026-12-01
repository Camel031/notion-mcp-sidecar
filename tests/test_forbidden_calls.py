"""The sidecar must stay a narrow tool: no process execution, no dynamic code, no trashing pages."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "notion_mcp_sidecar"

OS_EXEC_NAMES = r"system|popen|exec\w*|spawn\w*|posix_spawn\w*|startfile|forkpty"

FORBIDDEN: dict[str, str] = {
    "subprocess": r"\bsubprocess\b",
    "os.system": r"\bos\.system\b",
    "os.popen": r"\bos\.popen\b",
    "eval(": r"\beval\(",
    "exec(": r"\bexec\(",
    "shell=True": r"shell\s*=\s*True",
    "importlib": r"\bimportlib\b",
    "__import__": r"__import__",
    "in_trash": r"\bin_trash\b",
    "archived": r"\barchived\b",
    "is_archived": r"\bis_archived\b",
    "erase_content": r"\berase_content\b",
    "asyncio subprocess": r"subprocess_(exec|shell)",
    "from os import": rf"from\s+os\s+import\s+(\*|\([^)]*\b({OS_EXEC_NAMES})\b|[^\n(]*\b({OS_EXEC_NAMES})\b)",
    "os process calls": rf"\bos\.({OS_EXEC_NAMES})\b",
    "pty": r"\bimport\s+([\w.]+\s*,\s*)*pty\b|\bfrom\s+pty\s+import\b",
    "ctypes": r"\bctypes\b",
    "DELETE method": r"(?i:[\"']delete[\"'])|\.delete\(",
    "blocks endpoint": r"\bblocks/",
}

EXAMPLES: dict[str, list[str]] = {
    "subprocess": ["import subprocess"],
    "os.system": ["os.system('dir')"],
    "os.popen": ["os.popen('dir')"],
    "eval(": ["eval(source)"],
    "exec(": ["exec(source)"],
    "shell=True": ["run(command, shell=True)"],
    "importlib": ["import importlib"],
    "__import__": ["__import__('os')"],
    "in_trash": ['{"in_trash": True}'],
    "archived": ['{"archived": True}'],
    "is_archived": ['{"is_archived": True}'],
    "erase_content": ['{"erase_content": True}'],
    "asyncio subprocess": [
        "await asyncio.create_subprocess_exec('dir')",
        "await asyncio.create_subprocess_shell('dir')",
        "await loop.subprocess_exec(factory, 'dir')",
        "await loop.subprocess_shell(factory, 'dir')",
    ],
    "from os import": [
        "from os import system",
        "from os import environ, popen",
        "from os import execv",
        "from os import spawnl",
        "from os import posix_spawn",
        "from os import startfile",
        "from os import *",
        "from os import (\n    environ,\n    system,\n)",
    ],
    "os process calls": [
        "os.execv('/bin/sh', [])",
        "os.spawnl(os.P_WAIT, 'cmd')",
        "os.posix_spawn('/bin/sh', [], {})",
        "os.startfile('cmd.exe')",
        "os.forkpty()",
    ],
    "pty": ["import pty", "import sys, pty", "from pty import spawn"],
    "ctypes": ["import ctypes"],
    "DELETE method": [
        'await self._request("DELETE", path)',
        "await self._request('delete', path)",
        'await self._http.delete(f"{BASE_URL}pages/{page_id}")',
    ],
    "blocks endpoint": [
        'path = f"blocks/{page_id}"',
        'url = f"{BASE_URL}blocks/{page_id}"',
        '"/v1/blocks/abc"',
    ],
}

SAFE: list[str] = [
    "import os",
    "from os import environ",
    "system_prompt = BASE_PROMPT",
    'headers = {"Notion-Version": NOTION_VERSION}',
    'await self._request("PATCH", path, body)',
    "text_blocks = split(value)",
    "archive_url = page['url']",
]


def test_every_rule_catches_each_of_its_examples() -> None:
    assert set(EXAMPLES) == set(FORBIDDEN)
    for label, pattern in FORBIDDEN.items():
        for example in EXAMPLES[label]:
            assert re.search(pattern, example), f"{label}: {example!r}"


def test_ordinary_code_matches_no_rule() -> None:
    for line in SAFE:
        hits = [label for label, pattern in FORBIDDEN.items() if re.search(pattern, line)]
        assert hits == [], f"{line!r}: {hits}"


def test_source_tree_is_where_we_expect() -> None:
    assert len(list(SRC.rglob("*.py"))) >= 11


def test_no_forbidden_patterns_in_the_sidecar() -> None:
    hits: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for label, pattern in FORBIDDEN.items():
            for match in re.finditer(pattern, text):
                line = text.count("\n", 0, match.start()) + 1
                hits.append(f"{path.name}:{line}: {label}")
    assert hits == []
