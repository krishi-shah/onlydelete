"""Independent proof that a change only deletes whole units.

This module must never import the engine, and it takes nothing from it except the approved list.
It does not ask what was removed. It searches for any way to turn the old file into the new one
by skipping whole units and copying every other line byte for byte. If there is none, the change
is rejected. It then compares the meaning of what is left, using the syntax tree.

There is one exception to copying: an import may be written again with fewer names.
"""

import ast
import builtins
import difflib
import hashlib
import io
import sys
import tokenize
import warnings
from collections import Counter
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from typing import Literal

from onlydelete.models import Candidate

_REGULAR_FILES = {"100644", "100755"}
_SEARCH_LIMIT = 1_000_000
_Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
_Key = tuple[str, str, int]
_Move = Literal["copied", "cut", "skipping"]
_DATA = (
    ast.Constant | ast.Tuple | ast.List | ast.Set | ast.Dict | ast.UnaryOp | ast.BinOp
    | ast.unaryop | ast.operator | ast.expr_context
)  # fmt: skip
_TYPE = _DATA | ast.Name | ast.Attribute | ast.Subscript


@dataclass(frozen=True)
class RemovedUnit:
    kind: str
    qualname: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class FileReport:
    path: str
    problems: tuple[str, ...] = ()
    removed: tuple[RemovedUnit, ...] = ()
    lines_removed: int = 0
    lines_added: int = 0  # only for imports that were written again with fewer names


@dataclass(frozen=True)
class Change:
    """One changed path between two commits. A mode of None means the file is absent."""

    path: str
    old_mode: str | None
    new_mode: str | None
    before: bytes = field(repr=False)
    after: bytes = field(repr=False)


@dataclass(frozen=True)
class _Binding:
    """A place that gives a name its value. `source` is only known for imports."""

    name: str
    line: int
    source: str = ""


@dataclass(frozen=True)
class _Unit:
    nodes: tuple[ast.AST, ...]
    home: ast.AST  # the module, class or function whose names it changes
    binds: tuple[_Binding, ...]
    keys: tuple[_Key, ...]
    label: RemovedUnit
    starts: tuple[int, ...]  # lines where a cut may begin, counted from 0
    stops: tuple[int, ...]  # lines where the file may resume after the cut
    takes_blanks: bool = True  # blank lines beside the unit may go with it
    shares_name: bool = False  # it repeats an earlier name on purpose
    rewritten: range = range(0)  # lines of the new file that replace it, for a shortened import


@dataclass(frozen=True)
class _Import:
    """An import that has its lines to itself."""

    node: ast.Import | ast.ImportFrom
    home: ast.AST
    lines: range  # counted from 0
    comments: Counter[str]
    endings: tuple[bytes, ...]


@dataclass(frozen=True)
class _Step:
    """One point of the search: `old` lines read, `new` lines explained, and the last move."""

    old: int
    new: int
    move: _Move


class _Rejected(Exception):
    """The change is not a pure deletion. The message says why."""


def verify_change(change: Change, approved: Collection[Candidate] | None = None) -> FileReport:
    """Check one changed path, including whether it was added, deleted or changed type."""
    if change.old_mode is None:
        problem = "this file was added or renamed"
    elif change.new_mode is not None and change.old_mode != change.new_mode:
        problem = f"the file mode changed from {change.old_mode} to {change.new_mode}"
    elif change.old_mode not in _REGULAR_FILES:
        problem = "this is not a regular file"
    elif change.new_mode is None:
        return _whole_file(change, approved)
    elif not change.path.endswith((".py", ".pyi")):
        problem = "this is not a Python file, so it can only be deleted as a whole"
    else:
        return verify_file(change.path, change.before, change.after, approved)
    return FileReport(change.path, (problem,))


def _whole_file(change: Change, approved: Collection[Candidate] | None) -> FileReport:
    """A deleted file adds nothing, whatever was in it. A rename fails at its new path."""
    if approved is not None:
        return FileReport(change.path, ("the whole file was deleted, which nobody approved",))
    lines = change.before.count(b"\n") + (change.before[-1:] not in (b"", b"\n"))
    if b"\0" in change.before[:8000]:  # git does not count the lines of a binary file either
        lines = 0
    return FileReport(change.path, (), (RemovedUnit("file", change.path, 1, lines),), lines)


