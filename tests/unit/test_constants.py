"""A constant may go only when it is plain data and its name really disappears."""

import symtable

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from onlydelete.engine import candidates_in
from onlydelete.verifier import verify_file


def problems(before: str, after: str) -> tuple[str, ...]:
    return verify_file("m.py", before.encode(), after.encode()).problems


@pytest.mark.parametrize(
    "line",
    [
        "OLD = 10",
        "OLD = -1.5",
        "OLD = None",
        "OLD = 60 * 60 * 24  # a day",
        "OLD: int = 3",
        "OLD: Final[dict[str, int] | None] = None",
        'OLD = ("one" "two", b"x", [1, 2], {3}, {"a": {"b": ()}})',
        'OLD = """\nimport a\n\n# text\n"""',
        "OLD = [\n    1,\n\n    2,  # two\n]",
    ],
)
def test_accepts_a_constant_made_of_plain_data(line: str) -> None:
    report = verify_file("m.py", f"a()\n{line}\nb()\n".encode(), b"a()\nb()\n")
    assert report.problems == ()
    assert [(u.kind, u.qualname, u.start_line) for u in report.removed] == [("constant", "OLD", 2)]


@pytest.mark.parametrize(
    "line",
    [
        "OLD = f()",
        "OLD = other",
        "OLD = a.b",
        "OLD = [f()]",
        "OLD = {**f()}",
        "OLD = f'{x}'",
        "OLD = lambda: 1",
        "OLD = [n for n in x]",
        "OLD = (NEW := 1)",
        "OLD = 1 if x else 2",
        "OLD = 1 < 2",
        "OLD: f() = 1",
        "OLD: (NEW := int) = 1",
        "OLD: int",
        "OLD = NEW = 1",
        "OLD, NEW = 1, 2",
        "OLD += 1",
        "OLD.x = 1",
        "OLD[0] = 1",
        "OLD = 1; f()",
        "f(); OLD = 1",
        "if x: OLD = 1",
        "class A:\n    OLD = 1",
        "def g():\n    OLD = 1\n    return 2",
        "assert OLD",
        "__all__ = ['a']",
        "__version__ = '1'",
    ],
)
def test_rejects_anything_less_clear(line: str) -> None:
    gone = "\n".join(x for x in line.splitlines() if "OLD" not in x and "__" not in x)
    assert problems(f"a()\n{line}\nb()\n", f"a()\n{gone}\nb()\n".replace("\n\n", "\n"))


@pytest.mark.parametrize(
    "left",
    [
        "X = 1",
        "X: int = 1",
        "X += 1",
        "if a:\n    X = 1",
        "for X in a:\n    pass",
        "def f(a=(X := 1)):\n    pass",
        "def X():\n    pass",
        "class X:\n    pass",
        "def f():\n    global X\n    X = 1",
        "class A:\n    def f(self):\n        global X\n        X = 1",
        "import X",
        "import X.y",
        "from a import b as X",
        "from a import *",
        "if a:\n    from a import *",
        "try:\n    a()\nexcept E as X:\n    pass",
        "match a:\n    case X:\n        pass",
        "match a:\n    case [*X]:\n        pass",
        "match a:\n    case {1: 2, **X}:\n        pass",
        "with a as X:\n    pass",
        "a, (b, *X) = c",
        "del X",
    ],
)
def test_rejects_when_the_name_would_get_another_value(left: str) -> None:
    for before in (f"{left}\nX = 0\na()\n", f"X = 0\n{left}\na()\n"):
        [problem] = problems(before, before.replace("X = 0\n", ""))
        assert "X" in problem


def test_rejects_when_a_builtin_would_take_over() -> None:
    assert "max" in problems("max = 3\nprint(max)\n", "print(max)\n")[0]


@pytest.mark.parametrize(
    "left",
    [
        "def f(X):\n    return X",
        "def f():\n    X = 1\n    return X",
        "class A:\n    X = 1",
        "print(X)",
    ],
)
def test_accepts_when_the_name_only_lives_in_other_scopes_or_is_read(left: str) -> None:
    assert problems(f"X = 0\n{left}\n", f"{left}\n") == ()


