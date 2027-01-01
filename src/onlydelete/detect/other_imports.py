"""Finds unused imports in languages other than Python."""

import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath

from tree_sitter import Node

from onlydelete.detect.files import ON_PURPOSE
from onlydelete.detect.languages import (
    SCRIPT_SUFFIXES,
    WORD,
    Settings,
    Source,
    is_plain_script,
    language_of,
    resolve_script,
    text,
    walk,
)

_TYPESCRIPT = (".ts", ".tsx", ".mts", ".cts")
# JSX needs some of these without writing them down.
_FOR_JSX = {"React", "h", "Fragment", "jsx", "jsxs", "createElement", "Preact"}
# With these settings TypeScript or Babel keeps an import even if nothing uses it.
_KEEPS_IMPORTS = re.compile(
    rb"verbatimModuleSyntax|preserveValueImports|importsNotUsedAsValues|onlyRemoveTypeImports"
)
# Loading these packages changes nothing outside them.
_QUIET = {
    "react", "react-dom", "react-router", "react-router-dom", "prop-types", "classnames", "clsx",
    "lodash", "lodash-es", "axios", "uuid", "date-fns", "assert", "async_hooks", "buffer",
    "child_process", "cluster", "console", "constants", "crypto", "dgram", "dns", "events", "fs",
    "http", "http2", "https", "net", "os", "path", "perf_hooks", "querystring", "readline",
    "stream", "string_decoder", "timers", "tls", "tty", "url", "util", "v8", "vm",
    "worker_threads", "zlib",
}  # fmt: skip


@dataclass(frozen=True)
class Import:
    """One unused name. It goes with whole lines, or as a piece of a line that stays."""

    name: str
    line: int
    lines: tuple[int, int] | None = None
    piece: tuple[int, int] | None = None


def unused_imports(source: Source) -> list[Import]:
    suffix = PurePosixPath(source.path).suffix
    if suffix in (".java", ".kt", ".php"):
        return list(_compile_time(source.data, source.root, suffix))
    if suffix in SCRIPT_SUFFIXES and b"import" in source.data:
        written = _written(source.data)
        return [found for node in source.root.children for found in _script(source, node, written)]
    return []


# A cleanup looks at the same files several times, and most of them stay as they are.
@lru_cache(maxsize=20_000)
def _written(data: bytes) -> Counter[str]:
    return Counter(word.decode() for word in WORD.findall(data))


@lru_cache(maxsize=20_000)
def _compile_time(data: bytes, root: Node, suffix: str) -> tuple[Import, ...]:
    """In these languages an import only makes a name shorter, so it never runs anything."""
    kinds = ("import_declaration", "import", "namespace_use_declaration")
    nodes = [node for node in root.children if node.type in kinds]
    if not nodes:
        return ()
    words = WORD.findall(data.lower() if suffix == ".php" else data)
    written = Counter(word.decode() for word in words)
    found = []
    for node in nodes:
        shown = re.fullmatch(
            r"(?:import|use)\s+(?:static\s+|function\s+|const\s+)?[\w.\\]*?(\w+)"
            r"(?:\s+as\s+(\w+))?\s*;?",
            text(node).strip(),
        )
        lines = whole_lines(data, node)
        if shown is None or lines is None:
            continue
        name = shown[2] or shown[1]
        if suffix == ".kt" and not name[:1].isupper():
            continue  # Kotlin can use an operator or a delegate without writing its name
        key = name.lower() if suffix == ".php" else name
        inside = [w.lower() if suffix == ".php" else w for w in re.findall(r"\w+", text(node))]
        if written[key] == inside.count(key):
            found.append(Import(name, lines[0], lines))
    return tuple(found)


def _script(source: Source, node: Node, written: Counter[str]) -> Iterator[Import]:
    clause = next((c for c in node.named_children if c.type == "import_clause"), None)
    if node.type != "import_statement" or clause is None or node.has_error:
        return
    first = next((c for c in clause.named_children if c.type == "identifier"), None)
    group = next((c for c in clause.named_children if c.type == "named_imports"), None)
    whole = next((c for c in clause.named_children if c.type == "namespace_import"), None)
    parts = [c for c in group.named_children if c.type == "import_specifier"] if group else []
    bound = [(part, _bound_name(part)) for part in (*filter(None, [first, whole]), *parts)]
    inside = Counter(w.decode() for w in WORD.findall(node.text or b""))
    unused = [
        (part, name)
        for part, name in bound
        if name not in _FOR_JSX and written[name] == inside[name] and re.fullmatch(r"\w+", name)
    ]
    if not unused:
        return
    if len(unused) == len(bound):
        lines = whole_lines(source.data, node)
        if lines and _can_go(source, node):
            for part, name in unused:
                yield Import(name, int(part.start_point.row) + 1, lines)
        return
    names = [part for part, _ in unused if part in parts]
    if group is not None and len(names) == len(parts):
        # Everything in the braces goes, so the braces go too.
        if first is not None and first not in [part for part, _ in unused]:
            piece = (first.end_byte, group.end_byte)
            if b"\n" not in source.data[slice(*piece)]:
                for part, name in unused:
                    yield Import(name, int(part.start_point.row) + 1, piece=piece)
        return
    for part, name in unused:
        if part is not whole:
            yield _one_name(source, part, name)


def _bound_name(part: Node) -> str:
    if part.type == "identifier":
        return text(part)
    if part.type == "namespace_import":
        return text(part.named_children[-1])
    named = part.child_by_field_name("alias") or part.child_by_field_name("name")
    return text(named) if named else ""


