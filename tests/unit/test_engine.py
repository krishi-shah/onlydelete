import codecs
from dataclasses import replace

import pytest

from onlydelete.engine import Deletion, candidates_in, delete
from onlydelete.verifier import verify_file


def remove(source: str | bytes, *names: str) -> Deletion:
    data = source.encode() if isinstance(source, str) else source
    found = candidates_in("m.py", data)
    assert set(names) <= {c.qualname for c in found}
    return delete(data, [c for c in found if c.qualname in names])


def check(source: str, names: list[str], expected: str) -> None:
    result = remove(source, *names)
    assert result.refused == ()
    assert result.source.decode() == expected


def refused(source: str | bytes, *names: str) -> str:
    result = remove(source, *names)
    data = source.encode() if isinstance(source, str) else source
    assert result.source == data
    assert {r.candidate.qualname for r in result.refused} == set(names)
    return result.refused[0].reason


def test_removes_function_with_decorators_and_touching_comment() -> None:
    check(
        "x = 1\n\n\n# about f\n@deco\n@other(\n    1,\n)\ndef f():\n    return 1\n\n\ny = 2\n",
        ["f"],
        "x = 1\n\n\ny = 2\n",
    )


def test_keeps_comment_separated_by_a_blank_line() -> None:
    check("x = 1\n# section\n\ndef f():\n    pass\n", ["f"], "x = 1\n# section\n")


def test_keeps_comment_that_belongs_to_the_block_above() -> None:
    source = "class A:\n    x = 1\n    # about x\ndef f():\n    pass\n"
    check(source, ["f"], "class A:\n    x = 1\n    # about x\n")


def test_removes_trailing_comment_inside_the_body() -> None:
    check("def f():\n    pass\n    # done\nx = 1\n", ["f"], "x = 1\n")


def test_keeps_file_header() -> None:
    source = "#!/usr/bin/env python\n# coding: utf-8\ndef f():\n    pass\nx = 1\n"
    check(source, ["f"], "#!/usr/bin/env python\n# coding: utf-8\nx = 1\n")


def test_text_that_looks_like_a_comment_in_a_string_is_kept() -> None:
    check('s = """\n# no"""\ndef f():\n    pass\n', ["f"], 's = """\n# no"""\n')


def test_removes_method_async_and_nested_function() -> None:
    source = (
        "class A:\n    def a(self):\n        def inner():\n            pass\n        return 1\n\n"
        "    async def b(self):\n        pass\n\n    c = 1\n"
    )
    check(
        source,
        ["A.a.<locals>.inner", "A.b"],
        "class A:\n    def a(self):\n        return 1\n\n    c = 1\n",
    )


def test_keeps_longer_blank_gap() -> None:
    source = (
        "class A:\n    x = 1\n\n    def a(self):\n        pass\n\n\ndef keep():\n    return 1\n"
    )
    check(source, ["A.a"], "class A:\n    x = 1\n\n\ndef keep():\n    return 1\n")


def test_no_final_newline_cuts_bytes_only() -> None:
    check("x = 1\n\n\ndef f():\n    pass", ["f"], "x = 1\n")


def test_crlf_and_non_ascii_survive() -> None:
    source = 'a = "é"\r\n\r\ndef f():\r\n    return "ß"\r\n\r\nb = "日本"\r\n'
    check(source, ["f"], 'a = "é"\r\n\r\nb = "日本"\r\n')


def test_latin_1_file_survives() -> None:
    source = '# coding: latin-1\nx = "é"\ndef f(): return "é"\ny = "é"\n'.encode("latin-1")
    assert remove(source, "f").source == '# coding: latin-1\nx = "é"\ny = "é"\n'.encode("latin-1")


def test_approved_parent_takes_its_children() -> None:
    source = "class A:\n    def a(self):\n        pass\nx = 1\n"
    result = remove(source, "A", "A.a")
    assert result.source == b"x = 1\n"
    assert {c.qualname for c in result.deleted} == {"A", "A.a"}


def test_removes_whole_import_and_whole_line_names() -> None:
    check("import os\nimport sys\n", ["os"], "import sys\n")
    check("import os, sys\nx = 1\n", ["os", "sys"], "x = 1\n")
    check(
        "from a import (\n    b,\n    c as d,  # why\n    e\n)\n",
        ["d", "e"],
        "from a import (\n    b,\n)\n",
    )


@pytest.mark.parametrize(
    ("source", "names", "reason"),
    [
        ("class A:\n    def a(self):\n        pass\n", ["A.a"], "empty"),
        ("try:\n    import a\nexcept ImportError:\n    a = None\n", ["a"], "empty"),
        ("if x:\n    y = 1\nelse:\n    def f(): pass\n", ["f"], "empty"),
        ("import a; import b\n", ["a", "b"], "shares a line"),
        ("def f(): pass; x = 1\nif x: import a\n", ["a"], "shares a line"),
        ("if x: \\\n  import a\n", ["a"], "shares a line"),
        ("@(\n  deco\n)\ndef f(): pass\nx = 1\n", ["f"], "shares a line"),
        ("from a import b, c\n", ["b"], "rewrite"),
        ("from a import (b,\n    c)\n", ["c"], "rewrite"),
        ("from a import (\n    b\n    , c\n)\n", ["b"], "rewrite"),
        ('import a\n"""text"""\n', ["a"], "docstring"),
        ('class A:\n    def a(self): pass\n    "text"\n', ["A.a"], "docstring"),
    ],
)
def test_refuses(source: str, names: list[str], reason: str) -> None:
    assert reason in refused(source, *names)


def test_refuses_when_a_comment_would_become_the_encoding() -> None:
    assert "encoding" in refused("import a\n# coding: latin-1\nx = 1\n", "a")


def test_syntax_warnings_in_the_project_stay_quiet(recwarn: pytest.WarningsRecorder) -> None:
    source = b'x = "\\s"\ndef f(): pass\n'
    result = remove(source, "f")
    assert verify_file("m.py", source, result.source).problems == ()
    assert not recwarn.list


def test_never_offers_future_or_star_imports() -> None:
    source = b"from __future__ import annotations\nfrom a import *\n"
    assert candidates_in("m.py", source) == []


def test_refuses_stale_unparsable_bom_and_old_mac_files() -> None:
    source = b"def f():\n    pass\nx = 1\n"
    [found] = candidates_in("m.py", source)
    assert "changed" in delete(source + b"y = 2\n", [found]).refused[0].reason
    bad = b"def f(:\n"
    stale = replace(found, file_sha256=__import__("hashlib").sha256(bad).hexdigest())
    assert "parse" in delete(bad, [stale]).refused[0].reason
    assert "byte order mark" in refused(codecs.BOM_UTF8 + source, "f")
    assert candidates_in("m.py", b"x = 1\rdef f(): pass\r") == []


def test_unknown_and_unsupported_candidates_are_refused() -> None:
    source = b"def f():\n    pass\nx = 1\n"
    [found] = candidates_in("m.py", source)
    for wrong in (replace(found, start_line=2), replace(found, kind="package")):
        result = delete(source, [wrong])
        assert result.source == source
        assert len(result.refused) == 1


def test_ids_are_stable_and_unique() -> None:
    source = b"if x:\n    def f(): pass\nelse:\n    def f(): pass\n"
    ids = [c.id for c in candidates_in("m.py", source)]
    assert len(set(ids)) == 2
    assert ids == [c.id for c in candidates_in("m.py", b"# moved\n" + source)]
