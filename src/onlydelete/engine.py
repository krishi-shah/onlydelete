"""Performs deletions. It only ever cuts whole lines, and it refuses whenever it is unsure."""

import ast
import builtins
import codecs
import hashlib
import io
import re
import tokenize
import warnings
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property, lru_cache

from onlydelete.models import Candidate, Kind

_LINE = re.compile(rb"[^\n]*\n|[^\n]+")
_WORD = re.compile(r"[^\W\d]\w*")
_PLAIN_DATA = (
    ast.Constant | ast.Tuple | ast.List | ast.Set | ast.Dict | ast.UnaryOp | ast.BinOp
    | ast.unaryop | ast.operator | ast.expr_context
)  # fmt: skip
_PLAIN_TYPE = _PLAIN_DATA | ast.Name | ast.Attribute | ast.Subscript
_AFTER_NAME = re.compile(rb"\s*(,?)\s*(?:#.*)?")


@dataclass(frozen=True)
class Refusal:
    candidate: Candidate
    reason: str


@dataclass(frozen=True)
class Deletion:
    source: bytes
    deleted: tuple[Candidate, ...]
    refused: tuple[Refusal, ...]
    cut: frozenset[int] = frozenset()


_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


class _Unreadable(Exception):
    """The file cannot be edited safely. The message says why."""


@dataclass(eq=False)
class _Unit:
    kind: Kind
    qualname: str
    first: int
    last: int
    stmt: ast.stmt
    block: list[ast.stmt]
    owner: ast.AST
    ancestors: tuple[ast.stmt, ...]
    alias: ast.alias | None = None

    @property
    def key(self) -> tuple[str, str, int]:
        return self.kind, self.qualname, self.first


class _Source:
    """A file that was read once. Nothing changes it afterwards."""

    def __init__(self, data: bytes) -> None:
        if re.search(rb"\r(?!\n)", data):
            raise _Unreadable("the file uses line endings that Only Delete does not support")
        self.lines: list[bytes] = _LINE.findall(data)
        self.has_bom = data.startswith(codecs.BOM_UTF8)
        try:
            encoding = self.encoding = _encoding(data)
            self.tree = _parse(data)
            # Column offsets from `ast` count UTF-8 bytes, whatever the file's own encoding is.
            self.utf8 = [line.decode(encoding).encode() for line in self.lines]
            self.comments = {
                token.start[0]: token.start[1]
                for token in tokenize.tokenize(io.BytesIO(data).readline)
                if token.type == tokenize.COMMENT and not token.line[: token.start[1]].strip()
            }
        except (SyntaxError, ValueError, LookupError, RecursionError, MemoryError) as error:
            raise _Unreadable(f"the file does not parse: {error}") from error
        code = [stmt for stmt in self.tree.body if not _is_string(stmt)]
        self.first_code = code[0].lineno if code else 0
        self.units = list(self._walk(self.tree, "", False, ()))

    def _walk(
        self, owner: ast.AST, prefix: str, in_class: bool, ancestors: tuple[ast.stmt, ...]
    ) -> Iterator[_Unit]:
        for _, value in ast.iter_fields(owner):
            if not isinstance(value, list):
                continue
            for child in value:
                if isinstance(child, ast.ExceptHandler | ast.match_case):
                    yield from self._walk(child, prefix, in_class, ancestors)
                if not isinstance(child, ast.stmt):
                    continue
                inner, inner_class = prefix, in_class
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                    is_class = isinstance(child, ast.ClassDef)
                    kind: Kind = "class" if is_class else "method" if in_class else "function"
                    name = prefix + child.name
                    first = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                    yield _Unit(kind, name, first, _end(child), child, value, owner, ancestors)
                    inner = name + ("." if is_class else ".<locals>.")
                    inner_class = is_class
                elif isinstance(child, ast.Import | ast.ImportFrom):
                    if isinstance(child, ast.ImportFrom) and child.module == "__future__":
                        continue
                    for alias in child.names:
                        if alias.name != "*":
                            bound = alias.asname or alias.name
                            first, last = alias.lineno, alias.end_lineno or alias.lineno
                            yield _Unit(
                                "import", bound, first, last, child, value, owner, ancestors, alias
                            )
                elif owner is self.tree and (constant := _constant_name(child)):
                    first, last = child.lineno, _end(child)
                    yield _Unit("constant", constant, first, last, child, value, owner, ancestors)
                yield from self._walk(child, inner, inner_class, (*ancestors, child))

    def owns_its_lines(self, unit: _Unit) -> bool:
        """True if nothing but the statement and comments sit on the statement's lines."""
        stmt = unit.stmt
        first, column, marker = stmt.lineno, stmt.col_offset, b""
        decorators = getattr(stmt, "decorator_list", [])
        if decorators:
            first, column, marker = decorators[0].lineno, decorators[0].col_offset, b"@"
        before = self.utf8[first - 1][:column]
        if first == 1:
            before = before.removeprefix(codecs.BOM_UTF8)
        after = self.utf8[_end(stmt) - 1][stmt.end_col_offset :].strip()
        return (
            before.strip() == marker
            and (not after or after.startswith(b"#"))
            and not self._continues(first)
        )

    def name_owns_its_lines(self, unit: _Unit) -> bool:
        """True if one imported name can go without rewriting a line that stays."""
        alias, stmt = unit.alias, unit.stmt
        if alias is None or not isinstance(stmt, ast.ImportFrom):
            return False
        before = self.utf8[unit.first - 1][: alias.col_offset]
        after = _AFTER_NAME.fullmatch(self.utf8[unit.last - 1][alias.end_col_offset :].rstrip())
        return (
            not before.strip()
            and after is not None
            and (bool(after[1]) or alias is stmt.names[-1])
            and not self._continues(unit.first)
        )

    @cached_property
    def words(self) -> Counter[str]:
        return Counter(word for line in self.utf8 for word in _WORD.findall(line.decode()))

    @cached_property
    def has_star_import(self) -> bool:
        return any(isinstance(n, ast.alias) and n.name == "*" for n in ast.walk(self.tree))

    def _continues(self, line: int) -> bool:
        return line > 1 and self.utf8[line - 2].rstrip(b"\r\n").endswith(b"\\")


