"""Reasons to keep code that nothing seems to call. When in doubt, a gate says keep."""

import ast
import collections
import fnmatch
import io
import json
import logging
import socketserver
import threading
from collections.abc import Callable, Collection

from onlydelete.detect.files import ON_PURPOSE, with_comments_above
from onlydelete.detect.project import Definition, Mention, Module, Project, Unit
from onlydelete.models import GateResult

_SAFE_DECORATORS = {
    "staticmethod",
    "classmethod",
    "property",
    "cache",
    "lru_cache",
    "wraps",
    "contextmanager",
}
_SAFE_MODULES = {"functools", "contextlib"}
# Base classes that do nothing when they gain a subclass.
_PLAIN_BASES = {
    "object", "dict", "list", "set", "tuple", "str", "int", "float", "bytes",
    "ABC", "Generic", "Protocol", "NamedTuple", "TypedDict",
    "Enum", "IntEnum", "StrEnum", "Flag", "IntFlag",
    *(n for n, v in vars(__import__("builtins")).items()
      if isinstance(v, type) and issubclass(v, BaseException)),
}  # fmt: skip
_PLAIN_MODULES = {"enum", "typing", "abc", "typing_extensions"}
# Methods that Python itself or common libraries call on any object that has them.
_PROTOCOL_NAMES = {
    name
    for kind in (
        io.TextIOWrapper, io.BytesIO, dict, list, set, str, collections.deque, logging.Handler,
        logging.Filter, logging.Formatter, threading.Thread, socketserver.BaseRequestHandler,
        json.JSONEncoder, json.JSONDecoder, ast.NodeVisitor,
    )
    for name in dir(kind)
} | {
    "process_request", "process_response", "process_view", "process_exception",
    "process_template_response", "process_resource", "process_item", "ready", "dispatch",
    "setup", "teardown", "execute", "writerow", "writerows", "writeheader",
    "Meta", "Config", "Media", "Params",
}  # fmt: skip
_HOOK_NAMES = {"upgrade", "downgrade", "lambda_handler", "application", "main", "setup", "hook",
               "makeExtension", "load_ipython_extension", "unload_ipython_extension"}  # fmt: skip
_HOOK_PREFIXES = ("pytest_", "visit_", "depart_", "test_")