def _one_name(source: Source, part: Node, name: str) -> Import:
    """Take the name and one comma. A name on a line of its own takes the line."""
    data, start, end = source.data, part.start_byte, part.end_byte
    line = int(part.start_point.row) + 1
    after = re.compile(rb"[ \t]*,[ \t]*").match(data, end)
    left = data[data.rfind(b"\n", 0, start) + 1 : start]
    newline = data.find(b"\n", end)
    right = data[after.end() if after else end : newline].strip()
    if not left.strip() and not right:
        return Import(name, line, (line, int(part.end_point.row) + 1))
    if after:
        return Import(name, line, piece=(start, after.end()))
    before = re.search(rb",[ \t]*$", data[:start])
    return Import(name, line, piece=(before.start() if before else start, end))


def whole_lines(data: bytes, node: Node) -> tuple[int, int] | None:
    left = data[data.rfind(b"\n", 0, node.start_byte) + 1 : node.start_byte]
    newline = data.find(b"\n", node.end_byte)
    right = data[node.end_byte : newline if newline >= 0 else len(data)].strip()
    above = data[: node.start_byte].splitlines()[-2:]
    if (
        left.strip()
        or not re.fullmatch(rb";?\s*((//|#).*)?", right)
        or ON_PURPOSE.search(right + b"".join(above))
        or data[node.end_byte - 1 : node.end_byte] == b"\n"
    ):
        return None
    return int(node.start_point.row) + 1, int(node.end_point.row) + 1


def _can_go(source: Source, node: Node) -> bool:
    """Loading a script runs it. So the whole import goes only if that changes nothing."""
    origin = node.child_by_field_name("source")
    target = text(origin).strip("\"'`") if origin else ""
    if any(child.type == "type" for child in node.children):
        return True
    if source.path.endswith(_TYPESCRIPT) and not _keeps_imports(source.settings):
        return True
    others = [n for n in source.root.children if n is not node and n.type == "import_statement"]
    if any(
        (o := other.child_by_field_name("source")) is not None
        and text(o).strip("\"'`") == target
        and not any(child.type == "type" for child in other.children)
        and next((c for c in other.named_children if c.type == "import_clause"), None) is None
        for other in others
    ):
        return True
    return _is_quiet(source.settings, source.path, target, frozenset())


@lru_cache(maxsize=1)
def _keeps_imports(settings: Settings) -> bool:
    return any(_KEEPS_IMPORTS.search(data) for data in settings.contents.values())


def _is_quiet(settings: Settings, path: str, target: str, seen: frozenset[str]) -> bool:
    if not target.startswith("."):
        return target.removeprefix("node:").partition("/")[0] in _QUIET
    found = list(resolve_script(settings, path, target))
    return len(found) == 1 and (found[0] in seen or _file_is_quiet(settings, found[0], seen))


@lru_cache(maxsize=4096)
def _file_is_quiet(settings: Settings, path: str, seen: frozenset[str]) -> bool:
    language = language_of(path)
    if language is None or len(seen) > 20:
        return False
    root = language.parse(settings.contents[path])
    for node in root.children:
        if origin := node.child_by_field_name("source"):
            target = text(origin).strip("\"'`")
            if not _is_quiet(settings, path, target, seen | {path}):
                return False
        elif not is_plain_script(node):
            return False
    return not root.has_error


# Go does not compile with an unused import, so the imports that a cut leaves over go with it.


def go_leftovers(source: Source, blocks: Sequence[tuple[int, int]]) -> list[tuple[int, int]] | None:
    """Return the lines of the imports that only the cut code used, or None if that is unclear."""
    gone = {line for first, last in blocks for line in range(first, last + 1)}
    before: set[str] = set()
    after: set[str] = set()
    for node in walk(source.root):
        if node.type in ("selector_expression", "qualified_type"):
            owner = node.named_children[0]
            if owner.type in ("identifier", "package_identifier"):
                before.add(text(owner))
                if int(node.start_point.row) + 1 not in gone:
                    after.add(text(owner))
    lost = before - after
    if not lost:
        return []
    found = []
    for declaration in source.root.children:
        if declaration.type != "import_declaration":
            continue
        specs = [n for n in walk(declaration) if n.type == "import_spec"]
        leaving = []
        for spec in specs:
            names = _go_names(spec)
            if not names:
                continue  # `_` and `.` are there for what they do
            if not names & before:
                return None  # the name of this package is not the one in its path
            if not names & after:
                leaving.append(spec)
        if leaving and len(leaving) == len(specs):
            leaving = [declaration]
        for node in leaving:
            lines = whole_lines(source.data, node)
            if lines is None and b"//" not in (node.text or b""):
                return None
            found.append(lines or (int(node.start_point.row) + 1, int(node.end_point.row) + 1))
    return found


def _go_names(spec: Node) -> set[str]:
    alias = spec.child_by_field_name("name")
    if alias is not None:
        return {text(alias)} - {"_", "."}
    path = spec.child_by_field_name("path")
    parts = text(path).strip('"`').split("/") if path else [""]
    if len(parts) > 1 and re.fullmatch(r"v\d+", parts[-1]):
        parts.pop()
    last = re.sub(r"\.v\d+$", "", parts[-1])
    plain = re.sub(r"^go-|-go$|\.go$|^go\.", "", last)
    return {last, plain, last.replace("-", "_"), last.replace("-", ""), plain.replace("-", "")}
