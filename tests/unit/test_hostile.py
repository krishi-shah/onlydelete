"""Attacks from the hostile review. Each one tries to slip past the engine or the verifier."""

import sys
import time
from dataclasses import replace

import pytest

from onlydelete.engine import candidates_in, delete
from onlydelete.verifier import verify_file


def remove(source: str, *names: str) -> tuple[str, list[str]]:
    data = source.encode()
    approved = [c for c in candidates_in("m.py", data) if c.qualname in names]
    assert approved
    result = delete(data, approved)
    assert verify_file("m.py", data, result.source, approved).problems == ()
    return result.source.decode(), [r.reason for r in result.refused]


def rejected(before: str, after: str) -> bool:
    return bool(verify_file("m.py", before.encode(), after.encode()).problems)


LICENSE = "# Copyright someone\n# All rights reserved\n"


@pytest.mark.parametrize(
    "top", ["#!/usr/bin/env python\n\n" + LICENSE, '"""Doc."""\n' + LICENSE, "\n\n\n" + LICENSE]
)
@pytest.mark.parametrize("unit", ["import a\n", "def a():\n    pass\n"])
def test_license_below_line_two_survives(top: str, unit: str) -> None:
    after, _ = remove(f"{top}{unit}x = 1\n", "a")
    assert LICENSE in after
    assert rejected(f"{top}{unit}x = 1\n", top.replace(LICENSE, "") + "x = 1\n")


def test_script_metadata_survives() -> None:
    metadata = '# /// script\n# dependencies = ["requests"]\n# ///\n'
    source = f"#!/usr/bin/env python\n\n{metadata}import a\nx = 1\n"
    assert metadata in remove(source, "a")[0]
    assert rejected(source, "#!/usr/bin/env python\n\nx = 1\n")


def test_heading_above_an_import_group_survives() -> None:
    source = "x = 1\n# Standard library\nimport a\nimport b\n"
    assert remove(source, "a")[0] == "x = 1\n# Standard library\nimport b\n"


def test_comment_cannot_become_the_shebang() -> None:
    source = "import a\n#!/bin/evil\nx = 1\n"
    after, reasons = remove(source, "a")
    assert after == source
    assert "shebang" in reasons[0]
    assert rejected(source, "#!/bin/evil\nx = 1\n")


def test_import_that_probes_for_a_feature_is_kept() -> None:
    source = "try:\n    import fast\n    HAS = True\nexcept ImportError:\n    HAS = False\n"
    after, reasons = remove(source, "fast")
    assert after == source
    assert "try" in reasons[0]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # Cutting a blank line after a backslash joins two statements into a call.
        ("x = f \\\n\nimport a\n(y)\n", "x = f \\\n(y)\n"),
        # Text that looks like code inside a string.
        ('s = """\nimport a\n"""\n', 's = """\n"""\n'),
        ('s = """\ndef f():\n    pass\n"""\n', 's = """\n"""\n'),
        ('s = f"""\n{x}\n\n"""\nimport a\n', 's = f"""\n{x}\n"""\n'),
        # Cutting a unit together with a line that is not part of it.
        ("def f():\n    pass\ncheck()\nx = 1\n", "x = 1\n"),
        ("@a\ndef f():\n    pass\nx = 1\n", "def f():\n    pass\nx = 1\n"),
        ("@a\ndef f():\n    pass\nx = 1\n", "@a\nx = 1\n"),
        # The decorator of one function moves to the next.
        ("@a\ndef f(): pass\ndef g(): pass\n", "@a\ndef g(): pass\n"),
        # Losing an else, except or finally branch.
        ("if x:\n    a()\nelse:\n    def f(): pass\n", "if x:\n    a()\n"),
        ("try:\n    a()\nfinally:\n    import b\n", "try:\n    a()\n"),
        # Code joins another block when the lines between are cut.
        (
            "def f():\n    pass\n\ndef g():\n    pass\n    live()\n",
            "def f():\n    pass\n    live()\n",
        ),
        ("from a import *\nx = 1\n", "x = 1\n"),
        ("from a import (\n    b,\n    c\n)\n", "from a import (\n    c\n"),
        ("import a\nb = 1\n", "import b\nb = 1\n"),
    ],
)
def test_rejects(before: str, after: str) -> None:
    assert rejected(before, after)


@pytest.mark.parametrize("codec", ["utf-7", "unicode_escape", "raw_unicode_escape"])
def test_codecs_that_hide_line_breaks_cannot_fool_the_verifier(codec: str) -> None:
    hidden = "+AAo-" if codec == "utf-7" else "\\u000a"
    before = f"# coding: {codec}\n# x{hidden}import a\nlive()\nx = 1\n"
    assert rejected(before, f"# coding: {codec}\n# x{hidden}import a\nx = 1\n")


