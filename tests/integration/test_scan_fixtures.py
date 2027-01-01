"""Each fixture is a small project with the result that `clean` has to give."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from onlydelete.cli import app

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NAMES = sorted(p.parent.name for p in FIXTURES.glob("*/expected.json"))


def scan(root: Path, *args: str) -> dict[str, list[dict[str, object]]]:
    result = CliRunner().invoke(app, ["clean", str(root), "--dry-run", "--json", *args])
    assert result.exit_code == 0, result.output
    payload: dict[str, list[dict[str, object]]] = json.loads(result.output)
    return payload


def gate(item: dict[str, object]) -> str:
    """Which check said no, by the words that it uses."""
    reason = str(item["reason"])
    starts = {"only tests": "tests", "the keep setting": "config", "the block": "engine"}
    found = [name for start, name in starts.items() if reason.startswith(start)]
    if "the name also appears" in reason or "a string built at run time" in reason:
        found.append("text")
    return found[0] if found else "convention"


def make_repo(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8", newline="\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-c", "core.autocrlf=false", "add", "-A"], cwd=root, check=True)
    return root


@pytest.mark.parametrize("name", NAMES)
def test_fixture(name: str, tmp_path: Path) -> None:
    expected = json.loads((FIXTURES / name / "expected.json").read_text(encoding="utf-8"))
    shutil.copytree(FIXTURES / name / "project", tmp_path / "p")
    root = make_repo(tmp_path / "p", {})
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    payload = scan(root, *(["--app"] if expected["app"] else []))

    assert sorted(str(c["name"]) for c in payload["deleted"]) == sorted(expected["pass"])
    assert {str(c["name"]): gate(c) for c in payload["kept"]} == expected["kept"]
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize(
    ("files", "kept"),
    [
        ({"n.ipynb": '{"cells": ["lonely()"]}'}, "text"),
        ({"broken.py": "def (:\n    lonely()\n"}, "text"),
        ({"m.pyi": "def lonely() -> int: ...\n"}, "text"),
        ({"Dockerfile": "RUN python -c 'import m; m.lonely()'\n"}, "text"),
        ({"n.py": "import m  # see lonely\n"}, "text"),
        ({"n.py": "import m\n\nNAME = 'lo' + 'nely'\nprint(NAME, '%sonely' % 'l')\n"}, "text"),
        ({"n.py": "import inspect\nimport m\n\nprint(inspect.getmembers(m))\n"}, "convention"),
        ({"n.py": "import m\n\n\ndef f(x):\n    return vars(m)[x]\n\n\nf(1)\n"}, "convention"),
        ({"n.py": "import m\n\nprint(m)\n"}, "convention"),
        ({"n.py": "import m\n\nprint(m.__dict__)\n"}, "convention"),
        ({"n.py": "import m\n\n\ndef f(x):\n    return x.__dict__\n\n\nf(m)\n"}, "convention"),
        ({"n.py": "print(__import__)\n"}, "convention"),  # nothing imports m.py
        ({"m.py": "__all__ = ['lonely']\n\n\ndef lonely():\n    return 1\n"}, "convention"),
        ({"m.py": "def lonely():\n    return 1\n\n\neval('1')\n"}, "convention"),
        (
            {"m.py": "import sys\n\n\ndef lonely():\n    return 1\n\n\nsys.modules[__name__]\n"},
            "convention",
        ),
        ({"pyproject.toml": '[tool.onlydelete]\nkeep = ["m.lon*"]\n'}, "config"),
    ],
)
def test_hidden_uses_are_kept(files: dict[str, str], kept: str, tmp_path: Path) -> None:
    base = {"m.py": "def lonely():\n    return 1\n"}
    if "n.py" not in files:
        base["start.py"] = "import m\n"
    payload = scan(make_repo(tmp_path, {**base, **files}), "--app")
    assert payload["deleted"] == []
    assert [(c["name"], gate(c)) for c in payload["kept"]] == [("lonely", kept)]


@pytest.mark.parametrize(
    "files",
    [
        # Found in healthchecks: Django calls the methods of a class that it is given.
        {"m.py": "class A:\n    def to_url(self):\n        return 1\n\n\nregister(A, 'a')\n"},
        {"m.py": "class A:\n    def to_url(self):\n        return 1\n\n\nregister(A())\n"},
        {"m.py": "class B:\n    def go(self):\n        return 1\n\n\n"
                 "class A(B):\n    pass\n\n\nregister(x=[A])\n"},
        # Found in Nikola: the import is of the standard library, and the file is a plugin.
        {"p/__init__.py": "", "p/gzip.py": "def go():\n    pass\n", "start.py": "import gzip\n"},
        {"p.py": "def go():\n    pass\n", "tests/test_p.py": "import p\n"},
        {"m.py": "def makeExtension():\n    return 1\n"},
        # Found in LNbits: kept for other projects until they have moved on.
        {"m.py": "def old():\n    '''Deprecated, use new.'''\n"},
    ],
)  # fmt: skip
def test_wrong_deletions_from_real_apps(files: dict[str, str], tmp_path: Path) -> None:
    payload = scan(make_repo(tmp_path, {"start.py": "import m\n", **files}), "--app")
    assert payload["deleted"] == []


def test_untracked_files_are_searched_too(tmp_path: Path) -> None:
    make_repo(tmp_path, {"m.py": "def lonely():\n    return 1\n"})
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    (tmp_path / "new.txt").write_text("lonely\n")
    assert scan(tmp_path, "--app")["deleted"] == []


@pytest.mark.parametrize(
    "name", ["vendor/x.py", "a/migrations/x.py", "tests/x.py", "my_test/x.py", "gen.py"]
)
def test_never_offers_code_it_should_not_touch(name: str, tmp_path: Path) -> None:
    text = "# Code generated by a tool. DO NOT EDIT.\n" if name == "gen.py" else ""
    make_repo(tmp_path, {name: text + "def lonely():\n    return 1\n"})
    payload = scan(tmp_path, "--app")
    assert payload["deleted"] == payload["kept"] == []


def test_exclude_setting(tmp_path: Path) -> None:
    config = '[tool.onlydelete]\napp = true\nexclude = ["old/"]\n'
    make_repo(tmp_path, {"old/m.py": "def lonely():\n    return 1\n", "pyproject.toml": config})
    assert scan(tmp_path)["deleted"] == []


@pytest.mark.parametrize("config", ["app = 1", "unknown = 1", 'keep = "x"', "app = ["])
def test_bad_config_exits_two(config: str, tmp_path: Path) -> None:
    make_repo(tmp_path, {"pyproject.toml": f"[tool.onlydelete]\n{config}\n"})
    assert CliRunner().invoke(app, ["clean", str(tmp_path)]).exit_code == 2


def test_outside_a_repo_exits_two(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert CliRunner().invoke(app, ["clean", str(tmp_path)]).exit_code == 2


def test_getattr_on_an_object_keeps_methods_but_not_functions(tmp_path: Path) -> None:
    text = (
        "class A:\n    def lonely(self):\n        return 1\n\n\n"
        "def unused():\n    return 1\n\n\nprint(getattr(A(), input()))\n"
    )
    payload = scan(make_repo(tmp_path, {"m.py": text, "start.py": "import m\n"}), "--app")
    assert [c["name"] for c in payload["deleted"]] == ["unused"]
    assert [c["name"] for c in payload["kept"]] == ["A.lonely"]