def verify_file(
    path: str, before: bytes, after: bytes, approved: Collection[Candidate] | None = None
) -> FileReport:
    """Strict mode when `approved` is given: only those candidates may be missing.

    Without it, any whole function, class, method, import or constant may be missing, and an
    import may lose some of its names.
    """
    if before == after:
        return FileReport(path)
    allowed = None
    if approved is not None:
        digest = hashlib.sha256(before).hexdigest()
        allowed = {
            (c.kind, c.qualname, c.start_line)
            for c in approved
            if c.path == path and c.file_sha256 == digest
        }
    try:
        if _encoding(before) != _encoding(after):
            raise _Rejected("the file encoding changed")
        if after.startswith(b"#!") and not before.startswith(b"#!"):
            raise _Rejected("a comment would move to the top and become a shebang")
        old, new = _parse(before, "original"), _parse(after, "new")
        layout = _Layout(old, before)
        units = [u for u in _units(old, layout) if allowed is None or allowed.issuperset(u.keys)]
        lines_before, lines_after = before.splitlines(True), after.splitlines(True)
        try:
            cuts = _explain(lines_before, lines_after, units, layout.blanks, {}, {})
        except _Rejected:
            imports = _imports(old, layout, lines_before)
            if allowed is not None or not imports:
                raise
            shorter = _imports(new, _Layout(new, after), lines_after)
            cuts = _explain(lines_before, lines_after, units, layout.blanks, imports, shorter)
        _compare_meaning(old, new, cuts)
    except _Rejected as error:
        return FileReport(path, (str(error),))
    except RecursionError:
        return FileReport(path, ("the file is nested too deeply to check",))
    added = sum(_new_lines(unit, lines_before, lines_after) for unit in cuts)
    removed = len(lines_before) - len(lines_after) + added
    return FileReport(path, (), tuple(u.label for u in cuts), removed, added)


def _encoding(data: bytes) -> str:
    try:
        return tokenize.detect_encoding(io.BytesIO(data).readline)[0]
    except SyntaxError as error:
        raise _Rejected(f"the file encoding is not readable: {error}") from error


def _parse(data: bytes, which: str) -> ast.Module:
    if b"\r" in data.replace(b"\r\n", b""):
        raise _Rejected(f"the {which} file uses line endings that are not supported")
    try:
        data.decode(_encoding(data))  # some Python versions overlook bad text in comments
        with warnings.catch_warnings():
            warnings.simplefilter(
                "ignore"
            )  # the project's own syntax warnings are not ours to show
            return ast.parse(data)
    except (SyntaxError, ValueError, LookupError, MemoryError) as error:
        python = f"Python {sys.version_info.major}.{sys.version_info.minor}"
        raise _Rejected(f"the {which} file does not parse with {python}: {error}") from error


