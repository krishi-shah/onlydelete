"""Reads a project once and records every place where each name appears."""

import ast
import builtins
import io
import re
import tokenize
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache

from onlydelete.config import Config
from onlydelete.detect.files import Files, is_test, may_be_cleaned
from onlydelete.engine import definitions_in
from onlydelete.models import Candidate

WORD = re.compile(r"[^\W\d]\w*")
Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef

# Calls that can reach any name in the module around them, without writing the name down.
_MODULE_LOOKUPS = {"globals", "locals", "eval", "exec"}
# Calls that can reach the names of the object they are given.
_OBJECT_LOOKUPS = {"getattr", "hasattr", "vars", "dir", "getmembers"}
# Scripts such as "%s_handler" only count if enough fixed text is left to mean something.
_MIN_TEMPLATE_TEXT = 3


@dataclass(eq=False)
class Unit:
    """A function, class or method, and the names that its own lines refer to."""

    candidate: Candidate
    node: Definition
    module: "Module"
    parent: "Unit | None"
    refs: set[str] = field(default_factory=set)
    children: list["Unit"] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.node.name

    def chain(self) -> Iterator["Unit"]:
        unit: Unit | None = self
        while unit is not None:
            yield unit
            unit = unit.parent


@dataclass(eq=False)
class Module:
    path: str
    source: bytes
    tree: ast.Module
    is_test: bool
    offered: bool
    units: list[Unit] = field(default_factory=list)
    refs: set[str] = field(default_factory=set)
    imports: dict[str, str] = field(default_factory=dict)  # bound name to dotted origin
    exported: set[str] = field(default_factory=set)
    handed_over: set[str] = field(default_factory=set)  # names given to code we cannot follow
    dynamic: bool = False  # any name may be looked up at run time
    dynamic_methods: bool = False  # names on objects may be looked up at run time
    imported: bool = False  # some file in the project imports it

    @property
    def dotted(self) -> str:
        return self.path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


@dataclass(frozen=True)
class Mention:
    """A place where a name is written. `unit` is the innermost unit around it, if any."""

    path: str
    line: int
    unit: Unit | None


@dataclass(eq=False)
class Project:
    config: Config
    modules: list[Module]
    mentions: dict[str, list[Mention]]
    templates: list[re.Pattern[str]]

    @property
    def units(self) -> Iterator[Unit]:
        for module in self.modules:
            yield from module.units


def read_project(files: Files, config: Config) -> Project:
    modules: list[Module] = []
    texts: list[tuple[str, bytes]] = []
    for path, data in files.contents.items():
        found = definitions_in(path, data) if path.endswith(".py") else None
        if found is None:
            texts.append((path, data))
        else:
            module = _module(path, data, *found, config)
            module.offered = module.offered and path in files.editable
            modules.append(module)

    names = {unit.name for module in modules for unit in module.units}
    project = Project(config, modules, {}, [])
    for path, data in texts:
        if names.isdisjoint(_words_in(data)):
            continue
        for number, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            for word in names.intersection(WORD.findall(line)):
                project.mentions.setdefault(word, []).append(Mention(path, number, None))
    for module in modules:
        _record_mentions(module, names, project.mentions)
        project.templates.extend(_all_templates(module.tree))
        for name in _all_handed_over(module.tree):
            module.handed_over |= {name, module.imports.get(name, "").rpartition(":")[2]}
    _mark_dynamic(modules)
    return project


@lru_cache(maxsize=50_000)
def _words_in(data: bytes) -> frozenset[str]:
    return frozenset(WORD.findall(data.decode("utf-8", "replace")))


def _module(
    path: str,
    source: bytes,
    tree: ast.Module,
    found: list[tuple[Candidate, ast.stmt]],
    config: Config,
) -> Module:
    module = Module(path, source, tree, is_test(path), may_be_cleaned(path, source, config))
    by_node: dict[ast.AST, Unit] = {}
    for candidate, stmt in found:
        assert isinstance(stmt, Definition)
        by_node[stmt] = Unit(candidate, stmt, module, None)

    pending: list[tuple[ast.AST, Unit | None]] = [(tree, None)]
    while pending:
        node, owner = pending.pop()
        unit = by_node.get(node)
        if unit is not None:
            unit.parent = owner
            if owner is not None:
                owner.children.append(unit)
            module.units.append(unit)
            owner = unit
        _record_node(node, module, module.refs if owner is None else owner.refs)
        children = [(child, owner) for child in ast.iter_child_nodes(node)]
        pending.extend(reversed(children))
    return module


