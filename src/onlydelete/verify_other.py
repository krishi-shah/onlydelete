"""The check for languages other than Python. See verifier.py, which uses it.

It works in the same way. Every line of the old file is copied or belongs to a whole unit that is
gone, and what is left must still be read as the same code. It must never import the engine or
the finder, because it also checks what those did.
"""

import bisect
import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from tree_sitter import Node

from onlydelete import grammars
from onlydelete.explain import SEARCH_LIMIT, Rejected, RemovedUnit, explain

_LARGEST = 2_000_000
_SCRIPT = {
    "function_declaration": "function", "generator_function_declaration": "function",
    "class_declaration": "class", "abstract_class_declaration": "class",
    "interface_declaration": "type", "type_alias_declaration": "type", "enum_declaration": "type",
    "method_definition": "function", "lexical_declaration": "constant",
    "variable_declaration": "constant",
}  # fmt: skip
_C = {
    "function_definition": "function", "declaration": "declaration", "type_definition": "type",
    "struct_specifier": "type", "union_specifier": "type", "enum_specifier": "type",
    "class_specifier": "class", "field_declaration": "declaration",
}  # fmt: skip


@dataclass(frozen=True)
class _Language:
    title: str
    module: str
    kinds: dict[str, str]  # every type of node that is a whole unit, and what to call it
    loader: str = "language"

    @property
    def is_script(self) -> bool:
        return self.kinds is _SCRIPT


_TS = _Language("TypeScript", "tree_sitter_typescript", _SCRIPT, "language_typescript")
_TSX = _Language("TypeScript", "tree_sitter_typescript", _SCRIPT, "language_tsx")
_JS = _Language("JavaScript", "tree_sitter_javascript", _SCRIPT)
_CPP = _Language("C++", "tree_sitter_cpp", _C)
_BASH = _Language("Bash", "tree_sitter_bash", {"function_definition": "function"})
_LANGUAGES = {
    ".js": _JS, ".jsx": _JS, ".mjs": _JS, ".cjs": _JS,
    ".ts": _TS, ".mts": _TS, ".cts": _TS, ".tsx": _TSX,
    ".c": _Language("C", "tree_sitter_c", _C),
    ".cc": _CPP, ".cpp": _CPP, ".cxx": _CPP, ".hpp": _CPP, ".hh": _CPP, ".hxx": _CPP, ".h": _CPP,
    ".sh": _BASH, ".bash": _BASH,
    ".go": _Language("Go", "tree_sitter_go", {
        "function_declaration": "function", "method_declaration": "method",
        "type_declaration": "type", "type_spec": "type", "type_alias": "type",
        "const_declaration": "constant", "const_spec": "constant",
        "var_declaration": "constant", "var_spec": "constant",
        "import_declaration": "import", "import_spec": "import",
    }),
    ".rs": _Language("Rust", "tree_sitter_rust", {
        "function_item": "function", "struct_item": "type", "enum_item": "type",
        "union_item": "type", "type_item": "type", "trait_item": "type", "const_item": "constant",
        "static_item": "constant", "mod_item": "module", "impl_item": "impl",
        "macro_definition": "macro", "use_declaration": "import",
    }),
    ".java": _Language("Java", "tree_sitter_java", {
        "method_declaration": "function", "class_declaration": "class", "enum_declaration": "class",
        "interface_declaration": "class", "record_declaration": "class",
        "annotation_type_declaration": "class", "field_declaration": "constant",
        "import_declaration": "import",
    }),
    ".cs": _Language("C#", "tree_sitter_c_sharp", {
        "method_declaration": "function", "class_declaration": "class",
        "struct_declaration": "class", "interface_declaration": "class",
        "record_declaration": "class", "enum_declaration": "class",
        "field_declaration": "constant",
    }),
    ".php": _Language("PHP", "tree_sitter_php", {
        "function_definition": "function", "method_declaration": "function",
        "class_declaration": "class", "interface_declaration": "class",
        "trait_declaration": "class", "enum_declaration": "class",
        "const_declaration": "constant", "namespace_use_declaration": "import",
    }, "language_php"),
    ".kt": _Language("Kotlin", "tree_sitter_kotlin", {
        "function_declaration": "function", "class_declaration": "class",
        "object_declaration": "class", "import": "import",
    }),
    ".swift": _Language("Swift", "tree_sitter_swift", {
        "function_declaration": "function", "class_declaration": "class",
        "protocol_declaration": "type",
    }),
    ".scala": _Language("Scala", "tree_sitter_scala", {
        "function_definition": "function", "class_definition": "class",
        "object_definition": "class", "trait_definition": "class", "import_declaration": "import",
    }),
    ".rb": _Language("Ruby", "tree_sitter_ruby", {
        "method": "function", "singleton_method": "function", "class": "class",
        "module": "module",
    }),
    ".lua": _Language("Lua", "tree_sitter_lua", {"function_declaration": "function"}),
}  # fmt: skip

