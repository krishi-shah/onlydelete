"""Which Python constants `clean` deletes. Anything that a tool may read by name has to stay."""

import pytest

from onlydelete.clean import plan_cleanup
from onlydelete.config import Config
from onlydelete.detect.files import Files

START = "import app.names\n\nprint(app.names.USED)\n"
NAMES = "USED = 1\nUNUSED = 60 * 60\n"


def clean(files: dict[str, str], config: Config | None = None) -> tuple[list[str], dict[str, str]]:
    contents = {path: text.encode() for path, text in files.items()}
    plan = plan_cleanup(Files(contents, frozenset(contents), []), config or Config(app=True))
    return [i.name for i in plan.deleted], {i.name: i.reason for i in plan.kept}


def test_deletes_an_unused_constant() -> None:
    contents = {"start.py": START.encode(), "app/names.py": NAMES.encode()}
    plan = plan_cleanup(Files(contents, frozenset(contents), []), Config(app=True))
    assert [(i.kind, i.name, i.line) for i in plan.deleted] == [("constant", "UNUSED", 2)]
    assert plan.after["app/names.py"] == b"USED = 1\n"


@pytest.mark.parametrize(
    "line",
    [
        "UNUSED: int = 5",
        "UNUSED = [\n    1,\n    2,\n]",
        "UNUSED = {'a': (1, 2)}  # a note",
        "_unused = None",
        "# about it\nUNUSED = 'text'",
    ],
)
def test_deletes_every_form_of_plain_data(line: str) -> None:
    deleted, _ = clean({"start.py": START, "app/names.py": f"USED = 1\n{line}\n"})
    assert [name.upper().lstrip("_") for name in deleted] == ["UNUSED"]


def test_goes_after_the_function_that_used_it() -> None:
    names = "USED = 1\nLIMIT = 5\n\n\ndef unused():\n    return LIMIT\n"
    assert clean({"start.py": START, "app/names.py": names})[0] == ["LIMIT", "unused"]


@pytest.mark.parametrize(
    "line",
    [
        "UNUSED = make()",  # a call may do something
        "UNUSED = USED",  # the name has to exist
        "UNUSED = OTHER = 1",
        "UNUSED = 1; USED = 2",
        "if USED:\n    UNUSED = 1",
        "class A:\n    UNUSED = 1\n\n\nprint(A)",
        "unused = 1",  # a framework may look for a name such as `app_name`
        "__unused__ = 1",
        'UNUSED = 1\n"""What UNUSED means."""',
        'UNUSED = 1\n"""What it means."""',
        "UNUSED = 1\nfrom os import *",
        "UNUSED = 1\nUNUSED = 2",
        "UNUSED = 1\n\n\ndef f():\n    global UNUSED\n\n\nf()",
    ],
)
def test_what_is_not_a_lone_constant_stays(line: str) -> None:
    names = f"USED = 1\n{line}\n"
    assert clean({"start.py": START, "app/names.py": names})[0] == []


@pytest.mark.parametrize(
    "other",
    [
        {"page.html": "{{ UNUSED }}"},
        {"README.md": "Set `UNUSED` to change it."},
        {"other.py": "# see UNUSED\n"},
        {"other.py": "print(getattr(app, 'UNUSED'))\n"},
        {"tests/test_names.py": "from app.names import UNUSED\n"},
        {"app/__init__.py": "from .names import UNUSED\n"},
    ],
)
def test_a_name_that_is_written_anywhere_stays(other: dict[str, str]) -> None:
    assert clean({"start.py": START, "app/names.py": NAMES, **other})[0] == []


@pytest.mark.parametrize(
    ("other", "reason"),
    [
        ({"other.py": "from app.names import *\n"}, "load everything"),
        ({"other.py": "from .names import (*)\n", "app/b.py": "from .names import *\n"}, "load"),
        ({"other.py": "server.load('app.names')\n"}, "load everything"),
        ({"server.toml": "settings = 'app.names'\n"}, "load everything"),
        ({"other.py": "import app.names as n\n\nprint(vars(n))\n"}, "at run time"),
        ({"other.py": "print(f'UNU{x}')\n"}, "built at run time"),
    ],
)
def test_a_file_that_is_read_as_a_whole_stays(other: dict[str, str], reason: str) -> None:
    deleted, kept = clean({"start.py": START, "app/names.py": NAMES, **other})
    assert deleted == []
    assert reason in kept["UNUSED"]


@pytest.mark.parametrize(
    "path",
    ["app/settings.py", "app/settings/base.py", "app/my_config.py", "app/defaults.py"],
)
def test_settings_stay(path: str) -> None:
    module = path.removesuffix(".py").replace("/", ".")
    start = f"import {module}\n\nprint({module}.USED)\n"
    deleted, kept = clean({"start.py": start, path: NAMES})
    assert deleted == [] and "looks like settings" in kept["UNUSED"]


def test_a_file_that_nothing_imports_stays() -> None:
    deleted, kept = clean({"plugin.py": NAMES})
    assert deleted == [] and "nothing in the project imports" in kept["UNUSED"]


@pytest.mark.parametrize("name", ["DOCUMENTATION", "VERSION", "PARALLEL_UPDATES"])
def test_names_that_tools_look_for_stay(name: str) -> None:
    deleted, kept = clean({"start.py": START, "app/names.py": f"USED = 1\n{name} = 1\n"})
    assert deleted == [] and name in kept


@pytest.mark.parametrize(
    "comment",
    [
        "# For compatibility with old plugins.\n# TODO: look at it again",
        "# Do not remove",
        "# pylint: disable=invalid-name",
        "# kept for backwards compatibility",
    ],
)
def test_a_comment_keeps_constants_and_functions(comment: str) -> None:
    """Nikola keeps a constant like this, and the second line of the comment hid the first."""
    names = f"USED = 1\n\n{comment}\nUNUSED = 1\n"
    deleted, kept = clean({"start.py": START, "app/names.py": names})
    assert deleted == [] and "on purpose" in kept["UNUSED"]
    if "pylint" not in comment:
        names = f"USED = 1\n\n\n{comment}\ndef unused():\n    pass\n"
        assert clean({"start.py": START, "app/names.py": names})[0] == []


def test_in_a_library_only_private_names_go() -> None:
    names = "USED = 1\nPUBLIC = 2\n_PRIVATE = 3\n"
    deleted, kept = clean(
        {"start.py": START, "app/names.py": names}, Config(has_build_backend=True)
    )
    assert deleted == ["_PRIVATE"]
    assert "library" in kept["PUBLIC"]


def test_the_keep_setting_works() -> None:
    config = Config(app=True, keep=("app.names.*",))
    assert clean({"start.py": START, "app/names.py": NAMES}, config)[0] == []