def _explain(
    old: list[bytes],
    new: list[bytes],
    units: list[_Unit],
    blanks: frozenset[int],
    imports: dict[int, _Import],
    shorter: dict[int, _Import],
) -> list[_Unit]:
    """Find units whose removal turns `old` into `new`, or reject.

    Every old line is either copied exactly or skipped. Only whole units may be skipped, and blank
    lines that touch one: after "cut" they may follow, and "skipping" has to end in a cut.
    An import from `imports` may also turn into one from `shorter` that has fewer names.
    """
    begins: dict[int, list[_Unit]] = {}
    for unit in units:
        for start in unit.starts:
            begins.setdefault(start, []).append(unit)

    surplus = len(old) - len(new)
    origin: dict[_Step, tuple[_Step, _Unit | None]] = {}
    waiting: list[list[_Step]] = [[] for _ in range(len(old) + 1)]
    first = _Step(0, 0, "copied")
    waiting[0].append(first)
    furthest = 0
    names_read = 0

    def reach(step: _Step, source: _Step, unit: _Unit | None) -> None:
        if step.old - step.new <= surplus and step not in origin:
            origin[step] = (source, unit)
            waiting[step.old].append(step)
            if len(origin) > _SEARCH_LIMIT:
                raise _Rejected("the file repeats itself too much to check")

    for i, line in enumerate(old):
        for step in waiting[i]:
            j = step.new
            furthest = max(furthest, j)
            if step.move != "skipping" and j < len(new) and line == new[j]:
                reach(_Step(i + 1, j + 1, "copied"), step, None)
            if i in blanks:
                move: _Move = "cut" if step.move == "cut" else "skipping"
                reach(_Step(i + 1, j, move), step, None)
            for unit in begins.get(i, ()):
                if unit.takes_blanks or step.move != "skipping":
                    for stop in unit.stops:
                        move_after: _Move = "cut" if unit.takes_blanks else "copied"
                        reach(_Step(stop, j, move_after), step, unit)
            if step.move != "skipping" and i in imports and j in shorter:
                names_read += len(imports[i].node.names)
                if names_read > _SEARCH_LIMIT * 5:
                    raise _Rejected("the file repeats itself too much to check")
                if found := _shortened(imports[i], shorter[j]):
                    reach(_Step(found.stops[0], found.rewritten.stop, "copied"), step, found)

    ends = [s for s in waiting[len(old)] if s.new == len(new) and s.move != "skipping"]
    if not ends:
        furthest = max([furthest, *(s.new for s in waiting[len(old)])])
        place = min(furthest + 1, max(len(new), 1))
        raise _Rejected(
            f"something changed that is not a whole deletion, at or before line {place}"
        )
    cuts, step = [], ends[0]
    while step != first:
        step, cut = origin[step]
        if cut is not None:
            cuts.append(cut)
    return cuts[::-1]


def _imports(tree: ast.Module, layout: "_Layout", lines: list[bytes]) -> dict[int, _Import]:
    """Find every import that may lose names, by the line where it starts."""
    found = {}
    for node, home, _, _ in _definitions(tree, tree, "", False):
        if not isinstance(node, ast.Import | ast.ImportFrom) or not _may_go(node):
            continue
        first, last = node.lineno, node.end_lineno or node.lineno
        if layout.is_alone(first, last) and layout.split.isdisjoint({first, last}):
            place = range(first - 1, last)
            comments = Counter(c for n in place for c in layout.comments.get(n + 1, []))
            endings = tuple(lines[n][len(lines[n].rstrip(b"\r\n")) :] for n in place)
            found[place.start] = _Import(node, home, place, comments, endings)
    return found


def _shortened(old: _Import, new: _Import) -> _Unit | None:
    """Describe the names that `new` lost. None if it differs from `old` in any other way."""
    a, b = old.node, new.node
    if isinstance(a, ast.ImportFrom) and isinstance(b, ast.ImportFrom):
        same = (a.module, a.level) == (b.module, b.level)
    else:
        same = type(a) is type(b)
    if not same or a.col_offset != b.col_offset or len(new.lines) > len(old.lines):
        return None
    if new.comments - old.comments or old.endings[-1] != new.endings[-1]:
        return None
    if not set(new.endings) <= set(old.endings):
        return None
    kept = iter(b.names)
    wanted = next(kept, None)
    gone = []
    for alias, bind in zip(a.names, _imported(a), strict=True):
        if wanted and (alias.name, alias.asname) == (wanted.name, wanted.asname):
            wanted = next(kept, None)
        else:
            gone.append((alias, bind))
    if wanted or not gone:
        return None
    first = gone[0][0].lineno
    names = [(alias.asname or alias.name, alias.lineno) for alias, _ in gone]
    return _Unit(
        nodes=tuple(alias for alias, _ in gone),
        home=old.home,
        binds=tuple(bind for _, bind in gone),
        keys=tuple(("import", name, line) for name, line in names),
        label=RemovedUnit("import", ", ".join(n for n, _ in names), first, old.lines.stop),
        starts=(old.lines.start,),
        stops=(old.lines.stop,),
        rewritten=new.lines,
    )