def _record_node(node: ast.AST, module: Module, refs: set[str]) -> None:
    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Store):
            refs.add(node.id)
    elif isinstance(node, ast.Attribute):
        refs.add(node.attr)
    elif isinstance(node, ast.ImportFrom):
        origin = "." * node.level + (node.module or "")
        for alias in node.names:
            refs.add(alias.name)
            module.imports[alias.asname or alias.name] = f"{origin}:{alias.name}"
    elif isinstance(node, ast.Import):
        for alias in node.names:
            bound = alias.asname or alias.name.partition(".")[0]
            module.imports[bound] = alias.name if alias.asname else bound
    elif isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if node.value and any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            module.exported |= {
                n.value
                for n in ast.walk(node.value)
                if isinstance(n, ast.Constant) and isinstance(n.value, str)
            }


def _record_mentions(module: Module, names: set[str], mentions: dict[str, list[Mention]]) -> None:
    """Record every word in code, strings and comments, except the name in a definition itself."""
    total = len(module.source.splitlines()) + 2
    owner: list[Unit | None] = [None] * (total + 1)
    tokens = list(tokenize.tokenize(io.BytesIO(module.source).readline))
    comments = {
        t.start[0]
        for t in tokens
        if t.type == tokenize.COMMENT and not t.line[: t.start[1]].strip()
    }
    for unit in module.units:  # parents come before their children
        first, last = unit.candidate.start_line, unit.candidate.end_line
        while first - 1 in comments and owner[first - 1] is unit.parent:
            first -= 1
        for line in range(first, last + 1):
            owner[line] = unit
    previous = ""
    for token in tokens:
        if token.type == tokenize.NAME:
            words = [] if previous in ("def", "class") else [(token.start[0], token.string)]
            previous = token.string
        elif token.type in (tokenize.NL, tokenize.NEWLINE, tokenize.ENCODING):
            continue
        else:
            previous = ""
            lines = enumerate(token.string.splitlines(), token.start[0])
            words = [(number, word) for number, line in lines for word in WORD.findall(line)]
        for number, word in words:
            if word in names:
                mentions.setdefault(word, []).append(Mention(module.path, number, owner[number]))


# A cleanup looks at the same files several times, and most of them stay as they are.
@lru_cache(maxsize=10_000)
def _all_handed_over(tree: ast.Module) -> frozenset[str]:
    return frozenset(_handed_over(tree))


@lru_cache(maxsize=10_000)
def _all_templates(tree: ast.Module) -> tuple[re.Pattern[str], ...]:
    return tuple(_templates(tree))


def _handed_over(tree: ast.Module) -> Iterator[str]:
    """Find names whose value, or whose new instance, goes somewhere else.

    In `register(Thing)` and `run(Thing())` the receiver can call any method of the class, and the
    name of that method is then written only in the library that has the receiver.
    """
    followed: set[int] = set()
    for node in ast.walk(tree):  # parents come before their children
        if isinstance(node, ast.Call):
            followed.add(id(node.func))
            if isinstance(node.func, ast.Name) and hasattr(builtins, node.func.id):
                followed.update(id(a) for value in node.args for a in _itself_and_class(value))
        elif isinstance(node, ast.Attribute):
            followed.update(id(a) for a in _itself_and_class(node.value))
        elif isinstance(node, ast.ClassDef):
            followed.update(id(base) for base in node.bases)
        elif isinstance(node, ast.ExceptHandler) and node.type is not None:
            followed.update(id(n) for n in ast.walk(node.type))
        elif isinstance(node, ast.Assign | ast.Expr | ast.Raise | ast.withitem):
            value = getattr(node, "value", None) or getattr(node, "exc", None)
            if isinstance(node, ast.withitem):
                value = node.context_expr
            if isinstance(value, ast.Call):
                followed.add(id(value))
        for hint in (getattr(node, "annotation", None), getattr(node, "returns", None)):
            if isinstance(hint, ast.AST):
                followed.update(id(n) for n in ast.walk(hint))
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if id(node) not in followed:
                yield node.id
        elif isinstance(node, ast.Attribute) and id(node) not in followed:
            yield node.attr
        elif isinstance(node, ast.Call) and id(node) not in followed and (name := _last(node.func)):
            yield name


