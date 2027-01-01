"""Finds and removes unused code in every language except Python.

A thing counts as unused if its name is written nowhere except inside things that are unused too.
Names in comments, strings and files of other kinds count as a use, because they may be one.
"""

import bisect
import fnmatch
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from tree_sitter import Node

from onlydelete.config import Config
from onlydelete.detect.files import ON_PURPOSE, Files, may_be_cleaned
from onlydelete.detect.languages import (
    WORD,
    Found,
    Language,
    Settings,
    Source,
    is_module,
    language_of,
    words_in,
)
from onlydelete.detect.other_imports import Import, go_leftovers, unused_imports
from onlydelete.engine import cut
from onlydelete.models import Kind
from onlydelete.verifier import verify_file

_IN_STRING = re.compile(rb"""["'`][\w.:#/$>-]*$""")
# These comments speak about more than the code below them, so they stay.
_DIRECTIVE = re.compile(
    rb"#\s*(end)?region|eslint-(?!disable-next)|prettier-ignore-|clang-format|istanbul ignore file"
    rb"|^/[*/]\s*c8 ignore (start|stop)|MARK:"
)
_TIED = re.compile(rb"^//(go:|export\s)")
_LARGEST = 1_000_000


@dataclass(frozen=True)
class Removal:
    path: str
    kind: Kind
    name: str
    line: int


@dataclass(frozen=True)
class Kept:
    path: str
    kind: Kind
    name: str
    line: int
    reason: str


@dataclass(frozen=True)
class Edit:
    data: bytes
    cut: frozenset[int]


@dataclass(eq=False)
class _Unit:
    source: Source
    language: Language
    found: Found
    lines: tuple[int, int] | None  # None if it shares a line with something else
    start: int
    end: int
    doubt: str | None

    @property
    def line(self) -> int:
        return _first_line(self.found.last)


@dataclass
class Result:
    edits: dict[str, Edit] = field(default_factory=dict)
    removed: list[Removal] = field(default_factory=list)
    kept: list[Kept] = field(default_factory=list)


def clean_others(files: Files, config: Config) -> Result:
    """Work out one round of removals."""
    settings = Settings(config.app, files.contents)
    sources = dict(_read(files, config, settings))
    refused: dict[str, str] = {}  # files that have to stay as they are, and the reason
    while True:
        known = len(refused)
        units = [unit for s, lang in sources.values() for unit in _units(s, lang, refused, config)]
        uses = _uses(files.contents, units)
        dead = _dead(units, uses)
        result = Result()
        for path, (source, language) in sources.items():
            mine = [unit for unit in dead if unit.source is source]
            imports = [] if path in refused else unused_imports(source)
            if not mine and not imports:
                continue
            edit = _edit(source, language, mine, imports)
            if isinstance(edit, str):
                refused[path] = edit
                continue
            result.edits[path] = edit
            result.removed += [
                Removal(path, unit.found.kind, unit.found.name, unit.line) for unit in mine
            ]
            result.removed += [Removal(path, "import", i.name, i.line) for i in imports]
        if len(refused) == known:
            covered = _Covered(set(dead))
            result.kept = [
                Kept(u.source.path, u.found.kind, u.found.name, u.line, u.doubt)
                for u in units
                if u.doubt and not _is_used(u, uses, covered)
            ]
            return result


def _read(
    files: Files, config: Config, settings: Settings
) -> Iterator[tuple[str, tuple[Source, Language]]]:
    for path, data in files.contents.items():
        language = language_of(path)
        if (
            language is None
            or path not in files.editable
            or len(data) > _LARGEST
            or not may_be_cleaned(path, data, config)
        ):
            continue
        try:
            data.decode()
        except UnicodeDecodeError:
            continue
        yield path, (Source(path, data, language.parse(data), settings), language)


def _units(
    source: Source, language: Language, refused: Mapping[str, str], config: Config
) -> Iterator[_Unit]:
    for found in language.find(source):
        word = found.word
        if not WORD.fullmatch(word) or found.last.has_error:
            continue
        start, tied = _with_comments(source, found.first)
        lines = _own_lines(source, start, found.last)
        doubt = found.doubt
        dotted = f"{PurePosixPath(source.path).with_suffix('')}.{found.name}".replace("/", ".")
        if any(fnmatch.fnmatchcase(dotted, pattern) for pattern in config.keep):
            doubt = "a keep setting matches it"
        elif tied or ON_PURPOSE.search(found.last.text or b""):
            doubt = "a comment says that it is there on purpose"
        elif source.path in refused:
            doubt = refused[source.path]
        elif lines is None:
            doubt = doubt or "it shares a line with other code"
        yield _Unit(source, language, found, lines, start.start_byte, found.last.end_byte, doubt)


def _first_line(node: Node) -> int:
    return int(node.start_point.row) + 1


def _last_line(node: Node) -> int:
    """Some nodes include the line break at their end."""
    row, column = node.end_point
    return int(row) + (1 if column else 0)


def _with_comments(source: Source, node: Node) -> tuple[Node, bool]:
    """Take the comments that touch the node from above, but never the header of the file."""
    top, tied = node, False
    while (
        (above := top.prev_sibling) is not None
        and "comment" in above.type
        and _last_line(above) == _first_line(top) - 1
        and above.start_point.column == node.start_point.column
        and not source.data[above.start_byte - above.start_point.column : above.start_byte].strip()
    ):
        words = above.text or b""
        tied = tied or bool(_TIED.match(words) or ON_PURPOSE.search(words))
        if _DIRECTIVE.search(words):
            break
        top = above
    is_header = top is not node and not any(
        sibling.is_named and "comment" not in sibling.type and sibling.type != "php_tag"
        for sibling in _earlier(top)
    )
    return (node if is_header and top.parent and top.parent.parent is None else top), tied