class Gates:
    """Applies every static gate to one unit that the reference graph calls dead."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self.classes: dict[str, list[Unit]] = {}
        self.packages = set()
        for module in project.modules:
            self.packages.update(module.dotted.split("."))
            for unit in module.units:
                if isinstance(unit.node, ast.ClassDef):
                    self.classes.setdefault(unit.name, []).append(unit)
        self.test_refs: dict[str, str] = {}
        for module in project.modules:
            if module.is_test:
                for refs in (module.refs, *(u.refs for u in module.units)):
                    self.test_refs.update(dict.fromkeys(refs, module.path))
        handed_over = {name for m in project.modules for name in m.handed_over}
        self.handed_over = sorted(handed_over & self.classes.keys())
        self.watches_subclasses = any(
            "__subclasses__" in refs
            for module in project.modules
            for refs in (module.refs, *(u.refs for u in module.units))
        )

    def first_doubt(self, unit: Unit, dead: Collection[Unit]) -> GateResult | None:
        checks: list[tuple[str, Callable[[], str | None]]] = [
            ("config", lambda: self._kept_by_config(unit)),
            ("convention", lambda: self._convention(unit)),
            ("tests", lambda: self._only_tests(unit)),
            ("text", lambda: self._text(unit, dead)),
        ]
        for gate, check in checks:
            if detail := check():
                return GateResult(gate, "doubt", detail)
        return None

    def _kept_by_config(self, unit: Unit) -> str | None:
        name = f"{unit.module.dotted}.{unit.candidate.qualname}"
        for pattern in self.project.config.keep:
            if fnmatch.fnmatchcase(name, pattern):
                return f"the keep setting {pattern!r} matches"
        return None

    def _only_tests(self, unit: Unit) -> str | None:
        where = self.test_refs.get(unit.name)
        return f"only tests use this, such as {where}" if where else None

    def _text(self, unit: Unit, dead: Collection[Unit]) -> str | None:
        for mention in self.project.mentions.get(unit.name, []):
            if not _inside(mention, dead):
                line = self.project.line_of(unit.name, mention)
                return f"the name also appears in {mention.path}, line {line}"
        for template in self.project.templates:
            if template.fullmatch(unit.name):
                return "a string built at run time could spell this name"
        return None

    def _convention(self, unit: Unit) -> str | None:
        name, module = unit.name, unit.module
        first, last = unit.candidate.start_line, unit.candidate.end_line
        if ON_PURPOSE.search(with_comments_above(module.source, first, last)):
            return "a comment says that it is there on purpose"
        if any(name in m.exported for m in self.project.modules):
            return "it is listed in __all__"
        if name in self.project.config.entry_points:
            return "it is named in an entry point"
        if name.startswith("_") and name.endswith("_"):
            return "Python calls names like this one by itself"
        if (
            name in _HOOK_NAMES
            or name.startswith(_HOOK_PREFIXES)
            or module.path.rpartition("/")[2].startswith("hook-")
        ):
            return "tools find functions with names like this one by themselves"
        if decorator := _unknown_decorator(unit):
            return f"the decorator {decorator} may register it"
        if module.dynamic:
            return "its module is used in a way that can look up names at run time"
        if not module.imported and not is_started_by_itself(module):
            return "nothing in the project imports this file, so a tool may load it"
        if self.project.config.is_library and not any(
            u.name.startswith("_")
            or isinstance(u.parent and u.parent.node, ast.FunctionDef | ast.AsyncFunctionDef)
            for u in unit.chain()
        ):
            return "the project is a library and the name is public. Set app = true if it is not"
        if isinstance(unit.node, ast.ClassDef):
            return self._class_convention(unit)
        if unit.parent is not None and isinstance(unit.parent.node, ast.ClassDef):
            return self._method_convention(unit, unit.parent)
        return None

    def _class_convention(self, unit: Unit) -> str | None:
        family, unknown = self._family(unit)
        if unknown:
            return f"its base class {unknown} is outside this project and may register it"
        if unit.parent is not None and isinstance(unit.parent.node, ast.ClassDef):
            return "frameworks often read classes inside classes"
        for ancestor in family:
            if any(child.name == "__init_subclass__" for child in ancestor.children):
                return f"its base class {ancestor.name} notices new subclasses"
        if self.watches_subclasses and len(family) > 1:
            return "the project looks up subclasses at run time"
        return None

    def _method_convention(self, unit: Unit, owner: Unit) -> str | None:
        if unit.name in _PROTOCOL_NAMES:
            return "Python or common libraries call methods with this name"
        family, unknown = self._family(owner)
        if unknown:
            return f"its class builds on {unknown}, which is outside this project"
        for ancestor in family[1:]:
            if any(child.name == unit.name for child in ancestor.children):
                return f"it overrides a method of {ancestor.name}"
        for name in self.handed_over:
            for other in self.classes[name]:
                if owner in self._family(other)[0]:
                    return f"{name} is handed to other code, which may call its methods"
        if any(a.module.dynamic or a.module.dynamic_methods for a in family):
            return "the code around its class can look up methods at run time"
        return None

    def _family(self, unit: Unit) -> tuple[list[Unit], str | None]:
        """Return the class and its project ancestors, and the first base that is unknown."""
        family, pending = [unit], [unit]
        while pending:
            current = pending.pop()
            assert isinstance(current.node, ast.ClassDef)
            if current.node.keywords:
                return family, "with class arguments"
            for base in current.node.bases:
                while isinstance(base, ast.Subscript):
                    base = base.value
                shown = ast.unparse(base)
                if not isinstance(base, ast.Name):
                    owner, _, last = shown.rpartition(".")
                    if last in _PLAIN_BASES and owner in _PLAIN_MODULES:
                        continue
                    return family, shown
                known = self.classes.get(base.id, [])
                if origin := current.module.imports.get(base.id):
                    top = origin.partition(":")[0].partition(".")[0]
                    if top in _PLAIN_MODULES:
                        if base.id in _PLAIN_BASES:
                            continue
                        return family, shown
                    if top and top not in self.packages:
                        return family, shown
                elif not known and base.id in _PLAIN_BASES:
                    continue
                if not known:
                    return family, shown
                for found in known:
                    if found not in family:
                        family.append(found)
                        pending.append(found)
        return family, None


def is_started_by_itself(module: Module) -> bool:
    """True for a script, which is run as a whole and rarely loaded by name."""
    return any(
        isinstance(node, ast.If) and "__name__" in ast.unparse(node.test)
        for node in module.tree.body
    )


def _inside(mention: Mention, dead: Collection[Unit]) -> bool:
    return mention.unit is not None and any(unit in dead for unit in mention.unit.chain())


def _unknown_decorator(unit: Unit) -> str | None:
    """Check the unit, and for a class also its methods, because class bodies run on import."""
    nodes: list[Definition] = [unit.node]
    if isinstance(unit.node, ast.ClassDef):
        nodes += [child.node for child in unit.children]
    for node in nodes:
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            shown = ast.unparse(target)
            owner, _, name = shown.rpartition(".")
            if name not in _SAFE_DECORATORS or owner not in {"", *_SAFE_MODULES}:
                return f"@{shown}"
    return None
