"""Independent proof that a change only deletes whole units.

This module must never import the engine, and it takes nothing from it except the approved list.
It does not ask what was removed. It searches for any way to turn the old file into the new one
by skipping whole units and copying every other line byte for byte. If there is none, the change
is rejected. It then compares the meaning of what is left, using the syntax tree.
"""

import ast
import io
import tokenize
import warnings
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field

from onlydelete.models import Candidate

_REGULAR_FILES = {"100644", "100755"}
_Definition = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
_Key = tuple[str, str, int]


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


@dataclass(frozen=True)
class Change:
    """One changed path between two commits. A mode of None means the file is absent."""

    path: str
    old_mode: str | None
    new_mode: str | None
    before: bytes = field(repr=False)
    after: bytes = field(repr=False)


@dataclass(frozen=True)
class _Unit:
    nodes: tuple[ast.AST, ...]
    keys: tuple[_Key, ...]
    label: RemovedUnit
    starts: tuple[int, ...]  # lines where a cut may begin, counted from 0
    stops: tuple[int, ...]  # lines where the file may resume after the cut


class _Rejected(Exception):
    """The change is not a pure deletion. The message says why."""


def verify_change(change: Change, approved: Collection[Candidate] | None = None) -> FileReport:
    """Check one changed path, including whether it was added, deleted or changed type."""
    if change.old_mode is None:
        problem = "this file was added or renamed"
    elif change.new_mode is None:
        problem = "the whole file was deleted or renamed, which is not supported yet"
    elif change.old_mode != change.new_mode:
        problem = f"the file mode changed from {change.old_mode} to {change.new_mode}"
    elif change.old_mode not in _REGULAR_FILES:
        problem = "this is not a regular file"
    elif not change.path.endswith((".py", ".pyi")):
        problem = "only Python files can be checked"
    else:
        return verify_file(change.path, change.before, change.after, approved)
    return FileReport(change.path, (problem,))


def verify_file(
    path: str, before: bytes, after: bytes, approved: Collection[Candidate] | None = None
) -> FileReport:
    """Strict mode when `approved` is given: only those candidates may be missing.

    Without it, any whole function, class, method or import may be missing.
    """
    if before == after:
        return FileReport(path)
    allowed = None
    if approved is not None:
        allowed = {(c.kind, c.qualname, c.start_line) for c in approved if c.path == path}
    try:
        if _encoding(before) != _encoding(after):
            raise _Rejected("the file encoding changed")
        old, new = _parse(before, "original"), _parse(after, "new")
        units = [u for u in _units(old, before) if allowed is None or allowed.issuperset(u.keys)]
        cuts = _explain(before.splitlines(keepends=True), after.splitlines(keepends=True), units)
        _compare_meaning(old, new, cuts)
    except _Rejected as error:
        return FileReport(path, (str(error),))
    except RecursionError:
        return FileReport(path, ("the file is nested too deeply to check",))
    lines = len(before.splitlines()) - len(after.splitlines())
    return FileReport(path, (), tuple(u.label for u in cuts), lines)


def _encoding(data: bytes) -> str:
    try:
        return tokenize.detect_encoding(io.BytesIO(data).readline)[0]
    except SyntaxError as error:
        raise _Rejected(f"the file encoding is not readable: {error}") from error


def _parse(data: bytes, which: str) -> ast.Module:
    if b"\r" in data.replace(b"\r\n", b""):
        raise _Rejected(f"the {which} file uses line endings that are not supported")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter(
                "ignore"
            )  # the project's own syntax warnings are not ours to show
            return ast.parse(data)
    except (SyntaxError, ValueError, MemoryError) as error:
        raise _Rejected(f"the {which} file does not parse: {error}") from error


def _explain(old: list[bytes], new: list[bytes], units: list[_Unit]) -> list[_Unit]:
    """Find units whose removal turns `old` into `new`, or reject.

    `reached[i]` holds every position in `new` that can be reached after reading `i` old lines,
    and how it was reached. A line is either copied exactly or skipped as part of a unit.
    """
    begins: dict[int, list[tuple[int, _Unit]]] = {}
    for unit in units:
        for start in unit.starts:
            begins.setdefault(start, []).extend((stop, unit) for stop in unit.stops)

    surplus = len(old) - len(new)
    reached: list[dict[int, tuple[int, int, _Unit | None]]] = [{} for _ in range(len(old) + 1)]
    reached[0][0] = (-1, -1, None)
    furthest = 0
    for i in range(len(old)):
        for j in reached[i]:
            furthest = max(furthest, j)
            if j < len(new) and old[i] == new[j]:
                reached[i + 1].setdefault(j + 1, (i, j, None))
            for stop, unit in begins.get(i, ()):
                if stop - j <= surplus:
                    reached[stop].setdefault(j, (i, j, unit))
    if len(new) not in reached[len(old)]:
        furthest = max(furthest, *reached[len(old)], 0)
        raise _Rejected(
            f"more than whole deletions: no set of allowed removals explains the new file "
            f"at or before line {min(furthest + 1, max(len(new), 1))}"
        )

    cuts = []
    i, j = len(old), len(new)
    while i > 0:
        i, j, cut = reached[i][j]
        if cut is not None:
            cuts.append(cut)
    return cuts[::-1]