@lru_cache(maxsize=10_000)
def _read(data: bytes) -> _Source:
    return _Source(data)


def _parse(data: bytes) -> ast.Module:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the project's own syntax warnings are not ours to show
        return ast.parse(data)


def _constant_name(stmt: ast.stmt) -> str | None:
    """The name, if the statement only gives plain data to one name."""
    types: list[ast.AST] = []
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        target = stmt.targets[0]
    elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        target, types = stmt.target, list(ast.walk(stmt.annotation))
    else:
        return None
    assert stmt.value is not None
    plain = all(isinstance(part, _PLAIN_DATA) for part in ast.walk(stmt.value))
    if not isinstance(target, ast.Name) or not plain:
        return None
    if re.fullmatch(r"__.*__", target.id) or not all(isinstance(t, _PLAIN_TYPE) for t in types):
        return None
    return target.id


def _encoding(data: bytes) -> str:
    return tokenize.detect_encoding(io.BytesIO(data).readline)[0]


def _damage(original: bytes, result: bytes, encoding: str) -> str | None:
    """Last check on the whole result, for effects that no single unit shows."""
    try:
        if _encoding(result) != encoding:
            return "a comment would move up and change the file encoding"
        if result.startswith(b"#!") and not original.startswith(b"#!"):
            return "a comment would move to the top and become a shebang"
        _parse(result)
    except (SyntaxError, ValueError) as error:
        return f"the result would not parse: {error}"
    return None


def _end(node: ast.stmt) -> int:
    return node.end_lineno or node.lineno


def candidates_in(path: str, source: bytes) -> list[Candidate]:
    """List everything in a file that the engine knows how to delete."""
    try:
        return _candidates(path, source, _read(source))
    except _Unreadable:
        return []


def definitions_in(
    path: str, source: bytes
) -> tuple[ast.Module, list[tuple[Candidate, ast.stmt]]] | None:
    """Return the tree and its functions, classes and methods, or None if it is unreadable."""
    try:
        parsed = _read(source)
    except _Unreadable:
        return None
    found = zip(_candidates(path, source, parsed), parsed.units, strict=True)
    return parsed.tree, [(c, unit.stmt) for c, unit in found if isinstance(unit.stmt, _DEFINITIONS)]


def _candidates(path: str, source: bytes, parsed: _Source) -> list[Candidate]:
    digest = hashlib.sha256(source).hexdigest()
    seen: Counter[tuple[str, str]] = Counter()
    found = []
    for unit in parsed.units:
        seen[unit.kind, unit.qualname] += 1
        # The position among equal names keeps IDs unique without tying them to line numbers.
        parts = (path, unit.qualname, unit.kind, str(seen[unit.kind, unit.qualname]))
        unit_id = hashlib.sha256("\0".join(parts).encode()).hexdigest()[:12]
        found.append(
            Candidate(unit_id, unit.kind, path, unit.qualname, unit.first, unit.last, digest)
        )
    return found