def _new_lines(unit: _Unit, old: list[bytes], new: list[bytes]) -> int:
    """Count the lines of a shortened import that the old one did not have."""
    if not unit.rewritten:
        return 0
    before = old[unit.starts[0] : unit.stops[0]]
    after = new[unit.rewritten.start : unit.rewritten.stop]
    same = difflib.SequenceMatcher(None, before, after, autojunk=False).get_matching_blocks()
    return len(after) - sum(block.size for block in same)


def _units(tree: ast.Module, layout: "_Layout") -> Iterator[_Unit]:
    """Yield every whole unit in the original file that a deletion may skip."""
    for node, home, scope, in_class in _definitions(tree, tree, "", False):
        if isinstance(node, _Definition):
            name = scope + node.name
            is_class = isinstance(node, ast.ClassDef)
            kind = "class" if is_class else "method" if in_class else "function"
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            last = node.end_lineno or node.lineno
            if layout.is_alone(first, last):
                starts, stops = layout.edges(first, last, node.col_offset)
                label = RemovedUnit(kind, name, first, last)
                yield _Unit(
                    (node,), home, (_Binding(node.name, first),), ((kind, name, first),), label,
                    starts, stops, shares_name=_shares_name(node),
                )  # fmt: skip
        elif isinstance(node, ast.Import | ast.ImportFrom):
            yield from _import_units(node, home, layout)
    for statement in tree.body:
        yield from _constant_unit(statement, tree, layout)


def _shares_name(node: _Definition) -> bool:
    """True for a property setter, an overload, and functions called `_` that get registered."""
    for decorator in node.decorator_list:
        owner = decorator.value if isinstance(decorator, ast.Attribute) else None
        if isinstance(owner, ast.Name) and owner.id == node.name:
            return True
        if "overload" in (getattr(decorator, "id", ""), getattr(decorator, "attr", "")):
            return True
    return node.name == "_"


def _constant_unit(node: ast.stmt, home: ast.Module, layout: "_Layout") -> Iterator[_Unit]:
    """A constant is one name at module level that gets plain data, so nothing runs."""
    types: list[ast.AST] = []
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
    elif isinstance(node, ast.AnnAssign):
        target, types = node.target, list(ast.walk(node.annotation))
    else:
        return
    if not isinstance(target, ast.Name) or node.value is None:
        return
    if target.id.startswith("__") and target.id.endswith("__"):  # these steer Python and tools
        return
    if not all(isinstance(part, _DATA) for part in ast.walk(node.value)):
        return
    if not all(isinstance(part, _TYPE) for part in types):
        return
    first, last = node.lineno, node.end_lineno or node.lineno
    if layout.is_alone(first, last) and layout.split.isdisjoint({first, last}):
        starts, _ = layout.edges(first, last, node.col_offset)
        label = RemovedUnit("constant", target.id, first, last)
        binds, keys = (_Binding(target.id, first),), (("constant", target.id, first),)
        yield _Unit((node,), home, binds, keys, label, starts, (last,))


def _imported(node: ast.Import | ast.ImportFrom) -> list[_Binding]:
    """The name that each part of an import sets, and where its value comes from."""
    found = []
    for alias in node.names:
        name, source = alias.asname or alias.name, alias.name
        if isinstance(node, ast.ImportFrom):
            source = f"{'.' * node.level}{node.module or ''}:{alias.name}"
        elif alias.asname is None:  # `import a.b` and `import a.c` both set `a`
            name = source = alias.name.split(".")[0]
        found.append(_Binding(name, alias.lineno, source))
    return found


def _may_go(node: ast.Import | ast.ImportFrom) -> bool:
    """A star import has unknown effects, and a future import changes how the file compiles."""
    future = isinstance(node, ast.ImportFrom) and node.module == "__future__"
    return not future and all(alias.name != "*" for alias in node.names)


