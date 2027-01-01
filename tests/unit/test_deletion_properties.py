"""Random modules: whatever the engine removes, the verifier must accept."""

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from onlydelete.engine import candidates_in, delete
from onlydelete.verifier import verify_file

LEAVES = [
    ["{n} = 1"],
    ['{n} = "日本 # no"'],
    ['{n} = """', "# not a comment", "", 'def fake(): pass"""'],
    ["# note {n}"],
    [""],
    ["", ""],
    ["import {n}"],
    ["import {n}, {n}b"],
    ["from {n} import (", " first{n},", "    second{n} as s{n},  # é", "    third{n}", ")"],
    ["def {n}(): return 1  # one line"],
    ["if {n}: import {n}c"],
    ["import {n}d; {n} = 2"],
    ["def {n}(): {n}(); {n}()"],
    ["{n}(); {n}()"],
    ['"text {n}"'],
]
HEADS = [
    ["def {n}(a, *, b=1):"],
    ["async def {n}():"],
    ["class {n}:"],
    ["@deco", "@other(", "    1,", ")", "def {n}():"],
    ["# über {n}", "# more", "class {n}(Base):"],
    ["if {n}:"],
    ["for {n} in x:"],
    ["with {n}:"],
]


@st.composite
def blocks(draw: st.DrawFn, depth: int = 0) -> list[str]:
    lines: list[str] = []
    for _ in range(draw(st.integers(1, 4))):
        name = f"n{draw(st.integers(0, 30))}"
        if depth < 3 and draw(st.booleans()):
            lines += [x.replace("{n}", name) for x in draw(st.sampled_from(HEADS))]
            lines += ["    " + x if x else x for x in draw(blocks(depth=depth + 1))]
            lines += draw(st.sampled_from([[], ["    # trailing"]]))
        else:
            lines += [x.replace("{n}", name) for x in draw(st.sampled_from(LEAVES))]
    return [*lines, "z = 0"] if depth == 0 or draw(st.booleans()) else [*lines, "def last(): pass"]


@st.composite
def modules(draw: st.DrawFn) -> bytes:
    newline = draw(st.sampled_from(["\n", "\r\n"]))
    return (newline.join(draw(blocks())) + draw(st.sampled_from(["", newline]))).encode()


@settings(max_examples=600, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(source=modules(), data=st.data())
def test_verifier_accepts_every_engine_deletion(source: bytes, data: st.DataObject) -> None:
    found = candidates_in("m.py", source)
    flags = data.draw(st.lists(st.booleans(), min_size=len(found), max_size=len(found)))
    approved = [c for c, flag in zip(found, flags, strict=True) if flag]
    result = delete(source, approved)

    assert len(result.deleted) + len(result.refused) == len(approved)
    assert verify_file("m.py", source, result.source, approved).problems == ()
    assert verify_file("m.py", source, result.source).problems == ()
    if result.deleted:
        assert verify_file("m.py", source, result.source, []).problems

    remaining = iter(source.splitlines(keepends=True))
    assert all(line in remaining for line in result.source.splitlines(keepends=True))

    at = data.draw(st.integers(0, len(result.source)))
    tampered = result.source[:at] + b"Q" + result.source[at:]
    assert verify_file("m.py", source, tampered).problems
