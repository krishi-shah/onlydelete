"""An import may lose names, even though its line has to be rewritten. Nothing else may change."""

import pytest

from onlydelete.engine import candidates_in
from onlydelete.verifier import verify_file


def check(before: str, after: str) -> tuple[bool, list[str], int, int]:
    """Whether it passed, the removed names, and the lines that were removed and added."""
    report = verify_file("m.py", before.encode(), after.encode())
    names = [u.qualname for u in report.removed]
    return not report.problems, names, report.lines_removed, report.lines_added


@pytest.mark.parametrize(
    ("before", "after", "names", "removed", "added"),
    [
        ("from a import b, c\n", "from a import b\n", ["c"], 1, 1),
        ("from a import b, c, d\n", "from a import c\n", ["b, d"], 1, 1),
        ("from a import b as x, c as y\n", "from a import c as y\n", ["x"], 1, 1),
        ("from ..a import b, c\n", "from ..a import c\n", ["b"], 1, 1),
        ("import a, b.c, d\n", "import a, d\n", ["b.c"], 1, 1),
        ("from a import (\n    b,\n    c,\n)\n", "from a import b\n", ["c"], 4, 1),
        ("from a import (\n  b, c,\n  d,\n)\n", "from a import (\n  b,\n  d,\n)\n", ["c"], 1, 1),
        ("from a import b, \\\n    c\n", "from a import b\n", ["c"], 2, 1),
        ("from a import b, c  # noqa\n", "from a import b  # noqa\n", ["c"], 1, 1),
        ("from a import b, c  # noqa\n", "from a import b\n", ["c"], 1, 1),
        ("if x:\n  from a import b, c\n  b()\n", "if x:\n  from a import b\n  b()\n", ["c"], 1, 1),
        ("def f():\n    from a import b, c\n", "def f():\n    from a import b\n", ["c"], 1, 1),
        ("from a import b, c\r\nx()\r\n", "from a import b\r\nx()\r\n", ["c"], 1, 1),
        ("from a import b, c", "from a import b", ["c"], 1, 1),
        ("from a import b, c\ndef c2(): pass\nx()\n", "from a import b\nx()\n", ["c", "c2"], 2, 1),
        ("import z\nfrom a import b, c\nimport y\n", "from a import b\n", ["z", "c", "y"], 3, 1),
    ],
)  # fmt: skip
def test_accepts_an_import_that_only_lost_names(
    before: str, after: str, names: list[str], removed: int, added: int
) -> None:
    assert check(before, after) == (True, names, removed, added)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("from a import b, c\n", "from a import d\n"),
        ("from a import b, c\n", "from a import b, d\n"),
        ("from a import b, c\n", "from a import b as c\n"),
        ("from a import b as x, c\n", "from a import b\n"),
        ("from a import b, c\n", "from z import b\n"),
        ("from a import b, c\n", "from .a import b\n"),
        ("from a import b, c\n", "import b\n"),
        ("import a.b, c\n", "import a\n"),
        ("from a import b, c, d\n", "from a import d, b\n"),
        ("from a import b, c\n", "from a import *\n"),
        ("from a import *\n", "from a import b\n"),
        ("from a import b, c\n", "from a import b, c, b\n"),
        # Only the import may change, and only by losing names.
        ("from a import b, c\n", "from a import b  # new\n"),
        ("from a import b, c  # x\n", "from a import b  # noqa\n"),
        ("from a import b, c\n", "from a import b; evil()\n"),
        ("from a import b, c; x()\n", "from a import b; x()\n"),
        ("from a import b, c; x()\n", "from a import b\n"),
        ("from a import b, c\nx = 1\n", "from a import b\nx = 2\n"),
        ("from a import b, c\n", "from a import b\n\n"),
        ("from a import b, c\n", "from a import b"),
        ("from a import b, c\r\n", "from a import b\n"),
        ("if x:\n    y()\n    from a import b, c\n", "if x:\n    y()\nfrom a import b\n"),
        ("from a import b, c\n", "from a import (\n    b,\n)\n"),
        ("from a import b, c\nfrom d import e, f\n", "from d import e\nfrom a import b\n"),
        ("from __future__ import annotations, division\n", "from __future__ import annotations\n"),
        # The name would get an earlier value back.
        ("from z import c\nfrom a import b, c\n", "from z import c\nfrom a import b\n"),
        ("s = '''\nfrom a import b, c\n'''\n", "s = '''\nfrom a import b\n'''\n"),
    ],
)
def test_rejects_every_other_change_to_an_import(before: str, after: str) -> None:
    assert not check(before, after)[0]


def test_strict_mode_never_allows_a_rewritten_line() -> None:
    before = b"from a import b, c\n"
    approved = candidates_in("m.py", before)
    assert verify_file("m.py", before, b"from a import b\n", approved).problems