def delete(source: bytes, approved: Sequence[Candidate]) -> Deletion:
    """Remove the approved candidates from one file, or say why each one has to stay."""
    try:
        parsed = _read(source)
    except _Unreadable as error:
        return Deletion(source, (), tuple(Refusal(c, str(error)) for c in approved))

    digest = hashlib.sha256(source).hexdigest()
    by_key: dict[tuple[str, str, int], list[_Unit]] = {}
    for unit in parsed.units:
        by_key.setdefault(unit.key, []).append(unit)

    chosen: dict[Candidate, _Unit] = {}
    reasons: dict[Candidate, str] = {}
    for candidate in approved:
        matches = by_key.get((candidate.kind, candidate.qualname, candidate.start_line), [])
        if candidate.file_sha256 != digest:
            reasons[candidate] = "the file changed since the scan"
        elif len(matches) != 1:
            reasons[candidate] = "no single matching function, class or import is at that line"
        else:
            chosen[candidate] = matches[0]

    refused = _refusals(parsed, set(chosen.values()))
    reasons |= {c: refused[u] for c, u in chosen.items() if u in refused}
    removed = [u for u in chosen.values() if u not in refused]
    gone = _lines_to_cut(parsed, removed)
    kept = b"".join(line for n, line in enumerate(parsed.lines, 1) if n not in gone)
    if problem := _damage(source, kept, parsed.encoding):
        return Deletion(source, (), tuple(Refusal(c, reasons.get(c, problem)) for c in approved))
    return Deletion(
        kept,
        tuple(c for c in approved if c not in reasons),
        tuple(Refusal(c, reasons[c]) for c in approved if c in reasons),
        frozenset(gone),
    )


def cut(
    source: bytes, blocks: Sequence[tuple[int, int]], pieces: Sequence[tuple[int, int]] = ()
) -> tuple[bytes, frozenset[int]]:
    """Cut from a file in any language. Return the rest and the numbers of the lines that went.

    Blocks are whole lines, from the first to the last. Pieces are byte positions inside a line.
    """
    lines: list[bytes] = _LINE.findall(source)
    gone = {n for first, last in blocks for n in range(first, last + 1)}
    gone |= _extra_blanks(blocks, gone, [not line.strip() for line in lines])
    kept = []
    start = 0
    for number, line in enumerate(lines, 1):
        if number not in gone:
            for first, last in sorted(pieces, reverse=True):
                if start <= first and last <= start + len(line):
                    line = line[: first - start] + line[last - start :]
            kept.append(line)
        start += len(lines[number - 1])
    return b"".join(kept), frozenset(gone)


def _whole_statements(units: set[_Unit]) -> set[ast.stmt]:
    """Statements that go completely. An import goes only when all of its names go."""
    names: dict[ast.stmt, set[ast.alias]] = {}
    whole = set()
    for unit in units:
        if unit.alias is None:
            whole.add(unit.stmt)
        else:
            names.setdefault(unit.stmt, set()).add(unit.alias)
    for stmt, aliases in names.items():
        if isinstance(stmt, ast.Import | ast.ImportFrom) and len(aliases) == len(stmt.names):
            whole.add(stmt)
    return whole


def _refusals(parsed: _Source, chosen: set[_Unit]) -> dict[_Unit, str]:
    """Refusing one unit can make another unsafe, so repeat until nothing changes."""
    refused: dict[_Unit, str] = {}
    while True:
        active = chosen - refused.keys()
        whole = _whole_statements(active)
        new = {}
        for unit in active:
            if whole.isdisjoint(unit.ancestors) and (
                reason := _reason_to_keep(parsed, unit, whole)
            ):
                new[unit] = reason
        if not new:
            return refused
        refused |= new


def _is_probe(unit: _Unit) -> bool:
    """True for an import in a `try` body, where a failing import can be the whole point."""
    child = unit.stmt
    for parent in reversed(unit.ancestors):
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef):
            return False
        if isinstance(parent, ast.Try | ast.TryStar) and child in parent.body:
            return True
        child = parent
    return False


