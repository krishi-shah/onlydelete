"""Knows where functions, types, constants and imports are in languages other than Python.

Every rule here answers one question: if the name of this thing is written nowhere else, can
anything still use it? When the language or its usual frameworks allow that, the rule says so in
`doubt`, and the thing stays.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath

from tree_sitter import Node

from onlydelete import grammars
from onlydelete.detect.files import ON_PURPOSE, is_test
from onlydelete.models import Kind

WORD = re.compile(rb"[A-Za-z_]\w*")
# Code runs in these. What is declared inside them is not looked at.
_BODIES = {
    "block", "statement_block", "compound_statement", "function_body", "arrow_expression_clause",
    "arrow_function", "function_expression", "lambda_literal", "lambda_expression", "closure",
    "object", "call_expression", "macro_invocation", "macro_definition", "template_declaration",
    "trait_item", "foreign_mod_item", "interface_body", "ERROR",
}  # fmt: skip
_LITERALS = {
    "number", "string", "true", "false", "null", "undefined", "integer", "float", "boolean",
    "regex", "nil", "line_string_literal", "string_literal",
}  # fmt: skip


@dataclass(frozen=True)
class Found:
    """Something that could go. `local` means that only its own file can use it by name."""

    kind: Kind
    name: str
    first: Node
    last: Node
    local: bool = False
    doubt: str | None = None

    @property
    def word(self) -> bytes:
        """The name without the marks that some languages add, such as in `#run` or `empty?`."""
        return self.name.lstrip("#").rstrip("?!=").encode()


@dataclass(frozen=True)
class Source:
    path: str
    data: bytes
    root: Node
    settings: "Settings"


@dataclass(frozen=True, eq=False)
class Settings:
    """What the rules need to know about the whole project."""

    app: bool
    contents: dict[str, bytes]

    def nearest(self, path: str, name: str) -> tuple[str, bytes] | None:
        for folder in PurePosixPath(path).parents:
            found = str(folder / name)
            if found in self.contents:
                return found, self.contents[found]
        return None


@dataclass(frozen=True)
class Language:
    module: str
    find: Callable[[Source], Iterator[Found]]
    loader: str = "language"
    ignores_case: bool = False

    def parse(self, data: bytes) -> Node:
        return _parse(self.module, self.loader, data)


# A cleanup looks at the same files several times, and most of them stay as they are.
@lru_cache(maxsize=20_000)
def _parse(module: str, loader: str, data: bytes) -> Node:
    return grammars.parse(module, loader, data)


@lru_cache(maxsize=50_000)
def words_in(data: bytes) -> frozenset[bytes]:
    return frozenset(WORD.findall(data))


def language_of(path: str) -> Language | None:
    return _LANGUAGES.get(PurePosixPath(path).suffix.lower())


def walk(node: Node, skip: frozenset[str] | set[str] = frozenset()) -> Iterator[Node]:
    """Yield the nodes below this one in the order of the file."""
    waiting = list(reversed(node.children))
    while waiting:
        node = waiting.pop()
        yield node
        if node.type not in skip:
            waiting += reversed(node.children)


def text(node: Node) -> str:
    return (node.text or b"").decode("utf-8", "replace")


def _name(node: Node) -> str:
    found = node.child_by_field_name("name")
    return text(found) if found else ""


def _head(node: Node, source: Source) -> set[str]:
    """The words before the name, such as `private static`."""
    name = node.child_by_field_name("name") or node.child_by_field_name("declarator")
    end = name.start_byte if name else node.start_byte
    return {word.decode() for word in WORD.findall(source.data[node.start_byte : end])}


def _marks(node: Node) -> bool:
    """True if an annotation or attribute is attached, since a framework may look for it."""
    for child in node.children:
        kinds = [child.type, *(c.type for c in child.children if child.type == "modifiers")]
        if any("annotation" in kind or "attribute" in kind for kind in kinds):
            return True
    return False


def _is_literal(node: Node | None) -> bool:
    if node is None:
        return False
    if node.type in _LITERALS or node.type.endswith("_literal"):
        # A string can hold code, as in "total: ${count()}".
        return not any("interpolat" in n.type or "expression" in n.type for n in walk(node))
    return node.type == "expression_list" and all(_is_literal(c) for c in node.named_children)


# JavaScript and TypeScript

_SCRIPT_TYPES: dict[str, Kind] = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "interface_declaration": "type",
    "type_alias_declaration": "type",
    "enum_declaration": "type",
}
# Names that Next.js, Remix, SvelteKit, Gatsby and serverless hosts look for in a file.
_SCRIPT_HOOKS = {
    "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "loader", "action", "meta",
    "links", "headers", "handle", "handler", "middleware", "proxy", "config", "metadata",
    "viewport", "generateMetadata", "generateViewport", "generateStaticParams", "revalidate",
    "dynamic", "dynamicParams", "runtime", "fetchCache", "preferredRegion", "maxDuration",
    "getServerSideProps", "getStaticProps", "getStaticPaths", "getInitialProps", "load", "actions",
    "prerender", "ssr", "csr", "trailingSlash", "entries", "query", "Head", "ErrorBoundary",
    "HydrateFallback", "shouldRevalidate", "clientLoader", "clientAction", "reportWebVitals",
    "register", "onRequestError", "onRequest", "default", "main", "activate", "deactivate", "up",
    "down", "setup", "teardown", "React", "h", "jsx", "jsxs", "Fragment",
}  # fmt: skip
_IMPORTED_FROM = re.compile(
    rb"""(?:\bfrom|\bimport|\brequire)\s*\(?\s*(?:/\*[^*]*\*/\s*)?["'`]([^"'`\n]+)["'`]"""
)
_MAY_IMPORT = re.compile(rb"\b(from|import|require|export)\b")
_NAMESPACE = re.compile(
    rb"""(?:\*\s+as\s+\w+\s+from|\bexport\s*\*\s*from|\bimport\s*\(|\brequire\s*\()\s*(?:/\*[^*]*\*/\s*)?["'`]([^"'`\n]+)["'`]"""
)
SCRIPT_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")


def is_module(root: Node) -> bool:
    return any(node.type in ("import_statement", "export_statement") for node in root.children)


def _script(source: Source) -> Iterator[Found]:
    module = is_module(source.root)
    wrapped = source.path.endswith(".cjs") or any(map(_exports_for_node, source.root.children))
    dynamic = re.search(rb"\beval\s*\(", source.data)
    for node in source.root.children:
        inner = node.child_by_field_name("declaration") if node.type == "export_statement" else node
        if inner is None or any(c.type == "default" for c in node.children):
            continue
        found = _declared_in_script(inner)
        if found is None:
            continue
        kind, name = found
        doubt = None
        if dynamic:
            doubt = "its file runs code from text"
        elif any(n.type == "decorator" for n in (*node.children, *inner.children)):
            doubt = "a decorator may register it"
        elif kind == "class" and _class_runs_code(inner):
            doubt = "the class runs code when it is loaded"
        elif node is not inner:
            doubt = _exported_doubt(source, name)
        elif not module and not wrapped:
            doubt = "a page that loads this script can use it"
        yield Found(kind, name, node, node, node is inner, doubt)
    yield from _script_members(source)


def _exports_for_node(node: Node) -> bool:
    """True for `module.exports = ...`. Files with that share nothing else."""
    return node.type == "expression_statement" and bool(
        re.match(rb"(module\.)?exports\b[\w.]*\s*=", node.text or b"")
    )


def _declared_in_script(node: Node) -> tuple[Kind, str] | None:
    if node.type in _SCRIPT_TYPES:
        return _SCRIPT_TYPES[node.type], _name(node)
    if node.type not in ("lexical_declaration", "variable_declaration"):
        return None
    parts = [child for child in node.named_children if child.type == "variable_declarator"]
    if len(parts) != 1:
        return None
    value, name = parts[0].child_by_field_name("value"), parts[0].child_by_field_name("name")
    if name is None or name.type != "identifier" or value is None or not _is_plain(value):
        return None
    is_function = value.type in ("arrow_function", "function_expression", "generator_function")
    return "function" if is_function else "constant", text(name)


def _is_plain(value: Node) -> bool:
    """True if computing the value does nothing else."""
    if value.type in ("arrow_function", "function_expression", "generator_function"):
        return True
    if value.type == "array":
        return all(_is_plain(child) for child in value.named_children)
    if value.type == "object":
        return all(
            child.type == "pair"
            and (key := child.child_by_field_name("key")) is not None
            and key.type != "computed_property_name"
            and (item := child.child_by_field_name("value")) is not None
            and _is_plain(item)
            for child in value.named_children
        )
    if value.type in ("as_expression", "satisfies_expression", "parenthesized_expression"):
        return bool(value.named_children) and _is_plain(value.named_children[0])
    if value.type == "template_string":
        return not any(child.type == "template_substitution" for child in value.children)
    return value.type == "comment" or _is_literal(value)


def _class_runs_code(node: Node) -> bool:
    body = node.child_by_field_name("body")
    if any(child.type == "class_heritage" for child in node.children):
        heritage = next(child for child in node.children if child.type == "class_heritage")
        if any(n.type == "call_expression" for n in walk(heritage)):
            return True
    for member in body.named_children if body else ():
        static = any(child.type == "static" for child in member.children)
        computed = any(child.type == "computed_property_name" for child in member.children)
        is_method = "method" in member.type
        if computed or member.type in ("class_static_block", "decorator"):
            return True
        if (static and not is_method) or any(c.type == "decorator" for c in member.children):
            return True
    return False


def _exported_doubt(source: Source, name: str) -> str | None:
    if name in _SCRIPT_HOOKS:
        return "frameworks look for exports with this name"
    if not source.settings.app and _is_script_library(source):
        return "the package can be used by other projects. Use --app if it is not"
    imported, whole = imported_scripts(source.settings)
    if source.path in whole:
        return "its file is imported as a whole, so the name may be looked up at run time"
    if source.path not in imported:
        return "nothing in the project imports this file, so a tool may load it"
    return None


def _is_script_library(source: Source) -> bool:
    found = source.settings.nearest(source.path, "package.json")
    if found is None or re.search(rb'"private"\s*:\s*true', found[1]):
        return False
    return bool(
        re.search(rb'"(main|module|exports|types|typings|bin|files|browser)"\s*:', found[1])
    )


@lru_cache(maxsize=1)
def imported_scripts(settings: Settings) -> tuple[set[str], set[str]]:
    """Return the scripts that some file imports, and those that are imported as a whole."""
    by_end = _scripts(settings)
    results: tuple[set[str], set[str]] = (set(), set())
    for path, data in settings.contents.items():
        if is_test(path):  # a test may look at a file that a tool loads
            continue
        for targets, result in zip(_written_imports(data), results, strict=True):
            for target in targets:
                result.update(_targets(path, target, by_end))
    return results


@lru_cache(maxsize=50_000)
def _written_imports(data: bytes) -> tuple[frozenset[str], frozenset[str]]:
    """What a file imports, and what it imports as a whole."""
    if not _MAY_IMPORT.search(data):
        return frozenset(), frozenset()
    one, whole = (
        frozenset(match[1].decode("utf-8", "replace") for match in pattern.finditer(data))
        for pattern in (_IMPORTED_FROM, _NAMESPACE)
    )
    return one, whole


@lru_cache(maxsize=1)
def _scripts(settings: Settings) -> dict[str, list[str]]:
    """All scripts by the last part of every way to import them."""
    by_end: dict[str, list[str]] = {}
    for path in settings.contents:
        if path.endswith(SCRIPT_SUFFIXES):
            for known in _ways_to_write(path):
                by_end.setdefault(known.rpartition("/")[2], []).append(path)
    return by_end


def resolve_script(settings: Settings, path: str, target: str) -> set[str]:
    return set(_targets(path, target, _scripts(settings)))


def is_plain_script(node: Node) -> bool:
    """True if this statement only declares something, so that it changes nothing when it runs."""
    if node.type == "export_statement":
        if any(child.type == "decorator" for child in node.children):
            return False
        inner = node.child_by_field_name("declaration") or node.child_by_field_name("value")
        if inner is None:  # export { a, b }
            return True
        node = inner
    if node.type in ("class_declaration", "abstract_class_declaration", "class"):
        return not _class_runs_code(node)
    if node.type == "expression_statement":  # "use client"
        return [child.type for child in node.named_children] == ["string"]
    if node.type in ("lexical_declaration", "variable_declaration"):
        return _declared_in_script(node) is not None
    return (
        node.type in _SCRIPT_TYPES
        or node.type in ("comment", "identifier", "empty_statement", "hash_bang_line", ";")
        or _is_plain(node)
    )


def _ways_to_write(path: str) -> list[str]:
    stem = path.rpartition(".")[0]
    ways = [path, stem]
    if stem.rpartition("/")[2] == "index":
        ways.append(stem.rpartition("/")[0])
    return ways


def _targets(path: str, target: str, by_end: dict[str, list[str]]) -> Iterator[str]:
    target = re.sub(r"[.]jsx?$", "", target)
    if target.startswith("."):
        parts: list[str] = list(PurePosixPath(path).parent.parts)
        for part in target.split("/"):
            if part == ".." and parts:
                parts.pop()
            elif part not in ("", ".", ".."):
                parts.append(part)
        whole = "/".join(parts)
        for found in by_end.get(parts[-1] if parts else "", []):
            if whole in _ways_to_write(found):
                yield found
        return
    # An alias such as "@/lib/text" or "~/lib/text". What its start stands for is not known.
    rest = target.partition("/")[2] or target
    for found in by_end.get(rest.rpartition("/")[2], []):
        if any(way == rest or way.endswith("/" + rest) for way in _ways_to_write(found)):
            yield found


def _script_members(source: Source) -> Iterator[Found]:
    looked_up = re.search(rb"\bthis\s*(as\s+any\s*\)\s*)?\[", source.data)
    for node in walk(source.root, {"statement_block"}):
        if node.type != "method_definition" or node.parent is None:
            continue
        name = _name(node)
        private = any(child.type == "accessibility_modifier" for child in node.children)
        private = private and "private" in _head(node, source)
        if name == "constructor" or not (private or name.startswith("#")):
            continue
        before = node.prev_named_sibling
        doubt = None
        if before is not None and before.type == "decorator":
            doubt = "a decorator may register it"
        elif looked_up and private:
            doubt = "its file looks up members at run time"
        yield Found("method", name, node, node, name.startswith("#"), doubt)


# Go


def _go(source: Source) -> Iterator[Found]:
    package = next((n for n in source.root.children if n.type == "package_clause"), None)
    closed = package is not None and text(package).split()[-1:] == ["main"]
    closed = closed or "internal" in source.path.split("/") or source.settings.app
    # Mage runs exported functions by name.
    targets = re.search(rb"(?m)^//(go:build|\s*\+build)\b.*\bmage\b|/mage/mg\"", source.data)
    for node in source.root.children:
        kind: Kind
        if node.type in ("function_declaration", "method_declaration"):
            kind = "method" if node.type == "method_declaration" else "function"
            name = _name(node)
            if node.child_by_field_name("body") is None:  # written in assembly
                continue
        elif node.type in ("type_declaration", "const_declaration", "var_declaration"):
            kind = "type" if node.type == "type_declaration" else "constant"
            specs = node.named_children
            if len(specs) != 1 or any(child.type == "(" for child in node.children):
                continue
            name = _name(specs[0])
            names = [c for c in specs[0].children if c.type == "identifier"]
            value = specs[0].child_by_field_name("value")
            if kind == "constant" and (len(names) != 1 or not _is_literal(value)):
                continue
        else:
            continue
        doubt = None
        if name in ("main", "init", "_"):
            continue
        if name[:1].isupper() and kind == "method":
            doubt = "an interface outside the project may need this method"
        elif name[:1].isupper() and targets:
            doubt = "a build tool can run it by name"
        elif name[:1].isupper() and not closed:
            doubt = "other projects can use it. Use --app if they do not"
        yield Found(kind, name, node, node, False, doubt)


# Rust

_RUST_TYPES: dict[str, Kind] = {
    "function_item": "function", "struct_item": "type", "enum_item": "type", "type_item": "type",
    "const_item": "constant",
}  # fmt: skip
_RUST_PLAIN = {"inline", "must_use", "allow", "expect", "derive", "cold", "doc", "deprecated"}


def _rust(source: Source) -> Iterator[Found]:
    builds_names = _matches(source.settings, (".rs",), rb"\b(paste|concat_idents)!")
    manifest = source.settings.nearest(source.path, "Cargo.toml")
    library = str(PurePosixPath(manifest[0]).parent / "src/lib.rs") if manifest else ""
    closed = source.settings.app or (
        manifest is not None
        and library not in source.settings.contents
        and not re.search(rb"^\s*\[lib\]", manifest[1], re.MULTILINE)
    )
    for node in walk(source.root, _BODIES):
        kind = _RUST_TYPES.get(node.type)
        if kind is None or (name := _name(node)) in ("main", "_") or _in_trait(node):
            continue
        above = [n for n in _before(node) if n.type == "attribute_item"]
        plain = all(WORD.findall(n.text or b"")[0].decode() in _RUST_PLAIN for n in above)
        first = above[-1] if above else node
        seen = [text(c) for c in node.children if c.type == "visibility_modifier"]
        doubt = None
        if any(ON_PURPOSE.search(n.text or b"") for n in above):
            doubt = "it is marked as unused on purpose"
        elif not plain:
            doubt = "an attribute may make something else use it"
        elif builds_names:
            doubt = "a macro in the project builds names"
        elif seen == ["pub"] and not closed:
            doubt = "other projects can use it. Use --app if they do not"
        yield Found(kind, name, first, node, False, doubt)


@lru_cache(maxsize=8)
def _matches(settings: Settings, suffixes: tuple[str, ...], pattern: bytes) -> bool:
    return any(
        _holds(pattern, data) for path, data in settings.contents.items() if path.endswith(suffixes)
    )


@lru_cache(maxsize=100_000)
def _holds(pattern: bytes, data: bytes) -> bool:
    return re.search(pattern, data) is not None


def _before(node: Node) -> Iterator[Node]:
    """The comments and attributes directly above."""
    while (before := node.prev_sibling) is not None:
        if before.type not in ("attribute_item", "line_comment"):
            return
        yield before
        node = before


def _in_trait(node: Node) -> bool:
    """True for a method that a trait asks for."""
    home = node.parent.parent if node.parent is not None else None
    return home is not None and home.child_by_field_name("trait") is not None


# C and C++

# C++ finds functions with these names by itself, from the type of their arguments.
_CPP_HOOKS = {
    "to_json", "from_json", "swap", "begin", "end", "hash_value", "PrintTo", "tag_invoke",
    "AbslHashValue", "AbslStringify", "format_as", "get", "to_string", "main",
}  # fmt: skip


def _c(source: Source) -> Iterator[Found]:
    """Only `static` functions. Any other one can be used by code that is not here."""
    if PurePosixPath(source.path).suffix.lower() not in (".c", ".cc", ".cpp", ".cxx"):
        return
    for node in walk(source.root, _BODIES):
        if node.type != "function_definition":
            continue
        inner = node.child_by_field_name("declarator")
        while inner is not None and inner.type in ("pointer_declarator", "reference_declarator"):
            below = inner.child_by_field_name("declarator")
            inner = below or next(iter(reversed(inner.named_children)), None)
        named = inner.child_by_field_name("declarator") if inner else None
        body = node.child_by_field_name("body")
        if named is None or named.type != "identifier" or body is None:
            continue
        words = WORD.findall(source.data[node.start_byte : named.start_byte])
        if b"static" not in words and not _in_unnamed_namespace(node):
            continue
        name, doubt = text(named), None
        head = source.data[node.start_byte : body.start_byte]
        if re.search(rb"__\w|\[\[|\b[A-Z][A-Z_]{3,}\b", head) or name in _CPP_HOOKS:
            doubt = "the compiler or a macro may use it"
        elif _pasted(source.settings, name):
            doubt = "a macro in the project builds names like this one"
        yield Found("function", name, node, node, False, doubt)


def _in_unnamed_namespace(node: Node) -> bool:
    home: Node | None = node
    while (home := home.parent if home else None) is not None:
        if home.type == "namespace_definition" and home.child_by_field_name("name") is None:
            return True
    return False


def _pasted(settings: Settings, name: str) -> bool:
    """True if a macro such as `handle_##kind` could spell the name."""
    starts, ends = _pasted_parts(settings)
    return name.startswith(starts) or name.endswith(ends)


@lru_cache(maxsize=1)
def _pasted_parts(settings: Settings) -> tuple[tuple[str, ...], tuple[str, ...]]:
    pairs = [
        pair
        for path, data in settings.contents.items()
        if b"##" in data and PurePosixPath(path).suffix in _C_SUFFIXES
        for pair in re.findall(r"(\w*)[ \t]*##[ \t]*(\w*)", data.decode("utf-8", "replace"))
    ]
    return tuple({left for left, _ in pairs} - {""}), tuple({right for _, right in pairs} - {""})


_C_SUFFIXES = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".inc", ".def"}


# Languages where a class can have private members


@dataclass(frozen=True)
class _Members:
    kinds: dict[str, Kind]
    private: frozenset[str] = frozenset({"private"})
    names: frozenset[str] = frozenset()  # called by the language or its runtime
    words: frozenset[str] = frozenset()  # in front of the name, these say that something uses it
    constant: frozenset[str] = frozenset()  # all of these make a value a constant
    dynamic: bytes = rb"(?!)"  # code that can reach a member without writing its name
    local: bool = True


_NOT_PRIVATE = {"override", "operator", "implicit", "explicit", "given", "extern", "native",
                "external", "abstract", "partial", "inline", "expect", "actual"}  # fmt: skip


def _members(rules: _Members) -> Callable[[Source], Iterator[Found]]:
    marks = [word.encode() for word in rules.private]

    def find(source: Source) -> Iterator[Found]:
        if not any(mark in source.data for mark in marks):
            return
        dynamic = re.search(rules.dynamic, source.data)
        for node in walk(source.root, _BODIES):
            kind = rules.kinds.get(node.type)
            if kind is None:
                continue
            name, words = _name(node), _head(node, source)
            if kind == "constant":
                name = _constant(node)
                words = {w.decode() for w in WORD.findall(node.text or b"")}
                if not name or not rules.constant <= words:
                    continue
            if not rules.private & words or name in rules.names or not name:
                continue
            doubt = None
            if _marks(node):
                doubt = "an annotation may make a framework use it"
            elif words & _NOT_PRIVATE and kind != "constant":
                doubt = f"it is marked {min(words & _NOT_PRIVATE)}"
            elif dynamic:
                doubt = "its file looks up members at run time"
            elif reason := _class_doubt(node, source):
                doubt = reason
            yield Found(kind, name, node, node, rules.local, doubt)

    return find


def _constant(node: Node) -> str:
    """The name of a field that gets a plain value, or nothing."""
    parts = [n for n in walk(node) if n.type in ("variable_declarator", "const_element")]
    if len(parts) != 1 or len(parts[0].named_children) < 2:
        return ""
    name = parts[0].child_by_field_name("name") or parts[0].named_children[0]
    return text(name) if _is_literal(parts[0].named_children[-1]) else ""


def _class_doubt(node: Node, source: Source) -> str | None:
    """In C#, Unity calls private methods by name, and a partial class continues elsewhere."""
    if not source.path.endswith(".cs"):
        return None
    home: Node | None = node
    while (home := home.parent if home else None) is not None:
        if home.type.endswith(("class_declaration", "struct_declaration", "record_declaration")):
            if "partial" in _head(home, source):
                return "its class continues in another file"
            if any(child.type == "base_list" for child in home.children):
                return "its class builds on another one, which may call it by name"
    return None


_JAVA = _Members(
    {
        "method_declaration": "method",
        "field_declaration": "constant",
        "class_declaration": "class",
        "enum_declaration": "class",
        "interface_declaration": "class",
        "record_declaration": "class",
    },
    names=frozenset(
        {"readObject", "writeObject", "readResolve", "writeReplace", "readObjectNoData"}
        | {"serialVersionUID", "serialPersistentFields", "main"}
    ),
    constant=frozenset({"private", "static", "final"}),
)
_CSHARP = _Members(
    {"method_declaration": "method", "field_declaration": "constant"},
    names=frozenset({"Main"}),
    constant=frozenset({"private", "const"}),
)
_PHP = _Members(
    {"method_declaration": "method", "const_declaration": "constant"},
    names=frozenset({"__construct"}),
    constant=frozenset({"private", "const"}),
    dynamic=rb"->\s*[${]|::\s*[${]|\$this\s*,\s*[^'\"\s]|\bget_class_methods\b|\bReflection",
    local=False,
)
_KOTLIN = _Members(
    {"function_declaration": "function", "class_declaration": "class"},
    names=frozenset({"main", "readObject", "writeObject", "readResolve", "writeReplace"}),
)
_SWIFT = _Members(
    {"function_declaration": "function"}, private=frozenset({"private", "fileprivate"})
)
_SCALA = _Members(
    {"function_definition": "function"},
    names=frozenset({"apply", "unapply", "unapplySeq", "update", "main", "readResolve"}),
    local=False,
)


# Ruby


def _ruby(source: Source) -> Iterator[Found]:
    """Private methods of plain classes. A parent or a mixin can call any other one by name."""
    dynamic = re.search(
        rb"\b(send|__send__|public_send|method|define_method|instance_eval|class_eval|binding)\b",
        source.data,
    )
    for home in walk(source.root, {"method", "singleton_method"}):
        body = home.child_by_field_name("body")
        if home.type != "class" or body is None:
            continue
        doubt = None
        if home.child_by_field_name("superclass") is not None:
            doubt = "its class has a parent, which may call it by name"
        elif re.search(rb"^\s*(include|extend|prepend)\b", body.text or b"", re.MULTILINE):
            doubt = "its class includes a module, which may call it by name"
        elif dynamic:
            doubt = "its file looks up methods at run time"
        elif _opened_again(source, _name(home)):
            doubt = "its class is opened in more than one place"
        private = False
        for node in body.children:
            if node.type == "identifier":
                private = {"private": True, "public": False, "protected": False}.get(
                    text(node), private
                )
            method = node if node.type == "method" and private else _marked_private(node)
            if method is not None and not re.match(
                r"(initialize|respond_to|method_missing|to_|marshal|coerce$|inspect$|hash$)",
                _name(method),
            ):
                yield Found("method", _name(method), node, node, False, doubt)


def _marked_private(node: Node) -> Node | None:
    called = node.child_by_field_name("method")
    arguments = node.child_by_field_name("arguments")
    if called is None or arguments is None or text(called) != "private":
        return None
    only = arguments.named_children
    return only[0] if len(only) == 1 and only[0].type == "method" else None


def _opened_again(source: Source, name: str) -> bool:
    return _ruby_classes(source.settings)[name.rpartition("::")[2].encode()] > 1


@lru_cache(maxsize=1)
def _ruby_classes(settings: Settings) -> Counter[bytes]:
    opened = re.compile(rb"\bclass\s+(?:\w+::)*(\w+)")
    return Counter(
        name
        for path, data in settings.contents.items()
        if path.endswith(".rb")
        for name in opened.findall(data)
    )


# Bash

_BASH_HOOKS = {"main", "setup", "teardown", "setup_file", "teardown_file", "usage", "help"}


# A command whose name starts with a variable, in any file, since a Makefile can hold one too.
_PUT_TOGETHER = (
    rb"(?m)^[^#\n]*\beval\b"
    rb"""|(?:^|[;&|(]|\b(?:then|do|else|exec|time)\b)[ \t]*["']?\w*\$[@*{\w]"""
)


def _bash(source: Source) -> Iterator[Found]:
    """Functions of scripts that do something themselves. Any other file may be sourced."""
    script = source.data.startswith(b"#!") and any(
        node.type in ("command", "if_statement", "case_statement", "for_statement", "list")
        for node in source.root.children
    )
    builds_names = _matches(source.settings, ("",), _PUT_TOGETHER)
    for node in source.root.children:
        name = _name(node)
        if node.type != "function_definition" or name in _BASH_HOOKS:
            continue
        doubt = None
        if not script:
            doubt = "another script may source this file"
        elif builds_names:
            doubt = "a script in the project runs commands that it puts together"
        yield Found("function", name, node, node, False, doubt)


# Lua


def _lua(source: Source) -> Iterator[Found]:
    for node in source.root.children:
        words = (node.text or b"").split(None, 2)[:2]
        if node.type == "function_declaration" and words == [b"local", b"function"]:
            yield Found("function", _name(node), node, node, True)


_TS = Language("tree_sitter_typescript", _script, "language_typescript")
_TSX = Language("tree_sitter_typescript", _script, "language_tsx")
_JS = Language("tree_sitter_javascript", _script)
_CPP = Language("tree_sitter_cpp", _c)
_LANGUAGES = {
    ".js": _JS, ".jsx": _JS, ".mjs": _JS, ".cjs": _JS,
    ".ts": _TS, ".mts": _TS, ".cts": _TS, ".tsx": _TSX,
    ".go": Language("tree_sitter_go", _go),
    ".rs": Language("tree_sitter_rust", _rust),
    ".java": Language("tree_sitter_java", _members(_JAVA)),
    ".cs": Language("tree_sitter_c_sharp", _members(_CSHARP)),
    ".php": Language("tree_sitter_php", _members(_PHP), "language_php", ignores_case=True),
    ".kt": Language("tree_sitter_kotlin", _members(_KOTLIN)),
    ".swift": Language("tree_sitter_swift", _members(_SWIFT)),
    ".scala": Language("tree_sitter_scala", _members(_SCALA)),
    ".c": Language("tree_sitter_c", _c),
    ".cc": _CPP, ".cpp": _CPP, ".cxx": _CPP,
    ".rb": Language("tree_sitter_ruby", _ruby),
    ".sh": Language("tree_sitter_bash", _bash), ".bash": Language("tree_sitter_bash", _bash),
    ".lua": Language("tree_sitter_lua", _lua),
}  # fmt: skip
# Code that `clean` cannot read yet. The report names these, so that nobody thinks they are clean.
UNKNOWN = {
    ".vue", ".svelte", ".astro", ".dart", ".ex", ".exs", ".erl", ".hs", ".clj", ".cljs", ".r",
    ".jl", ".pl", ".pm", ".m", ".mm", ".zig", ".nim", ".ml", ".fs", ".groovy", ".ps1", ".vb",
    ".sql", ".css", ".scss", ".less", ".html", ".h", ".hpp", ".sol", ".f90", ".pas", ".elm",
    ".coffee",
}  # fmt: skip