def test_accepts_a_constant_together_with_the_function_that_set_it() -> None:
    function = "def f():\n    global X\n    X = 1\n"
    assert problems(f"X = None\n\n\n{function}\n\na()\n", "a()\n") == ()
    assert problems("X = 1\nX = 2\na()\n", "a()\n") == ()


def test_comment_above_may_go_but_a_header_may_not() -> None:
    assert problems("a()\n\n# seconds\nX = 1\nb()\n", "a()\n\nb()\n") == ()
    assert problems("a()\n\n# seconds\nX = 1\nb()\n", "a()\n\n# seconds\nb()\n") == ()
    assert problems("# Copyright\nX = 1\nb()\n", "b()\n")
    assert problems("a()\nX = 1\n    # indented\nb()\n", "a()\nb()\n")


def test_text_after_it_cannot_become_the_docstring() -> None:
    assert problems('X = 1\n"""about X"""\n', '"""about X"""\n')
    assert problems('a()\nX = 1\n"""about X"""\n', "a()\n")


def test_changing_the_value_is_still_an_edit() -> None:
    assert problems("X = 1\n", "X = 2\n")
    assert problems("X = [\n    1,\n    2,\n]\n", "X = [\n    1,\n]\n")


def test_strict_mode_only_allows_the_constant_that_was_approved() -> None:
    before = b"import a\nX = 1\nY = 2\nb()\n"
    a, x, y = candidates_in("m.py", before)
    assert verify_file("m.py", before, b"X = 1\nY = 2\nb()\n", [a]).problems == ()
    assert verify_file("m.py", before, b"Y = 2\nb()\n", [a]).problems
    assert verify_file("m.py", before, b"Y = 2\nb()\n", [a, y]).problems
    assert verify_file("m.py", before, b"Y = 2\nb()\n", [a, x]).problems == ()


STATEMENTS = [
    "{n} = 1",
    "{n}: int = 2",
    "{n} = f()",
    "{n} = {m} = 3",
    "{n} += 1",
    "if a:\n    {n} = 4",
    "def {n}():\n    global {m}\n    {m} = 5",
    "def g():\n    {n} = 6",
    "class {n}:\n    {m} = 7",
    "import {n}.{m}",
    "for {n} in {m}:\n    pass",
    "print({n}, {m})",
]


def module_level_names(source: str) -> set[str]:
    """Names with a value at module level, according to Python's own compiler."""
    found, tables = set(), [symtable.symtable(source, "m.py", "exec")]
    for table in tables:
        tables += table.get_children()
        for s in table.get_symbols():
            bound = s.is_assigned() or s.is_imported()
            if bound and (table.get_type() == "module" or s.is_declared_global()):
                found.add(s.get_name())
    return found


@settings(max_examples=600, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    parts=st.lists(
        st.tuples(
            st.sampled_from(STATEMENTS),
            st.sampled_from("XYZ"),
            st.sampled_from("XYZ"),
            st.booleans(),
        ),
        min_size=1,
        max_size=7,
    )
)
def test_an_accepted_constant_is_really_gone(parts: list[tuple[str, str, str, bool]]) -> None:
    blocks = [(s.replace("{n}", n).replace("{m}", m) + "\n", cut) for s, n, m, cut in parts]
    before = "".join(text for text, _ in blocks)
    after = "".join(text for text, cut in blocks if not cut)
    report = verify_file("m.py", before.encode(), after.encode())
    constants = {u.qualname for u in report.removed if u.kind == "constant"}
    assert constants.isdisjoint(module_level_names(after))

    # When only constants go, the reverse holds too: nothing harmless is rejected.
    if all(s in STATEMENTS[:2] for s, _, _, cut in parts if cut):
        wanted = {n for _, n, _, cut in parts if cut}
        assert (report.problems == ()) == wanted.isdisjoint(module_level_names(after))
