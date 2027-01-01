"""Finds Python imports that nothing uses and that can go without changing what runs."""

import ast
import re
import sys
from collections import Counter

from onlydelete.detect.files import Files
from onlydelete.detect.project import WORD, Module, Project
from onlydelete.engine import candidates_in
from onlydelete.models import Candidate

# These do something when they are imported.
_ACTIVE = {"antigravity", "this", "readline", "rlcompleter", "site", "idlelib", "turtledemo"}
_SIGNS_OF_PURPOSE = re.compile(rb"noqa|pylint|pyright|type:|isort|ruff|nosort|used", re.IGNORECASE)


def unused_imports(project: Project, files: Files) -> list[Candidate]:
    """Importing a module runs it, and some modules register something when they run.

    So a whole import goes only if it comes from the standard library. A name goes from any import
    as long as another name keeps that import alive.
    """
    own = {part for module in project.modules for part in module.dotted.split(".")}
    found = []
    for module in project.modules:
        if module.offered and not module.dynamic and not module.path.endswith("__init__.py"):
            found += _in_module(module, own, files)
    return found


def _in_module(module: Module, own: set[str], files: Files) -> list[Candidate]:
    statements: dict[int, ast.Import | ast.ImportFrom] = {}
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            for alias in node.names:
                statements[alias.lineno] = node
    words = Counter(WORD.findall(module.source.decode("utf-8", "replace")))
    lines = module.source.splitlines()
    unused: dict[int, list[Candidate]] = {}
    for candidate in candidates_in(module.path, module.source):
        statement = statements.get(candidate.start_line)
        name = candidate.qualname
        if candidate.kind != "import" or statement is None or "." in name:
            continue
        written = sum(name in (a.asname, a.name) for a in statement.names)
        around = b"\n".join(lines[statement.lineno - 1 : statement.end_lineno])
        if (
            words[name] == written == 1
            and not _SIGNS_OF_PURPOSE.search(around)
            and not _taken_from_here(module, name, files)
        ):
            unused.setdefault(id(statement), []).append(candidate)
    return [
        candidate
        for group in unused.values()
        for candidate in group
        if _can_go(statements[candidate.start_line], group, own)
    ]


def _can_go(statement: ast.Import | ast.ImportFrom, unused: list[Candidate], own: set[str]) -> bool:
    if isinstance(statement, ast.Import):
        origins = [alias.name for alias in statement.names]
    else:
        origins = ["." * statement.level + (statement.module or "")]
    tops = {origin.partition(".")[0] for origin in origins}
    if tops <= sys.stdlib_module_names - _ACTIVE - own:
        return True
    names = {alias.asname or alias.name: alias.name for alias in statement.names}
    return (
        isinstance(statement, ast.ImportFrom)
        and len(unused) < len(statement.names)
        # `from package import module` runs that module.
        and all(names[c.qualname] not in own for c in unused)
    )


def _taken_from_here(module: Module, name: str, files: Files) -> bool:
    """True if another file may use this module to get at the name."""
    stem = re.escape(module.dotted.rpartition(".")[2])
    dotted = re.compile(rf"\b{stem}\.{name}\b".encode())
    taken = re.compile(
        rf"\bfrom\s+[\w.]*\b{stem}\s+import\s*(\([^)]*|[^\n(]*)(\b{name}\b|\*)".encode()
    )
    return any(
        dotted.search(data) or taken.search(data)
        for path, data in files.contents.items()
        if path != module.path and (name.encode() in data or b"*" in data)
    )
