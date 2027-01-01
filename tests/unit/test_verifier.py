import ast
import codecs
from pathlib import Path

import pytest

import onlydelete.verifier
from onlydelete.engine import candidates_in, delete
from onlydelete.verifier import Change, verify_change, verify_file

BEFORE = b"""\
import os
import sys


def keep(a, b):
    if not a:
        return 1
    return b


# about dead
def dead():
    return 2


class A:
    def one(self):
        return 1

    def two(self):
        return 2
"""
AFTER = BEFORE.replace(b"# about dead\ndef dead():\n    return 2\n\n\n", b"")


def problems(before: bytes, after: bytes) -> tuple[str, ...]:
    return verify_file("m.py", before, after).problems


def test_never_imports_the_engine() -> None:
    tree = ast.parse(Path(onlydelete.verifier.__file__).read_text(encoding="utf-8"))
    names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names += [f"{node.module}.{a.name}" for a in node.names]
    assert not [n for n in names if "engine" in n]


def test_accepts_whole_units_and_names_them() -> None:
    report = verify_file("m.py", BEFORE, AFTER)
    assert report.problems == ()
    assert [u.qualname for u in report.removed] == ["dead"]
    assert report.lines_removed == 5


def test_accepts_when_comment_or_blank_lines_stay() -> None:
    assert problems(BEFORE, BEFORE.replace(b"def dead():\n    return 2\n", b"")) == ()


ATTACKS = {
    "insert token": AFTER.replace(b"return b", b"return b + 1"),
    "insert line": AFTER.replace(b"import sys\n", b"import sys\nimport re\n"),
    "insert comment": AFTER.replace(b"import sys\n", b"import sys  # hi\n"),
    "insert blank line": AFTER.replace(b"import sys\n", b"import sys\n\n"),
    "delete not": AFTER.replace(b"if not a", b"if a"),
    "change constant": AFTER.replace(b"return 1\n    return b", b"return 3\n    return b"),
    "delete statement": AFTER.replace(b"    return b\n", b""),
    "delete guard": AFTER.replace(b"    if not a:\n        return 1\n", b""),
    "delete unrelated blank line": AFTER.replace(
        b"return 1\n\n    def two", b"return 1\n    def two"
    ),
    "reorder functions": BEFORE.replace(b"import os\nimport sys\n", b"import sys\nimport os\n"),
    "add pass": BEFORE.replace(b"    return 2\n\n\nclass", b"    pass\n\n\nclass"),
    "whitespace only": AFTER.replace(b"(a, b)", b"(a,b)"),
    "trailing space": AFTER.replace(b"import os\n", b"import os \n"),
    "line endings": AFTER.replace(b"\n", b"\r\n"),
    "final newline": AFTER[:-1],
    "half a function": BEFORE.replace(b"def dead():\n", b""),
    "move method into function": BEFORE.replace(b"class A:\n", b""),
    "garbage": b"\xff\xfe",
}


@pytest.mark.parametrize("name", ATTACKS)
def test_rejects_attack(name: str) -> None:
    assert ATTACKS[name] not in (BEFORE, AFTER)
    assert problems(BEFORE, ATTACKS[name])


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # A string that moves to the top becomes a docstring.
        (b'import a\n"""text"""\n', b'"""text"""\n'),
        # Future imports change how the rest of the file compiles.
        (b"from __future__ import annotations\nx = 1\n", b"x = 1\n"),
        # A comment that moves to line 1 can become an encoding cookie.
        (b"import a\n# coding: latin-1\nx = 1\n", b"# coding: latin-1\nx = 1\n"),
        (codecs.BOM_UTF8 + b"import a\nx = 1\n", b"x = 1\n"),
        # An import may lose names, but never gain one.
        (b"from a import b\n", b"from a import b, c\n"),
        (b"class A:\n    def a(self): pass\n", b"class A:\n"),
        (b"import a; x = 1\ny = 1\n", b"y = 1\n"),
        (b"if x: \\\n  import a\ny = 1\n", b"if x: \\\ny = 1\n"),
    ],
)
def test_rejects_subtle_attack(before: bytes, after: bytes) -> None:
    assert problems(before, after)


def test_emptying_a_file_is_fine_only_if_everything_was_a_unit() -> None:
    assert problems(BEFORE, b"") == ()
    assert problems(BEFORE + b"x()\n", b"")
    assert verify_file("m.py", BEFORE, b"", []).problems


def test_accepts_a_semicolon_inside_the_removed_body() -> None:
    assert problems(b"def f():\n    a(); b()\nx = 1\n", b"x = 1\n") == ()
    assert problems(b"def f(): a(); b()\nx = 1\n", b"x = 1\n") == ()


def test_strict_mode_needs_approval() -> None:
    found = {c.qualname: c for c in candidates_in("m.py", BEFORE)}
    assert verify_file("m.py", BEFORE, AFTER, [found["dead"]]).problems == ()
    assert verify_file("m.py", BEFORE, AFTER, [found["os"]]).problems
    assert verify_file("m.py", BEFORE, AFTER, []).problems
    assert verify_file("other.py", BEFORE, AFTER, [found["dead"]]).problems
    gone = delete(BEFORE, [found["A"]]).source
    assert verify_file("m.py", BEFORE, gone, [found["A.one"], found["A.two"]]).problems


def test_strict_mode_needs_every_name_of_a_removed_import() -> None:
    before = b"import a, b\nx = 1\n"
    found = candidates_in("m.py", before)
    assert verify_file("m.py", before, b"x = 1\n", found).problems == ()
    assert verify_file("m.py", before, b"x = 1\n", found[:1]).problems


@pytest.mark.parametrize(
    "change",
    [
        Change("m.py", None, "100644", b"", AFTER),
        Change("m.py", "120000", None, b"n.py", b""),
        Change("m.py", "160000", None, b"", b""),
        Change("m.py", "100644", "100755", BEFORE, AFTER),
        Change("m.py", "120000", "120000", BEFORE, AFTER),
        Change("m.txt", "100644", "100644", b"a\nb\n", b"a\n"),
    ],
)
def test_rejects_added_deleted_mode_link_and_other_files(change: Change) -> None:
    assert verify_change(change).problems


@pytest.mark.parametrize(
    ("before", "lines"),
    [(BEFORE, 21), (b"", 0), (b"f()\nx", 2), (b"print 'python 2'\n", 1), (b"\x89PNG\n\0\n", 0)],
)
@pytest.mark.parametrize("path", ["a/m.py", "a/notes.md"])
def test_accepts_the_deletion_of_a_whole_file(path: str, before: bytes, lines: int) -> None:
    change = Change(path, "100644", None, before, b"")
    report = verify_change(change)
    assert report.problems == ()
    assert report.lines_removed == lines
    assert [(u.kind, u.qualname, u.end_line) for u in report.removed] == [("file", path, lines)]
    # An approval is for a part of a file, never for all of it.
    assert verify_change(change, candidates_in(path, before)).problems