def _import_units(
    node: ast.Import | ast.ImportFrom, home: ast.AST, layout: "_Layout"
) -> Iterator[_Unit]:
    if not _may_go(node):
        return
    bound = [(a, a.asname or a.name, a.lineno, a.end_lineno or a.lineno) for a in node.names]
    binds = _imported(node)
    last = node.end_lineno or node.lineno
    if layout.is_alone(node.lineno, last) and layout.split.isdisjoint({node.lineno, last}):
        label = RemovedUnit("import", ", ".join(b[1] for b in bound), node.lineno, last)
        keys = tuple(("import", name, line) for _, name, line, _ in bound)
        yield _Unit((node,), home, tuple(binds), keys, label, (node.lineno - 1,), (last,))
    names_on = Counter(n for _, _, first, end in bound for n in range(first, end + 1))
    for (alias, name, first, end), bind in zip(bound, binds, strict=True):
        # Lines shared with the keyword, a bracket or another name are never a unit.
        alone = all(names_on[n] == 1 for n in range(first, end + 1))
        if alone and layout.holds_only_a_name(first, end):
            label = RemovedUnit("import", name, first, end)
            keys = (("import", name, first),)
            yield _Unit((alias,), home, (bind,), keys, label, (first - 1,), (end,), False)


def _definitions(
    owner: ast.AST, home: ast.AST, scope: str, in_class: bool
) -> Iterator[tuple[ast.stmt, ast.AST, str, bool]]:
    for child in ast.iter_child_nodes(owner):
        if isinstance(child, ast.stmt):
            yield child, home, scope, in_class
        if isinstance(child, _Definition):
            is_class = isinstance(child, ast.ClassDef)
            inner = f"{scope}{child.name}." + ("" if is_class else "<locals>.")
            yield from _definitions(child, child, inner, is_class)
        elif isinstance(child, ast.stmt | ast.ExceptHandler | ast.match_case):
            yield from _definitions(child, home, scope, in_class)