def _earlier(node: Node) -> Iterator[Node]:
    while (before := node.prev_sibling) is not None:
        yield before
        node = before


def _own_lines(source: Source, first: Node, last: Node) -> tuple[int, int] | None:
    """The lines of a node, or None if other code is on them too."""
    data = source.data
    before = data[data.rfind(b"\n", 0, first.start_byte) + 1 : first.start_byte]
    end = last.end_byte
    if end and data[end - 1 : end] == b"\n":
        end -= 1
    newline = data.find(b"\n", end)
    after = data[end : newline if newline >= 0 else len(data)].strip()
    if before.strip() or (after and after != b";" and not re.match(rb"//|#(?!\[)|--", after)):
        return None
    if data[: first.start_byte - len(before)].rstrip(b"\r\n").endswith(b"\\"):
        return None
    return _first_line(first), _last_line(last)


Uses = dict[bytes, list[tuple[str, int]]]


def _uses(contents: Mapping[str, bytes], units: list[_Unit]) -> Uses:
    """Every place where one of the names is written. Each name is there as it is and in small."""
    names = {unit.found.word for unit in units}
    small = {u.found.word.lower() for u in units if u.language.ignores_case}
    uses: Uses = {}
    for path, data in contents.items():
        if not small and names.isdisjoint(words_in(data)):
            continue
        for match in WORD.finditer(data):
            word = match[0]
            if word in names:
                uses.setdefault(word, []).append((path, match.start()))
            if small and (low := word.lower()) in small:
                uses.setdefault(b"\0" + low, []).append((path, match.start()))
    return uses


def _dead(units: list[_Unit], uses: Uses) -> list[_Unit]:
    """Start with everything and take out what is used, until nothing changes."""
    dead = {unit for unit in units if unit.doubt is None}
    while True:
        covered = _Covered(dead)
        alive = {unit for unit in dead if _is_used(unit, uses, covered)}
        if not alive:
            inner = {u for u in dead if any(_contains(o, u) for o in covered.of(u.source.path))}
            return [unit for unit in units if unit in dead and unit not in inner]
        dead -= alive


def _contains(outer: _Unit, inner: _Unit) -> bool:
    return outer is not inner and outer.start <= inner.start and inner.end <= outer.end


class _Covered:
    """Answers quickly whether a place is inside one of the units."""

    def __init__(self, units: set[_Unit]) -> None:
        self._units: dict[str, list[_Unit]] = {}
        for unit in sorted(units, key=lambda u: u.start):
            self._units.setdefault(unit.source.path, []).append(unit)
        self._starts = {path: [u.start for u in found] for path, found in self._units.items()}

    def of(self, path: str) -> list[_Unit]:
        return self._units.get(path, [])

    def has(self, path: str, place: int) -> bool:
        found = self._units.get(path, [])
        last = bisect.bisect_right(self._starts.get(path, []), place)
        return any(unit.start <= place < unit.end for unit in found[:last])


def _is_used(unit: _Unit, uses: Uses, covered: _Covered) -> bool:
    word = unit.found.word
    places = uses.get(b"\0" + word.lower() if unit.language.ignores_case else word, [])
    for path, place in places:
        itself = path == unit.source.path and unit.start <= place < unit.end
        if itself or covered.has(path, place):
            continue
        if path == unit.source.path or not unit.found.local:
            return True
        # Only its own file can use this name, unless someone looks it up by text.
        data = unit.source.settings.contents[path]
        if _IN_STRING.search(data[max(0, data.rfind(b"\n", 0, place) + 1, place - 200) : place]):
            return True
    return False


def _edit(
    source: Source, language: Language, units: list[_Unit], imports: list[Import]
) -> Edit | str:
    """Cut, then compare what is left with the original. Return a reason if anything is off."""
    blocks = [unit.lines for unit in units if unit.lines]
    blocks += [i.lines for i in imports if i.lines]
    pieces = [i.piece for i in imports if i.piece]
    if language.module == "tree_sitter_go":
        leftovers = go_leftovers(source, blocks)
        if leftovers is None:
            return "it is not clear which imports would be left over"
        blocks += leftovers
    data, gone = cut(source.data, blocks, pieces)
    after = language.parse(data)
    if "script" in language.module and is_module(source.root) and not is_module(after):
        return "without it the file would no longer be a module"
    if _shape(after, lambda _: False) != _shape(source.root, _Gone(gone, pieces)):
        return "the code around it would be read in a different way"
    # The check shares no rules with the code above, and it has to agree.
    if problems := verify_file(source.path, source.data, data).problems:
        return f"the check of the result says: {problems[0]}"
    return Edit(data, gone)


class _Gone:
    def __init__(self, lines: frozenset[int], pieces: list[tuple[int, int]]) -> None:
        self.lines, self.pieces = lines, pieces

    def __call__(self, node: Node) -> bool:
        return _first_line(node) in self.lines or any(
            first <= node.start_byte and node.end_byte <= last for first, last in self.pieces
        )


def _shape(root: Node, gone: Callable[[Node], bool]) -> list[tuple[int, str, bytes]]:
    """Every smallest part of the code with its depth, so that any change of meaning shows."""
    parts = []
    waiting = [(root, 0)]
    while waiting:
        node, depth = waiting.pop()
        if not node.children:
            if node.start_byte < node.end_byte and not gone(node) and (node.text or b"").strip():
                parts.append((depth, node.type, (node.text or b"").strip()))
        else:
            waiting += [(child, depth + 1) for child in reversed(node.children)]
    return parts