def _brings_back_another(parsed: _Source, unit: _Unit, whole: set[ast.stmt]) -> bool:
    """True if the same scope sets this name further up, in code that stays."""
    homes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    home = next((a for a in reversed(unit.ancestors) if isinstance(a, homes)), parsed.tree)
    name = unit.qualname if unit.alias is not None else unit.qualname.rpartition(".")[2]
    waiting: list[ast.AST] = [*home.body, *([home.args] if hasattr(home, "args") else [])]
    while waiting:
        node = waiting.pop()
        if node in whole or getattr(node, "lineno", 0) > unit.first or node is unit.alias:
            continue
        names: list[str | None]
        if isinstance(node, ast.alias):
            names = [node.asname or node.name, node.name.partition(".")[0]]
        elif isinstance(node, ast.Name):
            names = [] if isinstance(node.ctx, ast.Load) else [node.id]
        else:
            fields = ("name", "rest", "arg")
            names = [*getattr(node, "names", []), *(getattr(node, f, None) for f in fields)]
        if name in names or name.partition(".")[0] in names:
            return True
        if isinstance(node, homes):
            waiting += node.decorator_list
        else:
            waiting += ast.iter_child_nodes(node)
    return False


def _reason_to_keep(parsed: _Source, unit: _Unit, whole: set[ast.stmt]) -> str | None:
    if unit.alias is not None and _is_probe(unit):
        return "the import is inside a try block, so it may test whether something is available"
    if unit.stmt not in whole:
        if _brings_back_another(parsed, unit, whole):
            return "an earlier import of the same name would take its place"
        if parsed.name_owns_its_lines(unit):
            return None
        return "removing this name would rewrite a line that other names still use"
    if not parsed.owns_its_lines(unit):
        return "it shares a line with other code"
    if unit.first == 1 and parsed.has_bom:
        return "the line starts with a byte order mark"
    if _brings_back_another(parsed, unit, whole):
        return "an earlier definition of the same name would take its place"
    if unit.kind == "constant" and (reason := _constant_has_to_stay(parsed, unit)):
        return reason
    rest = [stmt for stmt in unit.block if stmt not in whole]
    if not rest and not isinstance(unit.owner, ast.Module):
        return "the block around it would be left empty"
    holds_docstring = isinstance(
        unit.owner, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
    )
    if holds_docstring and rest and rest[0] is not unit.block[0] and _is_string(rest[0]):
        return "the text after it would turn into a docstring"
    return None


def _constant_has_to_stay(parsed: _Source, unit: _Unit) -> str | None:
    if parsed.words[unit.qualname] != 1:
        return "its name is written again in this file"
    if parsed.has_star_import or hasattr(builtins, unit.qualname):
        return "its name could get another value"
    below = unit.block[unit.block.index(unit.stmt) + 1 :]
    if below and _is_string(below[0]):
        return "the text below it describes it"
    return None


def _is_string(stmt: ast.stmt) -> bool:
    return (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    )


def _lines_to_cut(parsed: _Source, units: list[_Unit]) -> set[int]:
    whole = _whole_statements(set(units))
    cut: set[int] = set()
    spans = []
    for unit in units:
        if unit.stmt not in whole:
            cut.update(range(unit.first, unit.last + 1))
            continue
        first = unit.first if unit.alias is None else unit.stmt.lineno
        last = _end(unit.stmt)
        column = unit.stmt.col_offset
        # A comment above an import is usually a heading or a license, so it always stays.
        if unit.alias is None:
            top = first
            while parsed.comments.get(top - 1) == column:
                top -= 1
            # Comments above all code are a header: a shebang, encoding, license or metadata.
            if top > parsed.first_code:
                first = top
            while parsed.comments.get(last + 1, -1) > column:
                last += 1
        cut.update(range(first, last + 1))
        spans.append((first, last))
    return cut | _extra_blanks(spans, cut, [not line.strip() for line in parsed.lines])


def _extra_blanks(
    spans: Sequence[tuple[int, int]], already_cut: set[int], blank: Sequence[bool]
) -> set[int]:
    """Each cut leaves two blank gaps next to each other. Keep the longer one."""
    cut, total = set(already_cut), len(blank)
    for first, last in spans:
        above, below = first - 1, last + 1
        while above >= 1 and (above in cut or blank[above - 1]):
            above -= 1
        while below <= total and (below in cut or blank[below - 1]):
            below += 1
        gap_above = [n for n in range(first - 1, above, -1) if n not in cut]
        gap_below = [n for n in range(last + 1, below) if n not in cut]
        if below > total:
            cut.update(gap_above + gap_below)
        else:
            cut.update(gap_above if len(gap_above) < len(gap_below) else gap_below)
    return cut - already_cut