def test_strict_mode_rejects_approval_for_another_version_of_the_file() -> None:
    before = b"def f():\n    return 'new and live'\nx = 1\n"
    old, _ = candidates_in("m.py", b"def f():\n    return 'old and dead'\nx = 1\n")
    assert verify_file("m.py", before, b"x = 1\n", [old]).problems
    current, _ = candidates_in("m.py", before)
    assert verify_file("m.py", before, b"x = 1\n", [current]).problems == ()
    assert verify_file("m.py", before, b"x = 1\n", [replace(current, path="n.py")]).problems


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("y = 1" + "\n" * 4000 + "import b" + "\n" * 4000 + "x = 1\n", "y = 1\nx = 2\n"),
        ("def f(): pass\n" * 4000 + "x = 1\n", "def f(): pass\n" * 2000 + "x = 2\n"),
    ],
    ids=["blank lines", "equal units"],
)
def test_crafted_files_cannot_stall_the_verifier(before: str, after: str) -> None:
    start = time.perf_counter()
    assert rejected(before, after)
    assert time.perf_counter() - start < 10


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("def ok(): return 1\ndef ok(): return 2\n", "def ok(): return 1\n"),
        ("ok = f()\ndef ok(): return 2\n", "ok = f()\n"),
        ("if a:\n    class ok: pass\nclass ok: pass\n", "if a:\n    class ok: pass\n"),
        ("from a import ok\nfrom b import ok\n", "from a import ok\n"),
        ("import a as ok\nimport b as ok\n", "import a as ok\n"),
        ("from a import (\n    ok,\n    x as ok,\n)\n", "from a import (\n    ok,\n)\n"),
        ("from a import ok\ndef ok(): pass\n", "from a import ok\n"),
        (
            "class A:\n    def ok(self): return 1\n    def ok(self): return 2\n",
            "class A:\n    def ok(self): return 1\n",
        ),
        ("def f():\n    ok = 1\n    def ok(): pass\n", "def f():\n    ok = 1\n"),
        ("def f(ok):\n    import ok\n    ok.x()\n", "def f(ok):\n    ok.x()\n"),
        ("def f(*ok):\n    def ok(): pass\n    x()\n", "def f(*ok):\n    x()\n"),
        (
            "def f():\n    global ok\n    def ok(): pass\n    x()\n",
            "def f():\n    global ok\n    x()\n",
        ),
    ],
)
def test_an_earlier_definition_cannot_silently_take_over(before: str, after: str) -> None:
    [problem] = verify_file("m.py", before.encode(), after.encode()).problems
    assert "ok" in problem
    assert "take its place" in problem
    source = before.encode()
    last = [c for c in candidates_in("m.py", source) if c.qualname.endswith("ok")][-1]
    assert delete(source, [last]).source == source


@pytest.mark.parametrize(
    "rest",
    [
        "if a:\n    def ok(): return 3\n",  # may never run
        "run(ok)\ndef ok(): return 3\n",  # too late for the call
        "if a:\n    from real import ok\n",
    ],
)
@pytest.mark.parametrize("cut", ["def ok(): return 2\n", "from real import ok\n"])
def test_a_later_definition_does_not_excuse_an_earlier_one(rest: str, cut: str) -> None:
    first = "from fake import ok\n"
    assert rejected(first + cut + rest, first + rest)
    assert rejected(first + rest + cut, first + rest)
    assert not rejected(cut + rest, rest)


def test_a_line_with_only_a_backslash_is_not_blank() -> None:
    assert rejected("def f(): pass\n\\\n\nx()\n", "x()\n")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # The earlier one goes, or both do, so nothing takes over.
        ("def ok(): return 1\ndef ok(): return 2\n", "def ok(): return 2\n"),
        ("x()\ndef ok(): return 1\ndef ok(): return 2\n", "x()\n"),
        # A repeated import, or another part of the same package.
        ("import a\nimport b\nimport a\n", "import a\nimport b\n"),
        ("import a.b\nimport a.c\n", "import a.b\n"),
        # Names in other scopes do not matter.
        (
            "def ok(): pass\nclass A:\n    x = 1\n    def ok(self): pass\n",
            "def ok(): pass\nclass A:\n    x = 1\n",
        ),
        # These share a name on purpose.
        (
            "class A:\n    @property\n    def ok(self): pass\n"
            "    @ok.setter\n    def ok(self, v): pass\n",
            "class A:\n    @property\n    def ok(self): pass\n",
        ),
        (
            "@f.register\ndef _(a): pass\n@f.register\ndef _(b): pass\n",
            "@f.register\ndef _(a): pass\n",
        ),
        ("@overload\ndef f(a): ...\n@overload\ndef f(b): ...\n", "@overload\ndef f(a): ...\n"),
    ],
)  # fmt: skip
def test_repeated_names_that_are_harmless_pass(before: str, after: str) -> None:
    assert not rejected(before, after)


@pytest.mark.parametrize(
    "source",
    [b"x = 0x" + b"f" * 9000 + b"\nimport a\ny()\n", b"y()\n\nimport a\n# \xe9 is not UTF-8\n"],
    ids=["huge number", "bad comment"],
)
def test_unreadable_files_are_rejected_without_a_crash(source: bytes) -> None:
    assert verify_file("m.py", source, source.replace(b"import a\n", b"")).problems


def test_large_files_are_checked_quickly() -> None:
    names = "".join(f"    n{i},\n" for i in range(8000))
    methods = "".join(f"    def m{i}(self): pass\n" for i in range(8000))
    rest = f"from a import (\n{names})\nclass A:\n{methods}y()\n"
    start = time.perf_counter()
    assert not rejected("X = 1\nimport b\n" + rest, rest)
    assert time.perf_counter() - start < 10


def test_a_file_that_does_not_parse_names_the_python_version() -> None:
    [problem] = verify_file("m.py", b"import a\nx = = 1\n", b"x = = 1\n").problems
    assert f"Python {sys.version_info.major}.{sys.version_info.minor}" in problem