def _itself_and_class(value: ast.expr) -> list[ast.expr]:
    return [value, value.func] if isinstance(value, ast.Call) else [value]


def _last(node: ast.expr) -> str:
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def _templates(tree: ast.Module) -> Iterator[re.Pattern[str]]:
    """Find strings that are put together at run time and could spell a name."""
    for node in ast.walk(tree):
        parts: list[str | None] = []
        if isinstance(node, ast.JoinedStr):
            parts = [_text(value) for value in node.values]
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            parts = [_text(node.left), _text(node.right)]
            if parts[0] is None and isinstance(node.left, ast.BinOp):
                parts[0] = _text(node.left.right)
                parts.insert(0, None)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            if (text := _text(node.left)) is not None:
                parts = _holes(re.split(r"%(?:\(\w*\))?[a-z]", text))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
            and (text := _text(node.func.value)) is not None
        ):
            parts = _holes(re.split(r"\{[^{}]*\}", text))
        fixed = [p for p in parts if p]
        if (
            len(parts) > 1
            and all(re.fullmatch(r"\w+", p) for p in fixed)
            and sum(len(p.strip("_")) for p in fixed) >= _MIN_TEMPLATE_TEXT
        ):
            yield re.compile("".join(r"\w*" if p is None else re.escape(p) for p in parts))


def _text(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _holes(pieces: list[str]) -> list[str | None]:
    parts: list[str | None] = []
    for piece in pieces:
        parts += [piece, None]
    return parts[:-1]


def _mark_dynamic(modules: list[Module]) -> None:
    """Mark modules that are imported, and those whose names can be looked up at run time.

    `getattr(thing, name)` reaches methods, or functions if the thing is a module. A module only
    gets there if someone hands it on, so every use of a module as a plain value marks it.
    """
    by_stem: dict[str, list[Module]] = {}
    packages = {m.dotted for m in modules if m.path.endswith("__init__.py")}
    for module in modules:
        by_stem.setdefault(module.dotted.rpartition(".")[2], []).append(module)
    for module in modules:
        written_down = set()
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Attribute) and node.attr != "__dict__":
                written_down.add(id(node.value))  # in `module.name` the name is there to see
            # A test may look at a file that a tool loads, so its imports do not count.
            for dotted in () if module.is_test else _imported_names(node, module):
                for other in by_stem.get(dotted.rpartition(".")[2], []):
                    if dotted in _ways_to_import(other, packages):
                        other.imported = True
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Name) and id(node) not in written_down:
                origin = re.split(r"[.:]", module.imports.get(node.id, ""))[-1]
                for other in by_stem.get(origin, []):
                    if other.path != module.path:
                        other.dynamic = True
            elif isinstance(node, ast.Attribute):
                if node.attr == "__dict__":
                    module.dynamic_methods = True
                elif ast.unparse(node) == "sys.modules":
                    module.dynamic = True
            elif isinstance(node, ast.Call):
                _mark_call(node, module)


def _mark_call(node: ast.Call, module: Module) -> None:
    func = node.func
    called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    if called in _MODULE_LOOKUPS or (called in ("vars", "dir") and not node.args):
        module.dynamic = True
    elif called in _OBJECT_LOOKUPS:
        fixed_name = "attr" in called and len(node.args) > 1 and _text(node.args[1]) is not None
        if not fixed_name:
            module.dynamic_methods = True


def _imported_names(node: ast.AST, module: Module) -> Iterator[str]:
    """Yield the full name of every module that this may import, and of the packages around it."""
    if isinstance(node, ast.Import):
        found = [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom):
        home = module.path.split("/")[: -node.level] if node.level else []
        origin = ".".join([*home, *filter(None, [node.module])])
        found = [origin, *(f"{origin}.{alias.name}".lstrip(".") for alias in node.names)]
    else:
        return
    for name in found:
        while name:
            yield name
            name = name.rpartition(".")[0]


def _ways_to_import(module: Module, packages: set[str]) -> Iterator[str]:
    """`src/app/tool.py` is `app.tool`, but never `tool` if `app` is a package."""
    name, home = module.dotted, ""
    while True:
        yield name
        first, _, rest = name.partition(".")
        home = f"{home}.{first}".lstrip(".")
        if not rest or home in packages:
            return
        name = rest
