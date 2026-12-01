"""The guarantees of test_forbidden_calls, checked on the parsed tree.

Reading the tree means aliases, spacing, line continuations and reflection cannot hide a call.
Modules are checked against an allowlist of the exact paths the sidecar imports today, so a new
module has to be added here on purpose. Names are resolved per file and without flow analysis.
Still out of reach: values assembled at run time from harmless pieces ("blo" + "cks"), computed
getattr on objects that are not modules, and introspection through objects (__globals__, frames).
"""

from __future__ import annotations

import ast
import functools
import importlib.util
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

SRC = Path(__file__).resolve().parents[1] / "src" / "notion_mcp_sidecar"
OWN_PACKAGE = "notion_mcp_sidecar"

# Every module the sidecar imports today, by full dotted path. The sidecar's own modules are
# allowed separately because this file scans each of them.
ALLOWED_MODULES: frozenset[str] = frozenset(
    {
        "__future__",
        "asyncio",
        "collections.abc",
        "dataclasses",
        "datetime",
        "hashlib",
        "hmac",
        "httpx",
        "logging",
        "math",
        "mcp.server",
        "mcp.server.mcpserver.exceptions",
        "mcp.types",
        "os",
        "pathlib",
        "pydantic",
        "re",
        "starlette.applications",
        "starlette.requests",
        "starlette.responses",
        "sys",
        "typing",
        "unicodedata",
        "uvicorn",
    }
)
# nt and posix are the C modules behind os and expose the same process functions.
OS_MODULES: frozenset[str] = frozenset({"os", "nt", "posix"})
SYS_MODULES: frozenset[str] = frozenset({"sys"})
# Reachable as an attribute of any object (pathlib.os, os.sys), so they are tracked by name.
GUARDED_MODULES: frozenset[str] = OS_MODULES | SYS_MODULES
OS_PROCESS_NAME = re.compile(r"system|popen|exec\w*|spawn\w*|posix_spawn\w*|startfile|fork|forkpty")
DYNAMIC_CODE_NAMES: frozenset[str] = frozenset({"eval", "exec", "compile", "__import__", "__builtins__"})
NAMESPACE_CALLS: frozenset[str] = frozenset({"globals", "locals", "vars"})
REFLECTION_CALLS: frozenset[str] = frozenset({"getattr", "setattr"})


def _allowed(module: str) -> bool:
    return module in ALLOWED_MODULES or module == OWN_PACKAGE or module.startswith(f"{OWN_PACKAGE}.")


def _loadable(module: str) -> bool:
    """Allowed, or a parent package of an allowed module, so looking for its submodules imports nothing new."""
    return _allowed(module) or any(allowed.startswith(f"{module}.") for allowed in ALLOWED_MODULES)


@functools.cache
def _is_submodule(package: str, name: str) -> bool:
    spec = importlib.util.find_spec(package)
    if spec is None or spec.submodule_search_locations is None:
        return False
    return importlib.util.find_spec(f"{package}.{name}") is not None


def _member_modules(bases: frozenset[str], attr: str) -> frozenset[str]:
    """Modules reached by <base>.<attr>: a submodule of a known package, or os and sys under any object."""
    found = {attr} if attr in GUARDED_MODULES else set()
    found.update(f"{base}.{attr}" for base in bases if _loadable(base) and _is_submodule(base, attr))
    return frozenset(found)


def _is_reflection(node: ast.AST | None) -> TypeGuard[ast.Call]:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in REFLECTION_CALLS
        and bool(node.args)
    )


def _constant_attr(call: ast.Call) -> str | None:
    if len(call.args) >= 2 and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str):
        return call.args[1].value
    return None