_WRAPPERS = {"export_statement", "template_declaration"}
_RUBY_WRAPPERS = {
    b"private", b"protected", b"public", b"module_function", b"private_class_method",
    b"public_class_method",
}  # fmt: skip
# These stand in front of a unit as nodes of their own. Left behind, they would mean the next one.
_IN_FRONT = {"attribute_item", "decorator", "annotation", "attribute", "attribute_list"}
_RUBY_IN_FRONT = {b"sig", b"desc"}
# So do these comments. They tell a tool how to treat the code below them.
_FOR_NEXT = re.compile(
    rb"@ts-(ignore|expect)|next-line|NEXTLINE|ignore next|prettier-ignore(?!-)|biome-ignore"
    rb"|^//(go:(?!build|generate)|export |nolint)|shellcheck (disable|source)|phpcs:ignore"
    rb"|@phpstan-ignore|noinspection"
)
# In these languages, a program can read such a comment, or it is a part of the code.
_COMMENTS_AS_CODE = {"PHP": b"/**", "Rust": b"///"}
# And these speak about more than the next thing, so they never belong to it.
_FOR_MORE = re.compile(
    rb"#\s*(end)?region|eslint-(disable|enable)(?!-)|prettier-ignore-|clang-format|MARK:"
    rb"|^//\s*(go:(build|generate)|\+build)"
)
# At the top of a file, these change how all of it is read.
_FOR_FILE = re.compile(
    rb"^#!|^///\s*<|@ts-|@jsx|@flow|@jest|coding[:=]|frozen_string_literal|warn_indent"
    rb"|shareable_constant|typed:|go:build|\+build|eslint-|shellcheck|//>|-\*-"
)
_USES_CGO = re.compile(rb'(?m)^\s*(import\s+)?"C"')
_CLASS = re.compile(
    r"class|interface|(?<!con)struct|record|impl_item|trait|object|enum|extension|protocol|^module$"
)
_ACCESS = {b".", b"->", b"?.", b"?->", b"::", b"&.", b"$"}
_SELF = {b"this", b"self", b"$this", b"Self", b"super", b"static", b"base"}
_NOT_A_USE = {"package_clause", "package_header", "package_declaration", "package_identifier"}
_DATA = {
    "array", "object", "pair", "property_identifier", "string", "string_fragment", "number",
    "escape_sequence", "true", "false", "null", "undefined", "unary_expression", "template_string",
    "as_expression", "satisfies_expression", "parenthesized_expression", "regex", "regex_pattern",
    "regex_flags", "expression_list", "composite_literal", "literal_value", "literal_element",
    "keyed_element", "slice_type", "map_type", "array_type", "type_identifier", "predefined_type",
    "interpreted_string_literal_content", "raw_string_literal_content", "nil", "integer", "float",
    "boolean", "string_content", "string_value", "encapsed_string", "string_literal_content",
    "character_literal_content", "unary_op_expression", "prefix_unary_expression",
}  # fmt: skip


@dataclass(frozen=True, eq=False)
class _Scope:
    """A node with others inside."""

    kind: str
    parent: "_Scope | None"
    depth: int
    start: int
    end: int


@dataclass(frozen=True, eq=False)
class _Token:
    """A smallest part of the code. Text that the parser skipped counts as one too."""

    kind: str
    text: bytes
    home: _Scope
    start: int
    end: int
    first: int  # lines, counted from 0
    last: int

    @property
    def is_comment(self) -> bool:
        return "comment" in self.kind


@dataclass(frozen=True)
class Cut:
    """A whole unit, or the names that an import lost."""

    label: RemovedUnit
    names: tuple[bytes, ...]  # nothing in the rest of the file may use these
    home: _Scope | None  # the class that it is a member of
    starts: tuple[int, ...]
    stops: tuple[int, ...]
    takes_blanks: bool = True
    rewritten: range = range(0)
    replaces: str | None = None  # the reason why something else would take its place


@dataclass(frozen=True)
class _Import:
    """An import or `export { a }` of a script. `rest` is all that is on its lines but the names."""

    kind: str
    lines: range
    rest: tuple[tuple[str, bytes], ...]
    names: tuple[tuple[bytes, bytes, int], ...]  # the text, the name that it sets, and the line
    comments: Counter[bytes]
    endings: tuple[bytes, ...]