class _Layout:
    """What sits on each line, read from tokens rather than from columns in the syntax tree."""

    def __init__(self, tree: ast.Module, data: bytes) -> None:
        try:
            tokens = list(tokenize.tokenize(io.BytesIO(data).readline))
        except (tokenize.TokenError, SyntaxError, ValueError) as error:
            raise _Rejected(f"the file cannot be read as tokens: {error}") from error
        code = tree.body[1:] if ast.get_docstring(tree, clean=False) is not None else tree.body
        self.first_code = code[0].lineno if code else 0
        self.comment_column: dict[int, int] = {}
        self.comments: dict[int, list[str]] = {}
        self.begins: set[int] = set()  # a logical line starts here
        self.ends: set[int] = set()  # a logical line ends here
        self.split: set[int] = set()  # several statements share this line
        self.used: set[int] = set()
        self.names: dict[int, list[str]] = {}
        fresh = True
        skip = {tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER}
        for token in tokens:
            line = token.start[0]
            if token.type in skip:
                continue
            if token.type == tokenize.NEWLINE:
                self.ends.add(line)
                fresh = True
            elif token.type == tokenize.COMMENT:
                self.comments.setdefault(line, []).append(token.string)
                if line not in self.used:
                    self.comment_column[line] = token.start[1]
                self.used.add(line)
            elif token.type != tokenize.NL:
                if fresh:
                    self.begins.add(line)
                    fresh = False
                self.used.update(range(line, token.end[0] + 1))
                self.names.setdefault(line, []).append(token.string)
                if token.string == ";":
                    self.split.add(line)
        lines = enumerate(data.splitlines())
        self.blanks = frozenset(n for n, x in lines if n + 1 not in self.used and not x.strip())

    def is_alone(self, first: int, last: int) -> bool:
        """True if whole logical lines fill these lines.

        A semicolon never separates a definition from other code: it can only be in its body.
        For an import it can, so imports also check `split`.
        """
        return first in self.begins and last in self.ends

    def holds_only_a_name(self, first: int, last: int) -> bool:
        found = [text for line in range(first, last + 1) for text in self.names.get(line, [])]
        return (
            bool(found)
            and all(t == "," or t.isidentifier() for t in found)
            and (first not in self.begins and last not in self.ends and "import" not in found)
        )

    def edges(self, first: int, last: int, column: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
        """A cut may also take the comments that belong to a function or class."""
        top, bottom = first, last
        while self.comment_column.get(top - 1) == column:
            top -= 1
        while self.comment_column.get(bottom + 1, -1) > column:
            bottom += 1
        if top < self.first_code:  # comments above all code are a header and have to stay
            top = first
        return tuple({first - 1, top - 1}), tuple({last, bottom})


def _compare_meaning(old: ast.Module, new: ast.Module, cuts: list[_Unit]) -> None:
    """Remove the cut nodes from the old tree. What is left must equal the new tree."""
    gone = {id(node) for unit in cuts for node in unit.nodes}
    scopes = [
        node
        for node in ast.walk(old)
        if isinstance(node, ast.Module | _Definition) and id(node) not in gone
    ]
    docstrings = [ast.get_docstring(node, clean=False) for node in scopes]
    for node in ast.walk(old):
        for _, value in ast.iter_fields(node):
            if isinstance(value, list):
                value[:] = [item for item in value if id(item) not in gone]
    if [ast.get_docstring(node, clean=False) for node in scopes] != docstrings:
        raise _Rejected("a text that was not a docstring would become one")
    try:
        same = ast.dump(old) == ast.dump(new)
    except ValueError as error:
        raise _Rejected(f"the file holds a number that is too long to check: {error}") from error
    if not same:
        raise _Rejected("the code that is left does not mean the same as before")
    _check_names(old, cuts)


def _check_names(left: ast.Module, cuts: list[_Unit]) -> None:
    """A removed name must not fall back to another value, because that would be an edit."""
    found: dict[int, dict[str, list[_Binding]]] = {}
    for unit in cuts:
        if id(unit.home) not in found:
            found[id(unit.home)] = _bindings(unit.home)
        bound = found[id(unit.home)]
        if unit.label.kind == "constant":
            _check_constant(unit.label.qualname, bound, left)
        elif not unit.shares_name:
            for bind in unit.binds:
                _check_takeover(bind, bound.get(bind.name, []))


def _check_takeover(gone: _Binding, rest: list[_Binding]) -> None:
    """If an earlier value of the name stays, it would come back to life.

    A later one is no excuse: it may never run, or only after the name was used.
    """
    for other in rest:
        same = gone.source and gone.source == other.source
        if other.line <= gone.line and not same:
            raise _Rejected(
                f"without {gone.name} at line {gone.line}, the one at line {other.line} "
                f"would take its place"
            )


def _check_constant(name: str, bound: dict[str, list[_Binding]], left: ast.Module) -> None:
    """Constants are often settings, so here any other source of a value is a reason to stop."""
    everywhere = {n for node in ast.walk(left) if isinstance(node, ast.Global) for n in node.names}
    if name in bound or name in everywhere:
        raise _Rejected(f"{name} would change its value, because the file also sets it elsewhere")
    if "*" in bound:
        raise _Rejected(f"{name} could get another value from the star import in this file")
    if hasattr(builtins, name):
        raise _Rejected(f"{name} would change its value to the one that is built into Python")


def _bindings(home: ast.AST) -> dict[str, list[_Binding]]:
    """Every place that may set or delete a name of this module, class or function."""
    found: dict[str, list[_Binding]] = {}

    def add(*bindings: _Binding) -> None:
        for binding in bindings:
            found.setdefault(binding.name, []).append(binding)

    waiting = list(ast.iter_child_nodes(home))
    if isinstance(home, ast.FunctionDef | ast.AsyncFunctionDef):
        inputs = home.args
        named = [*inputs.posonlyargs, *inputs.args, *inputs.kwonlyargs, inputs.vararg, inputs.kwarg]
        add(*(_Binding(a.arg, a.lineno) for a in named if a))
    while waiting:
        node = waiting.pop()
        line = getattr(node, "lineno", 0)
        inside: set[int] = set()  # the body of a definition has names of its own
        if isinstance(node, _Definition):
            add(_Binding(node.name, line))
            inside = {id(stmt) for stmt in node.body}
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            add(_Binding(node.id, line))
        elif isinstance(node, ast.Import | ast.ImportFrom):
            add(*_imported(node))
        elif isinstance(node, ast.Global | ast.Nonlocal):  # the value lives further out
            add(*(_Binding(name, line) for name in node.names))
        elif isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            add(_Binding(node.name, line))
        elif isinstance(node, ast.MatchMapping) and node.rest:
            add(_Binding(node.rest, line))
        waiting += [child for child in ast.iter_child_nodes(node) if id(child) not in inside]
    return found