def _units(tree: ast.Module, data: bytes) -> Iterator[_Unit]:
    """Yield every whole unit in the original file that a deletion may skip."""
    try:
        tokens = list(tokenize.tokenize(io.BytesIO(data).readline))
    except (tokenize.TokenError, SyntaxError) as error:
        raise _Rejected(f"the original file cannot be read as tokens: {error}") from error
    layout = _Layout(tokens, len(data.splitlines()))
    for node, scope, in_class in _definitions(tree, "", False):
        if isinstance(node, _Definition):
            name = scope + node.name
            is_class = isinstance(node, ast.ClassDef)
            kind = "class" if is_class else "method" if in_class else "function"
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            last = node.end_lineno or node.lineno
            if layout.is_alone(first, last):
                starts, stops = layout.edges(first, last, node.col_offset)
                label = RemovedUnit(kind, name, first, last)
                yield _Unit((node,), ((kind, name, first),), label, starts, stops)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            yield from _import_units(node, layout)


def _import_units(node: ast.Import | ast.ImportFrom, layout: "_Layout") -> Iterator[_Unit]:
    if any(a.name == "*" for a in node.names):
        return
    if isinstance(node, ast.ImportFrom) and node.module == "__future__":
        return
    bound = [(a, a.asname or a.name, a.lineno, a.end_lineno or a.lineno) for a in node.names]
    last = node.end_lineno or node.lineno
    if layout.is_alone(node.lineno, last) and layout.split.isdisjoint({node.lineno, last}):
        starts, stops = layout.edges(node.lineno, last, node.col_offset)
        label = RemovedUnit("import", ", ".join(b[1] for b in bound), node.lineno, last)
        keys = tuple(("import", name, line) for _, name, line, _ in bound)
        yield _Unit((node,), keys, label, starts, stops)
    for alias, name, first, end in bound:
        # Lines shared with the keyword, a bracket or another name are never a unit.
        others = {n for a, _, lo, hi in bound if a is not alias for n in range(lo, hi + 1)}
        if layout.holds_only_a_name(first, end) and others.isdisjoint(range(first, end + 1)):
            label = RemovedUnit("import", name, first, end)
            yield _Unit((alias,), (("import", name, first),), label, (first - 1,), (end,))


def _definitions(
    owner: ast.AST, scope: str, in_class: bool
) -> Iterator[tuple[ast.stmt, str, bool]]:
    for child in ast.iter_child_nodes(owner):
        if isinstance(child, ast.stmt):
            yield child, scope, in_class
        if isinstance(child, _Definition):
            is_class = isinstance(child, ast.ClassDef)
            inner = f"{scope}{child.name}." + ("" if is_class else "<locals>.")
            yield from _definitions(child, inner, is_class)
        elif isinstance(child, ast.stmt | ast.ExceptHandler | ast.match_case):
            yield from _definitions(child, scope, in_class)


class _Layout:
    """What sits on each line, read from tokens rather than from columns in the syntax tree."""

    def __init__(self, tokens: list[tokenize.TokenInfo], total: int) -> None:
        self.total = total
        self.comment_column: dict[int, int] = {}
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
        """A cut may also take the comments that belong to the unit, and blank lines beside it."""
        tops, bottoms = [first], [last]
        top = first
        while self.comment_column.get(top - 1) == column:
            top -= 1
        if 2 < top < first:  # a block at the top of the file is a header and has to stay
            tops.append(top)
        bottom = last
        while self.comment_column.get(bottom + 1, -1) > column:
            bottom += 1
        if bottom > last:
            bottoms.append(bottom)
        starts, stops = [], []
        for line in tops:
            starts.append(line - 1)
            while line > 1 and line - 1 not in self.used:
                line -= 1
                starts.append(line - 1)
        for line in bottoms:
            stops.append(line)
            while line < self.total and line + 1 not in self.used:
                line += 1
                stops.append(line)
        return tuple(starts), tuple(stops)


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
    if ast.dump(old) != ast.dump(new):
        raise _Rejected("the code that is left does not mean the same as before")