@dataclass
class _File:
    language: _Language
    data: bytes
    root: Node
    tokens: list[_Token] = field(default_factory=list)
    nodes: list[tuple[Node, _Scope]] = field(default_factory=list)  # every possible unit
    imports: list[Node] = field(default_factory=list)
    blanks: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        self.code = [token for token in self.tokens if not token.is_comment]
        self.code_starts = [token.start for token in self.code]
        self.starts = [token.start for token in self.tokens]
        code = (n for n, t in enumerate(self.tokens) if not t.is_comment and t.kind != "php_tag")
        self.first_code = next(code, len(self.tokens))
        self.groups: dict[int, bool] = {}  # in Go, by where they start

    def at(self, place: int) -> int:
        """The number of the first token that starts at this place or after it."""
        return bisect.bisect_left(self.starts, place)


def is_supported(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in _LANGUAGES


def verify_other(path: str, before: bytes, after: bytes) -> list[Cut]:
    """Return what is gone, or reject the change."""
    language = _LANGUAGES[PurePosixPath(path).suffix.lower()]
    old, new = _read(language, before, "original"), _read(language, after, "new")
    units = [unit for node, scope in old.nodes if (unit := _unit(old, node, scope))]
    lines = before.splitlines(True), after.splitlines(True)
    shorten = _shortener(old, new, *lines) if old.imports else None
    cuts = explain(*lines, units, old.blanks, shorten)
    left = _without(old, cuts)
    rewritten = {line for cut in cuts for line in cut.rewritten}
    if _shape(left) != _shape([token for token in new.code if token.first not in rewritten]):
        raise Rejected("the code that is left would be read in a different way")
    _check_top(old, new)
    if language.is_script:
        _check_script(old, new, left)
    lost_import = any(cut.label.kind == "import" for cut in cuts)
    if lost_import and language.title == "Go" and _USES_CGO.search(before):
        raise Rejected("this file uses cgo, where a comment above an import is code")
    uses = _Uses(old, left)
    for cut in cuts:
        uses.check(cut)
    return cuts


# Reading


def _read(language: _Language, data: bytes, which: str) -> _File:
    if len(data) > _LARGEST:
        raise Rejected("the file is too large to check")
    if b"\r" in data.replace(b"\r\n", b""):
        raise Rejected(f"the {which} file uses line endings that are not supported")
    try:
        text = data.decode()
    except UnicodeDecodeError as error:
        raise Rejected(f"the {which} file is not UTF-8") from error
    if "\0" in text or "\u2028" in text or "\u2029" in text:  # these can end a comment
        raise Rejected(f"the {which} file holds characters that are not supported")
    root = grammars.parse(language.module, language.loader, data)
    if root.has_error:
        raise Rejected(f"the {which} file has code that the {language.title} parser cannot read")
    return _take_apart(language, data, root)


def _take_apart(language: _Language, data: bytes, root: Node) -> _File:
    begins = [0, *(match.end() for match in re.finditer(rb"\n", data))]
    tokens: list[_Token] = []
    nodes: list[tuple[Node, _Scope]] = []
    imports: list[Node] = []
    used: set[int] = set()

    def add(kind: str, start: int, end: int, home: _Scope) -> None:
        text = data[start:end]
        if text.strip():
            first = bisect.bisect_right(begins, start) - 1
            last = bisect.bisect_left(begins, end) - 1
            tokens.append(_Token(kind, text, home, start, end, first, last))
            used.update(range(first, last + 1))

    whole = _Scope("file", None, 0, 0, len(data))
    waiting: list[tuple[Node, _Scope] | tuple[int, int, _Scope]] = [(root, whole)]
    if root.end_byte < len(data):
        waiting.insert(0, (root.end_byte, len(data), whole))
    if root.start_byte:
        waiting.append((0, root.start_byte, whole))
    while waiting:
        item = waiting.pop()
        if len(item) == 3:
            add("text", *item)
            continue
        node, home = item
        children = node.children
        if node.type in language.kinds and node.is_named:
            nodes.append((node, home))
        elif language.is_script and (node.type == "import_statement" or _only_exports(node)):
            nodes.append((node, home))
            imports.append(node)
        if not children or "comment" in node.type:
            add(node.type, node.start_byte, node.end_byte, home)
            continue
        scope = _Scope(node.type, home, home.depth + 1, node.start_byte, node.end_byte)
        inside: list[tuple[Node, _Scope] | tuple[int, int, _Scope]] = []
        place = node.start_byte
        for child in children:
            start, end = child.start_byte, child.end_byte
            if start > place:
                inside.append((place, start, scope))
            inside.append((child, scope))
            place = max(place, end)
        if place < node.end_byte:
            inside.append((place, node.end_byte, scope))
        waiting += reversed(inside)
    tokens.sort(key=lambda token: token.start)
    rows = enumerate(data.splitlines())
    blanks = frozenset(n for n, line in rows if n not in used and not line.strip())
    return _File(language, data, root, tokens, nodes, imports, blanks)


def _only_exports(node: Node) -> bool:
    """True for `export { a }` and `export default a`, which share something that is elsewhere."""
    if node.type != "export_statement":
        return False
    value = node.child_by_field_name("value")
    return (value is not None and value.type == "identifier") or any(
        child.type == "export_clause" for child in node.children
    )


# Units


def _unit(file: _File, node: Node, scope: _Scope) -> Cut | None:
    """Describe a unit, or return None if it cannot go as a whole."""
    found = _names(file, node, scope)
    if found is None:
        return None
    shown, names = found
    outer = node
    while outer.parent is not None and outer.parent.type in _WRAPPERS:
        outer, scope = outer.parent, scope.parent or scope
    if (call := _ruby_wrapper(node)) is not None:
        outer, scope = call, (scope.parent and scope.parent.parent) or scope
    start = _in_front(file, outer.start_byte, scope)
    lines = _own_lines(file, start, outer.end_byte)
    if lines is None:
        return None
    starts = _starts(file, file.at(start), lines.start)
    if not starts:
        return None
    member = _is_member(scope)
    kind = file.language.kinds.get(node.type, _kind_of(node))
    if kind == "constant" and _holds_function(node):
        kind = "function"
    if kind == "function" and member:
        kind = "method"
    label = RemovedUnit(kind, shown, lines.start + 1, lines.stop)
    replaces = _replaces(file, node, outer, scope) if member else None
    if kind == "impl":  # its name is the one of the type, which may well stay
        names = ()
    return Cut(label, names, scope if member else None, starts, (lines.stop,), replaces=replaces)


def _kind_of(node: Node) -> str:
    return "export" if node.type == "export_statement" else "import"


def _is_member(scope: _Scope) -> bool:
    return scope.kind == "object" or bool(scope.parent and _CLASS.search(scope.parent.kind))


def _own_lines(file: _File, start: int, end: int) -> range | None:
    """The lines from start to end, if nothing else is on them except a comment at the end."""
    tokens = file.tokens
    first, after = file.at(start), file.at(end)
    if first >= len(tokens) or after == first:
        return None
    top, bottom = tokens[first].first, tokens[after - 1].last
    if first and tokens[first - 1].last >= top:
        return None
    above = file.data[max(0, tokens[first].start - _column(file, tokens[first]) - 3) :][:3]
    if top and above.rstrip(b"\r\n").endswith(b"\\"):
        return None
    while after < len(tokens) and tokens[after].first <= bottom:
        token = tokens[after]
        if token.last > bottom or not (token.is_comment or token.text == b";"):
            return None
        after += 1
    return range(top, bottom + 1)


def _starts(file: _File, first: int, top: int) -> tuple[int, ...]:
    """Comments above a unit may go with it, and some have to."""
    tokens, column = file.tokens, _column(file, file.tokens[first])
    place, line, tied = first, top, False
    while place and (above := tokens[place - 1]).is_comment and above.last == line - 1:
        alone = place == 1 or tokens[place - 2].last < above.first
        if not alone or _column(file, above) != column or _FOR_MORE.search(above.text):
            break
        code = _COMMENTS_AS_CODE.get(file.language.title)
        tied = tied or bool(_FOR_NEXT.search(above.text) or (code and above.text.startswith(code)))
        place, line = place - 1, above.first
    doc = file.language.title == "Rust" and tied
    if (
        place <= file.first_code and place < first and not doc
    ):  # comments above all code belong to the file
        return () if tied else (top,)
    return (line,) if tied else tuple({line, top})


def _column(file: _File, token: _Token) -> int:
    return token.start - (file.data.rfind(b"\n", 0, token.start) + 1)


def _in_front(file: _File, start: int, scope: _Scope) -> int:
    """Where the attributes and decorators begin that stand in front of a unit."""
    ruby = file.language.title == "Ruby"
    while n := bisect.bisect_left(file.code_starts, start):
        above = file.code[n - 1].home
        while above.parent is not None and above.parent is not scope:
            above = above.parent
        called = ruby and above.kind == "call" and _first_word(file, above) in _RUBY_IN_FRONT
        if above.parent is not scope or not (above.kind in _IN_FRONT or called):
            break
        start = above.start
    return start


def _first_word(file: _File, scope: _Scope) -> bytes:
    return file.tokens[file.at(scope.start)].text


def _called(node: Node | None) -> bytes:
    name = node.child_by_field_name("method") if node and node.type == "call" else None
    return (name.text or b"") if name else b""


def _ruby_wrapper(node: Node) -> Node | None:
    """`private def x` is a call that gets the method."""
    if node.type not in ("method", "singleton_method") or node.parent is None:
        return None
    call = node.parent.parent if node.parent.type == "argument_list" else None
    alone = node.parent.named_child_count == 1
    return call if call and alone and _called(call) in _RUBY_WRAPPERS else None


def _replaces(file: _File, node: Node, outer: Node, scope: _Scope) -> str | None:
    """Some languages say that a method takes the place of an inherited one."""
    name = node.child_by_field_name("name") or node.child_by_field_name("declarator") or node
    body = node.child_by_field_name("body")
    end = body.start_byte if body else node.end_byte
    head = file.tokens[file.at(outer.start_byte) : file.at(end)]
    words = {token.text for token in head if token.home.kind != "parameter_list"}
    home = scope.parent
    trait = home is not None and home.kind == "impl_item" and _implements(node)
    if words & {b"override", b"Override", b"#[Override]"} or trait:
        shown = (name.text or b"").decode().partition("(")[0]
        return f"{shown} overrides another one, which would take its place"
    return None


def _implements(node: Node) -> bool:
    home = node.parent.parent if node.parent else None
    return home is not None and home.child_by_field_name("trait") is not None


def _holds_function(node: Node) -> bool:
    for part in node.named_children:
        value = part.child_by_field_name("value")
        if value and value.type in ("arrow_function", "function_expression", "generator_function"):
            return True
    return False


# Names


def _names(file: _File, node: Node, scope: _Scope) -> tuple[str, tuple[bytes, ...]] | None:
    """What to call a unit, and the names that it gives to the file."""
    kind = file.language.kinds.get(node.type)
    if kind == "import" or kind is None:
        return _imported(file, node)
    if kind == "constant":
        name = _constant(file, node)
    elif node.type in _C and file.language.kinds is _C:
        name = _in_c(node, scope)
    elif node.type == "type_declaration":  # Go
        alone = node.named_child_count == 1 and not _in_group(file, node.named_children[0])
        name = node.named_children[0].child_by_field_name("name") if alone else None
    elif node.type in ("type_spec", "type_alias") and not _in_group(file, node):
        name = None
    else:
        name = node.child_by_field_name("name") or node.child_by_field_name("type")
    if name is None or not name.text:
        return None
    shown = " ".join(name.text.decode().split())
    if node.type == "method_declaration" and file.language.title == "Go":
        owner = re.search(rb"(\w+)\s*(\[[^]]*\])?\s*\)$", _text(node, "receiver"))
        return f"{owner[1].decode() if owner else '?'}.{shown}", ()
    return shown, (name.text,)


def _text(node: Node, part: str) -> bytes:
    found = node.child_by_field_name(part)
    return (found.text or b"") if found else b""


def _group(node: Node) -> Node | None:
    """In Go, the whole `const (...)`, `var (...)`, `type (...)` or `import (...)` around a line."""
    home = node.parent
    if home is not None and home.type.endswith("_spec_list"):
        home = home.parent
    return home if home is not None and home.type.endswith("_declaration") else None


def _in_group(file: _File, node: Node) -> bool:
    group = _group(node)
    if group is None:
        return False
    place = file.at(group.start_byte)
    return [t.text for t in file.tokens[place + 1 : place + 2]] == [b"("]


def _constant(file: _File, node: Node) -> Node | None:
    """The name of a constant, if it gets plain data, so that nothing runs."""
    if node.type in ("const_item", "static_item"):  # Rust computes these when it compiles
        return node.child_by_field_name("name")
    if file.language.title == "Go":
        return _constant_in_go(file, node)
    parts: list[Node] = []
    for child in node.named_children:
        parts += child.named_children if child.type == "variable_declaration" else [child]
    parts = [n for n in parts if n.type in ("variable_declarator", "const_element")]
    if len(parts) != 1 or len(parts[0].named_children) < 2:
        return None
    words = set(re.findall(rb"\w+", file.data[node.start_byte : parts[0].start_byte]))
    if node.type == "field_declaration" and not (
        b"const" in words or {b"static", b"final"} <= words
    ):
        return None
    name = parts[0].child_by_field_name("name") or parts[0].named_children[0]
    value = parts[0].child_by_field_name("value") or parts[0].named_children[-1]
    plain = _is_data(value) or _holds_function(node)
    if name.text in (b"serialVersionUID", b"serialPersistentFields"):  # these steer Java
        return None
    return name if plain and name.type in ("identifier", "name") else None


def _constant_in_go(file: _File, node: Node) -> Node | None:
    spec = node
    if node.type.endswith("_spec"):
        group = _group(node)
        if group is None or not _in_group(file, node):
            return None
        if group.start_byte not in file.groups:
            file.groups[group.start_byte] = _stands_alone(group)
        if not file.groups[group.start_byte]:
            return None
    elif node.named_child_count == 1 and node.named_children[0].type.endswith("_spec"):
        spec = node.named_children[0]
        if _in_group(file, spec):
            return None
    else:
        return None
    names = [child for child in spec.children if child.type == "identifier"]
    value = spec.child_by_field_name("value")
    return names[0] if len(names) == 1 and value is not None and _is_data(value) else None


def _stands_alone(group: Node) -> bool:
    """False if `iota` or a missing value makes constants depend on the lines above them."""
    if re.search(rb"\biota\b", group.text or b""):
        return False
    specs = [node for node in group.named_children if node.type == "const_spec"]
    return all(spec.child_by_field_name("value") for spec in specs)


def _inside(node: Node) -> Iterator[Node]:
    waiting = [node]
    while waiting:
        found = waiting.pop()
        yield found
        waiting += reversed(found.named_children)


def _is_data(value: Node) -> bool:
    return all(
        node.type in _DATA or node.type.endswith("_literal") or "comment" in node.type
        for node in _inside(value)
    )


def _in_c(node: Node, scope: _Scope) -> Node | None:
    if node.type.endswith("_specifier"):
        outside = scope.kind in ("translation_unit", "declaration_list", "template_declaration")
        outside = outside or scope.kind.startswith("preproc_")
        return node.child_by_field_name("name") if outside else None
    found = [
        child
        for n, child in enumerate(node.children)
        if node.field_name_for_child(n) == "declarator"
    ]
    if len(found) != 1:
        return None
    inner: Node | None = found[0]
    is_function = False
    while inner is not None and "declarator" in inner.type:
        if inner.type == "init_declarator":
            return None
        is_function = is_function or inner.type == "function_declarator"
        inner = inner.child_by_field_name("declarator") or next(
            (c for c in inner.named_children if "declarator" in c.type or "identifier" in c.type),
            None,
        )
    return inner if is_function or node.type == "type_definition" else None


def _imported(file: _File, node: Node) -> tuple[str, tuple[bytes, ...]] | None:
    """An import without a star, and not one that is only there for what it does."""
    if file.language.is_script:
        found = tuple(_bound_name(part) for part in _bindings(node))
        if not found:
            return None
        return b", ".join(found).decode(), () if node.type == "export_statement" else found
    text = (node.text or b"").decode()
    title = file.language.title
    if title == "Go":
        return _imported_in_go(file, node)
    if title == "Rust":
        if "*" in text or (argument := node.child_by_field_name("argument")) is None:
            return None
        names = tuple(_rust_names(argument))
        return (b", ".join(names).decode(), names) if names else None
    if title == "Scala" and "{" in text:
        return None
    shown = re.fullmatch(
        r"(?:import|use)\s+(?:static\s+|function\s+|const\s+)?[\w.\\]*?(\w+)"
        r"(?:\s+as\s+(\w+))?\s*;?",
        text.strip(),
    )
    if shown is None or shown[1] == "_":
        return None
    name = shown[2] or shown[1]
    if title == "Kotlin" and not name[:1].isupper():
        return None  # Kotlin can use an operator or a delegate without writing its name
    return name, (name.encode(),)


def _imported_in_go(file: _File, node: Node) -> tuple[str, tuple[bytes, ...]] | None:
    if node.type == "import_spec" and not _in_group(file, node):
        return None
    specs = [n for n in _inside(node) if n.type == "import_spec"]
    shown, names = [], []
    for spec in specs:
        alias, path = spec.child_by_field_name("name"), spec.child_by_field_name("path")
        if path is None or (alias is not None and alias.text in (b"_", b".")):
            return None
        whole = (path.text or b"").strip(b'"`')
        shown.append(whole.decode())
        parts = [p for p in whole.split(b"/") if not re.fullmatch(rb"v\d+", p)] or [whole]
        names.append((alias.text or b"") if alias else parts[-1].partition(b".")[0])
    return (", ".join(shown), tuple(names)) if shown else None


def _rust_names(node: Node) -> Iterator[bytes]:
    if node.type in ("identifier", "self"):
        yield node.text or b""
    elif node.type == "use_list":
        for child in node.named_children:
            yield from _rust_names(child)
    elif node.type in ("scoped_use_list", "scoped_identifier", "use_as_clause"):
        for name in ("alias", "list", "name"):
            if (part := node.child_by_field_name(name)) is not None:
                yield from _rust_names(part)
                return


# Imports of scripts may also lose names


def _shortener(
    old: _File, new: _File, old_lines: list[bytes], new_lines: list[bytes]
) -> Callable[[int, int], Cut | None]:
    before = _script_imports(old, old_lines)
    after = _script_imports(new, new_lines)
    names_read = 0

    def shorten(old_line: int, new_line: int) -> Cut | None:
        nonlocal names_read
        if old_line not in before or new_line not in after:
            return None
        names_read += len(before[old_line].names)
        if names_read > SEARCH_LIMIT * 5:
            raise Rejected("the file repeats itself too much to check")
        return _shortened(before[old_line], after[new_line])

    return shorten


def _script_imports(file: _File, lines: list[bytes]) -> dict[int, _Import]:
    found = {}
    for node in file.imports:
        place, mine = _line_mates(file, node)
        names = []
        skipped: set[int] = set()
        for part in _bindings(node):
            inside = _within(file, part)
            words = b" ".join(t.text for t in inside)
            names.append((words, _bound_name(part), int(part.start_point.row) + 1))
            skipped.update(t.start for t in inside)
        rest = tuple(
            (t.kind, t.text)
            for t in mine
            if t.start not in skipped
            and not t.is_comment
            and t.home.kind not in ("import_clause", "named_imports", "export_clause")
        )
        comments = Counter(t.text for t in mine if t.is_comment)
        endings = tuple(lines[n][len(lines[n].rstrip(b"\r\n")) :] for n in place)
        found[place.start] = _Import(_kind_of(node), place, rest, tuple(names), comments, endings)
    return found


def _line_mates(file: _File, node: Node) -> tuple[range, list[_Token]]:
    """The lines of an import and everything that is on them."""
    first, after = file.at(node.start_byte), file.at(node.end_byte)
    top, bottom = file.tokens[first].first, file.tokens[after - 1].last
    while first and file.tokens[first - 1].last >= top:
        first -= 1
    while after < len(file.tokens) and file.tokens[after].first <= bottom:
        after += 1
    return range(top, bottom + 1), file.tokens[first:after]


def _bindings(node: Node) -> Iterator[Node]:
    if (value := node.child_by_field_name("value")) is not None:  # export default a
        yield value
    clause = next((c for c in node.named_children if c.type.endswith("port_clause")), None)
    for child in clause.named_children if clause else ():
        if child.type == "export_specifier":
            yield child
        elif child.type == "named_imports":
            yield from (c for c in child.named_children if c.type == "import_specifier")
        elif "comment" not in child.type:
            yield child


def _bound_name(part: Node) -> bytes:
    bound: Node | None = part
    if part.type in ("import_specifier", "export_specifier"):
        bound = part.child_by_field_name("alias") or part.child_by_field_name("name")
    elif part.type == "namespace_import":
        bound = part.named_children[-1]
    return (bound.text or b"") if bound else b""


def _within(file: _File, node: Node) -> list[_Token]:
    return file.tokens[file.at(node.start_byte) : file.at(node.end_byte)]


def _shortened(old: _Import, new: _Import) -> Cut | None:
    """Describe the names that `new` lost. None if it differs from `old` in any other way."""
    if old.rest != new.rest or len(new.lines) > len(old.lines) or not new.names:
        return None
    if new.comments - old.comments or old.endings[-1] != new.endings[-1]:
        return None
    if not set(new.endings) <= set(old.endings):
        return None
    kept = iter(new.names)
    wanted = next(kept, None)
    gone = []
    for words, name, line in old.names:
        if wanted and words == wanted[0]:
            wanted = next(kept, None)
        else:
            gone.append((name, line))
    if wanted or not gone:
        return None
    names = tuple(name for name, _ in gone)
    return Cut(
        label=RemovedUnit(old.kind, b", ".join(names).decode(), gone[0][1], old.lines.stop),
        names=names if old.kind == "import" else (),
        home=None,
        starts=(old.lines.start,),
        stops=(old.lines.stop,),
        rewritten=new.lines,
    )


# What is left


def _without(file: _File, cuts: list[Cut]) -> list[_Token]:
    """The code of the old file that stays."""
    gone: set[int] = set()
    for cut in cuts:
        gone.update(range(cut.label.start_line - 1, cut.stops[0]))
        gone.update(range(cut.starts[0], cut.stops[0]))
    return [token for token in file.code if token.first not in gone]


def _shape(tokens: list[_Token]) -> list[tuple[int, str, bytes]]:
    """Every token and every node that starts there, so that any change of meaning shows."""
    shape: list[tuple[int, str, bytes]] = []
    entered: set[_Scope] = set()
    for token in tokens:
        above = []
        scope: _Scope | None = token.home
        while scope is not None and scope not in entered:
            entered.add(scope)
            above.append((scope.depth, scope.kind, b""))
            scope = scope.parent
        shape += reversed(above)
        shape.append((token.home.depth, token.kind, token.text))
    return shape


def _check_top(old: _File, new: _File) -> None:
    """A comment that moves to the top of a file can start to speak for all of it."""
    if _top(old) != _top(new):
        raise Rejected("a comment at the top would start or stop to count for the whole file")


def _top(file: _File) -> list[bytes]:
    found = []
    for token in file.tokens:
        if token.is_comment:
            found.append(token.text)
        elif token.kind not in ("php_tag", "hash_bang_line"):
            break
    return [text for text in found if _FOR_FILE.search(text)]


def _check_script(old: _File, new: _File, left: list[_Token]) -> None:
    if _is_module(old.root) != _is_module(new.root):
        raise Rejected("the file would no longer be a module, so it would run in another way")
    if not _directives(left) <= _directives(old.code):
        raise Rejected('a text would move to the top and become a directive such as "use strict"')


def _is_module(root: Node) -> bool:
    return any(node.type in ("import_statement", "export_statement") for node in root.children)


def _directives(tokens: list[_Token]) -> set[int]:
    """Where the texts are that come first in a file or function, such as "use strict"."""
    found: set[int] = set()
    leading: _Scope | None = None  # the block whose first statements were all directives so far
    for n, token in enumerate(tokens):
        statement = token.home.parent
        if token.home.kind == "string" and statement and statement.kind == "expression_statement":
            before = tokens[n - 1]
            opens = n == 0 or (before.text == b"{" and before.home is statement.parent)
            if token.start == statement.start and (opens or leading is statement.parent):
                found.add(token.start)
                leading = statement.parent
            continue
        directive = token.home.kind == "expression_statement" and token.home.parent is leading
        if not (directive and token.text == b";") and token.kind != "hash_bang_line":
            leading = None
    return found


class _Uses:
    """Finds where the code that stays still writes a name."""

    def __init__(self, file: _File, left: list[_Token]) -> None:
        self._file, self._left = file, left
        self._ignores_case = file.language.title == "PHP"
        self._places: dict[bytes, list[int]] = {}
        for n, token in enumerate(left):
            self._places.setdefault(self._key(token.text), []).append(n)

    def check(self, cut: Cut) -> None:
        """A name that is still in use would get its value from somewhere else, or break."""
        if cut.replaces:
            raise Rejected(cut.replaces)
        for name in cut.names:
            parts = re.findall(rb"\w+|[^\w\s]+", name)
            dotted = len(parts) > 1 and parts[-2] in _ACCESS  # such as `A::run` or `M.run`
            for n in self._places.get(self._key(parts[-1] if dotted else name), []):
                if dotted:
                    used = [self._text(n - k) for k in range(len(parts))] == parts[::-1]
                elif cut.home:
                    used = self._as_member(n, cut.home)
                else:
                    used = self._as_name(n)
                if used:
                    line = self._left[n].first + 1
                    raise Rejected(f"{name.decode()} is gone, but line {line} still uses this name")

    def _key(self, text: bytes) -> bytes:
        return text.lower() if self._ignores_case else text

    def _text(self, n: int) -> bytes:
        return self._left[n].text if 0 <= n < len(self._left) else b""

    def _as_name(self, n: int) -> bool:
        token = self._left[n]
        named = "identifier" in token.kind or token.kind in ("name", "word", "constant")
        if not named or token.kind in ("property_identifier", "field_identifier"):
            return False
        return token.home.kind not in _NOT_A_USE and self._text(n - 1) not in _ACCESS

    def _as_member(self, n: int, home: _Scope) -> bool:
        token = self._left[n]
        if not home.start <= token.start < home.end:
            return False
        if token.kind == "property_identifier" and token.home.parent is home:
            return True  # a field or another method of a script
        if self._text(n - 1) in _ACCESS:
            own = self._text(n - 2) in _SELF or token.text.startswith(b"#")
            if not own:
                return False
            if self._file.language.is_script or self._text(n - 1) == b"::":
                return True
        # Ruby and Scala call a method without brackets.
        return self._text(n + 1) == b"(" or self._file.language.title in ("Ruby", "Scala")