@dataclass(frozen=True)
class Bindings:
    """What the names in one file refer to, gathered before any rule runs."""

    modules: Mapping[str, frozenset[str]]
    http_method_names: frozenset[str]
    parents: Mapping[ast.AST, ast.AST]

    @classmethod
    def of(cls, tree: ast.AST) -> Bindings:
        # A name keeps every module it is ever bound to, so shadowing in one scope hides nothing.
        modules: dict[str, set[str]] = {name: {name} for name in GUARDED_MODULES}
        http_method_names = {"HTTPMethod"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname is None:
                        top = alias.name.split(".")[0]
                        modules.setdefault(top, set()).add(top)
                    else:
                        modules.setdefault(alias.asname, set()).add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
                for alias in node.names:
                    bound = alias.asname or alias.name
                    # `from notion_mcp_sidecar.config import os` binds the os module just as `import os` does.
                    targets = _member_modules(frozenset({node.module}), alias.name)
                    if targets:
                        modules.setdefault(bound, set()).update(targets)
                    if alias.name == "HTTPMethod":
                        http_method_names.add(bound)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        return cls({name: frozenset(paths) for name, paths in modules.items()}, frozenset(http_method_names), parents)

    def modules_of(self, node: ast.AST | None) -> frozenset[str]:
        """Modules an expression may evaluate to: a bound name, a module attribute, or getattr with a constant."""
        if isinstance(node, ast.Name):
            return self.modules.get(node.id, frozenset())
        if isinstance(node, ast.Attribute):
            return _member_modules(self.modules_of(node.value), node.attr)
        if _is_reflection(node):
            attr = _constant_attr(node)
            return _member_modules(self.modules_of(node.args[0]), attr) if attr is not None else frozenset()
        return frozenset()

    def is_http_method(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return node.id in self.http_method_names
        return isinstance(node, ast.Attribute) and node.attr == "HTTPMethod"


def loads_unlisted_module(node: ast.AST, names: Bindings) -> bool:
    if isinstance(node, ast.Import):
        return not all(_allowed(alias.name) for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        # Relative and star imports bring in names the allowlist never sees.
        if node.level > 0 or node.module is None or any(alias.name == "*" for alias in node.names):
            return True
        if not _allowed(node.module):
            return True
        base = frozenset({node.module})
        return not all(_allowed(module) for alias in node.names for module in _member_modules(base, alias.name))
    # A loaded submodule is reachable without an import: uvicorn loads logging.config, asyncio exposes .subprocess.
    if isinstance(node, (ast.Attribute, ast.Call)):
        return not all(_allowed(module) for module in names.modules_of(node))
    return False


def _reaches(node: ast.AST, names: Bindings, modules: frozenset[str], forbidden: Callable[[str], bool]) -> bool:
    if isinstance(node, ast.Attribute):
        return bool(names.modules_of(node.value) & modules) and forbidden(node.attr)
    if isinstance(node, ast.ImportFrom):
        return (
            node.level == 0
            and node.module in modules
            and any(alias.name == "*" or forbidden(alias.name) for alias in node.names)
        )
    if _is_reflection(node) and names.modules_of(node.args[0]) & modules:
        attr = _constant_attr(node)
        return attr is not None and forbidden(attr)
    return False


def _is_process_name(name: str) -> bool:
    return OS_PROCESS_NAME.fullmatch(name) is not None


def _is_sys_internal(name: str) -> bool:
    # sys.modules hands out any loaded module by name; the private helpers hand out frames and their globals.
    return name == "modules" or name.startswith("_")


def reaches_os_process_function(node: ast.AST, names: Bindings) -> bool:
    return _reaches(node, names, OS_MODULES, _is_process_name)


def reaches_sys_internals(node: ast.AST, names: Bindings) -> bool:
    return _reaches(node, names, SYS_MODULES, _is_sys_internal)


def lets_module_escape(node: ast.AST, names: Bindings) -> bool:
    """A module may appear only as module.<name> or as the object of getattr or setattr, never renamed or passed on."""
    if not names.modules_of(node):
        return False
    if isinstance(node, (ast.Name, ast.Attribute)) and not isinstance(node.ctx, ast.Load):
        return False
    parent = names.parents.get(node)
    if isinstance(parent, ast.Attribute) and parent.value is node:
        return False
    return not (_is_reflection(parent) and parent.args[0] is node)


def looks_up_by_computed_name(node: ast.AST, names: Bindings) -> bool:
    if _is_reflection(node) and names.modules_of(node.args[0]):
        return _constant_attr(node) is None
    # globals()["os"] and vars(module)[name] reach a module or function by a string key.
    if isinstance(node, ast.Name) and node.id in NAMESPACE_CALLS:
        return True
    # os.__dict__ and os.__getattribute__ do the same.
    return isinstance(node, ast.Attribute) and node.attr.startswith("__") and bool(names.modules_of(node.value))


def uses_dynamic_code(node: ast.AST, names: Bindings) -> bool:
    return isinstance(node, ast.Name) and node.id in DYNAMIC_CODE_NAMES


def names_delete(node: ast.AST, names: Bindings) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr.casefold() == "delete"
    if isinstance(node, ast.ImportFrom):
        # `from httpx import delete` is the module-level twin of client.delete.
        return any(alias.name.casefold() == "delete" for alias in node.names)
    return False


def uses_http_method_delete(node: ast.AST, names: Bindings) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "DELETE" and names.is_http_method(node.value)


def has_delete_or_blocks_string(node: ast.AST, names: Bindings) -> bool:
    if not isinstance(node, ast.Constant) or not isinstance(node.value, (str, bytes)):
        return False
    # httpx also accepts the method and the URL as bytes.
    text = node.value.decode("latin-1") if isinstance(node.value, bytes) else node.value
    folded = text.casefold()
    return folded == "delete" or "blocks" in folded


Rule = Callable[[ast.AST, Bindings], bool]

RULES: dict[str, Rule] = {
    "unlisted module": loads_unlisted_module,
    "os process function": reaches_os_process_function,
    "sys internals": reaches_sys_internals,
    "module used outside module.<name>": lets_module_escape,
    "computed-name lookup": looks_up_by_computed_name,
    "dynamic code": uses_dynamic_code,
    "delete attribute": names_delete,
    "HTTPMethod.DELETE": uses_http_method_delete,
    "delete or blocks string": has_delete_or_blocks_string,
}


def scan(source: str, filename: str = "<example>") -> list[tuple[str, int]]:
    tree = ast.parse(source, filename=filename)
    names = Bindings.of(tree)
    return [
        (label, getattr(node, "lineno", 0))
        for node in ast.walk(tree)
        for label, rule in RULES.items()
        if rule(node, names)
    ]


EXAMPLES: dict[str, list[str]] = {
    "unlisted module": [
        "import subprocess",
        "import subprocess as sp",
        "from subprocess \\\n    import run",
        "import sys, pty",
        "from pty import spawn",
        "import ctypes",
        "import importlib.util",
        "from importlib import import_module",
        "import runpy",
        "from pkgutil import resolve_name",
        "import multiprocessing",
        "from multiprocessing.pool import Pool",
        "import webbrowser",
        "import pickle",
        "import marshal",
        "import code",
        "import builtins",
        "import _winapi",
        "import timeit",
        "import cProfile",
        "from pydoc import pipepager",
        "from concurrent.futures import ProcessPoolExecutor",
        "import asyncio.subprocess",
        "from asyncio import subprocess",
        "import asyncio\nasyncio.subprocess.create_subprocess_exec('dir')",
        "import logging.config",
        "from logging import config",
        "import logging\nlogging.config.fileConfig(path)",
        'import logging\ngetattr(logging, "config").fileConfig(path)',
        "import nt",
        "from . import notion_api",
        "from .notion_api import NotionClient",
        "from typing import *",
    ],
    "os process function": [
        "import os as _os\n_os.system('dir')",
        "import os as _os\n_os.startfile('cmd.exe')",
        "from os import(system)",
        "from os \\\n    import system",
        "from os import (\n    environ,\n    system,\n)",
        "from os import startfile as open_file",
        "from os import *",
        'getattr(os, "system")("dir")',
        "os.system('dir')",
        "os.popen('dir')",
        "os.execv('/bin/sh', [])",
        "os.execvpe('sh', [], {})",
        "os.spawnl(os.P_WAIT, 'cmd')",
        "os.posix_spawnp('sh', [], {})",
        "os.startfile('cmd.exe')",
        "os.fork()",
        "os.forkpty()",
        "run = os.system",
        "nt.system('dir')",
        "from posix import posix_spawn",
        "from notion_mcp_sidecar import config\nconfig.os.system('dir')",
        "from notion_mcp_sidecar.config import os as config_os\nconfig_os.startfile('x')",
        'getattr(pathlib, "os").system("dir")',
        "import os\ndef shadow() -> None:\n    import pathlib as os\nos.system('dir')",
    ],
    "sys internals": [
        "import sys\nloaded = sys.modules",
        'import sys\nsys.modules["subprocess"].run(["dir"])',
        "import sys as _sys\n_sys.modules",
        "from sys import modules",
        "from sys import *",
        'getattr(sys, "modules")',
        "frame = sys._getframe(1)",
        "os.sys.modules",
    ],
    "module used outside module.<name>": [
        "shell = os",
        "import os as _os\nshell = _os",
        "run(os)",
        "modules = [os]",
        "helper(sys)",
        "import asyncio\nloop_module = asyncio",
        "from notion_mcp_sidecar import config\nshell = config.os",
        "from notion_mcp_sidecar import config\nload(config)",
        'shell = getattr(pathlib, "os")',
    ],
    "computed-name lookup": [
        "getattr(os, name)",
        'getattr(os, "sys" + "tem")',
        "getattr(os, *parts)",
        "setattr(os, name, hook)",
        "import os as _os\ngetattr(_os, name)",
        "getattr(sys, name)",
        'import asyncio\ngetattr(asyncio, "create_" + kind)',
        'os.__dict__["system"]',
        'os.__getattribute__("system")',
        "import httpx\nhttpx.__dict__[name]",
        "table = vars(os)",
        'globals()["o" + "s"]',
    ],
    "dynamic code": [
        "eval(source)",
        "exec(source)",
        "compile(source, '<string>', 'exec')",
        "__import__('os')",
        "run = eval",
        '__builtins__["exec"]',
    ],
    "delete attribute": [
        'await self._http.delete(f"{BASE_URL}pages/{page_id}")',
        "send = self._http.delete",
        "await httpx.AsyncClient().delete(url)",
        "from httpx import delete",
        "verb = methods.DELETE",
    ],
    "HTTPMethod.DELETE": [
        "await self._request(HTTPMethod.DELETE, path)",
        "from http import HTTPMethod\nverb = HTTPMethod.DELETE",
        "from http import HTTPMethod as M\nawait self._request(M.DELETE, path)",
        "import http\nverb = http.HTTPMethod.DELETE",
    ],
    "delete or blocks string": [
        'await self._request("DELETE", path)',
        "await self._request('delete', path)",
        'await self._http.request(b"DELETE", url)',
        'verb = HTTPMethod["DELETE"]',
        'send = getattr(self._http, "delete")',
        'url = BASE_URL + "blocks" + "/" + page_id',
        'path = f"blocks/{page_id}"',
        '"/v1/blocks/abc"',
        'path = "Blocks/" + page_id',
    ],
}

SAFE: list[str] = [
    "import os",
    "from os import environ",
    "import os\noverride = os.environ.get('NOTION_SIDECAR_ENV')",
    "path = os.path.join(base, name)",
    'home = getattr(os, "environ")',
    "import sys\nsys.exit(main())",
    "import asyncio\nasyncio.run(main())",
    "import asyncio\nlock = asyncio.Lock()",
    "import logging\nlogging.basicConfig(level=logging.INFO)",
    "import uvicorn\nuvicorn.run(app, host=settings.host, port=settings.port, lifespan='on')",
    "import httpx\nclient = httpx.AsyncClient(base_url=BASE_URL, timeout=30.0)",
    "import httpx\ntry:\n    pass\nexcept httpx.HTTPError as exc:\n"
    "    raise NotionError(0, 'network_error', type(exc).__name__) from exc",
    "from __future__ import annotations",
    "from collections.abc import Awaitable, Callable, MutableMapping",
    "from mcp.server import MCPServer",
    "from mcp.server.mcpserver.exceptions import ToolError",
    "from pydantic import BaseModel, Field",
    "from starlette.responses import JSONResponse, Response",
    "from notion_mcp_sidecar.config import ConfigError, Settings, load_settings",
    "system_prompt = x",
    "name = platform.system()",
    "result = cursor.execute(query)",
    'DATE_PATTERN = re.compile(r"\\d{4}-\\d{2}-\\d{2}")',
    "def evaluate(value: str) -> bool:\n    return bool(value)",
    "super().__init__(message)",
    "self.code = code",
    'code = str(data.get("code", "unknown"))',
    'ALLOWED_METHODS = frozenset({"GET", "POST", "PATCH"})',
    'await self._request("PATCH", f"pages/{checked_id(page_id)}", {"properties": properties})',
    "verb = HTTPMethod.PATCH",
    "response = await self._http.request(method, path, headers=self._headers, json=body)",
    "await self._http.aclose()",
    'headers = {"Notion-Version": NOTION_VERSION}',
    'reason = "cannot delete this page"',
    "text_blocks = split(value)",
    "archive_url = page['url']",
]


def _sidecar_files() -> list[Path]:
    paths = sorted(SRC.rglob("*.py"))
    assert len(paths) >= 11
    return paths


def test_every_rule_catches_each_of_its_examples() -> None:
    assert set(EXAMPLES) == set(RULES)
    for label in RULES:
        assert EXAMPLES[label], label
        for example in EXAMPLES[label]:
            hits = {hit for hit, _ in scan(example)}
            assert label in hits, f"{label}: {example!r}"


def test_ordinary_code_matches_no_rule() -> None:
    for source in SAFE:
        hits = scan(source)
        assert hits == [], f"{source!r}: {hits}"


def test_allowlist_names_only_modules_the_sidecar_imports() -> None:
    imported: set[str] = set()
    for path in _sidecar_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported.add(node.module)
    assert ALLOWED_MODULES - imported == set()


def test_no_forbidden_constructs_in_the_sidecar() -> None:
    hits = [
        f"{path.relative_to(SRC).as_posix()}:{line}: {label}"
        for path in _sidecar_files()
        for label, line in scan(path.read_text(encoding="utf-8"), filename=str(path))
    ]
    assert hits == []
