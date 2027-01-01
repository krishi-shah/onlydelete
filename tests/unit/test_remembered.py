"""A cleanup remembers what it read in a file. That must never change what it finds."""

import codecs
from pathlib import Path

import pytest

from onlydelete.clean import plan_cleanup
from onlydelete.config import Config
from onlydelete.detect.files import Files, load_files

TOOLS = "def unused():\n    return 1\n\n\ndef used():\n    return 2\n"
START = "import tools\n\nprint(tools.used())\n"


def deleted(files: dict[str, str], editable: set[str] | None = None, app: bool = True) -> list[str]:
    contents = {path: text.encode() for path, text in files.items()}
    found = Files(contents, frozenset(contents if editable is None else editable), [])
    return [item.name for item in plan_cleanup(found, Config(app=app)).deleted]


@pytest.mark.parametrize(
    "other",
    [
        "import tools\n\nprint(getattr(tools, input()))\n",
        "from tools import unused\n\nprint(unused())\n",
        "print('unused')\n",
    ],
)
def test_another_file_decides_each_time(other: str) -> None:
    files = {"start.py": START, "tools.py": TOOLS}
    assert deleted(files) == ["unused"]
    assert deleted({**files, "other.py": other}) == []
    assert deleted(files) == ["unused"]


def test_settings_decide_each_time() -> None:
    files = {"start.py": START, "tools.py": TOOLS}
    assert deleted(files, editable={"start.py"}) == []
    assert deleted(files) == ["unused"]
    assert deleted(files, editable=set()) == []


@pytest.mark.parametrize(
    "other",
    ["import * as all from './tools';\nfor (const k in all) all[k]();\n", "unused();\n"],
)
def test_another_script_decides_each_time(other: str) -> None:
    files = {
        "start.ts": "import { used } from './tools';\nused();\n",
        "tools.ts": "export function unused() {}\nexport function used() {}\n",
    }
    assert deleted(files) == ["unused"]
    assert deleted({**files, "other.ts": other}) == []
    assert deleted(files) == ["unused"]


def test_a_chain_goes_in_any_language() -> None:
    """Each round has to see what the one before it took away."""
    script = "export {};\nfunction a() { b(); }\nfunction b() { c(); }\nfunction c() {}\n"
    php = (
        "<?php\nclass A {\n    private function one() { $this->TWO(); }\n"
        "    private function two() {}\n    private function three() {}\n"
        "    public function go() { $this->Three(); }\n}\n"
    )
    python = "def a():\n    b()\n\n\ndef b():\n    c()\n\n\ndef c():\n    pass\n\n\nprint(1)\n"
    found = deleted({"a.ts": script, "a.php": php, "start.py": "import app\n", "app.py": python})
    assert sorted(found) == ["a", "a", "b", "b", "c", "c", "one", "two"]


def test_says_where_a_name_is_written() -> None:
    page = "<p>\n<i>unusedly</i>\n<b>unused</b>\n<b>unused</b>\n"
    files = {"start.py": START, "tools.py": TOOLS, "page.html": page}
    contents = {path: text.encode() for path, text in files.items()}
    plan = plan_cleanup(Files(contents, frozenset(contents), []), Config(app=True))
    assert [item.reason for item in plan.kept] == ["the name also appears in page.html, line 3"]


def test_gives_the_same_reason_every_time() -> None:
    """The order of a set is different in each run of Python."""
    names = [f"Child{letter}" for letter in "HCAFBGDE"]
    children = "".join(f"class {name}(Base):\n    pass\n\n\n" for name in names)
    calls = "".join(f"run({name}())\n" for name in names)
    code = f"class Base:\n    def unused(self):\n        pass\n\n\n{children}{calls}"
    contents = {"start.py": b"import tools\n", "tools.py": f"from lib import run\n{code}".encode()}
    plan = plan_cleanup(Files(contents, frozenset(contents), []), Config(app=True))
    reason = "ChildA is handed to other code, which may call its methods"
    assert [item.reason for item in plan.kept] == [reason]


def test_two_files_with_the_same_content() -> None:
    script = "export {};\nfunction unused() {}\n"
    assert deleted({"a.ts": script, "b.ts": script}) == ["unused", "unused"]


def test_reads_only_text(tmp_path: Path) -> None:
    late = b"x" * 9000 + b"\0"  # only the start decides, as in Git
    files = {
        "text.py": b"print(1)\n",
        "image.png": b"\x89PNG\0\0",
        "windows.cs": codecs.BOM_UTF16_LE + "class A {}".encode("utf-16-le"),
        "late.txt": late,
        "icon.bin": codecs.BOM_UTF16_LE + b"\0" * 20,  # starts like text, but is none
        "empty.py": b"",
    }
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    (tmp_path / "folder").mkdir()
    names = [*files, "folder", "missing.py"]
    found = load_files(tmp_path, names, names)
    assert list(found.contents) == ["text.py", "windows.cs", "late.txt", "empty.py"]
    assert found.contents["windows.cs"].endswith(b"class A {}")
    assert found.contents["late.txt"] == late
    assert "windows.cs" not in found.editable
