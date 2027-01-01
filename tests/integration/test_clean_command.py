"""`onlydelete clean` changes files, so these tests are about what it must never do."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from onlydelete import clean as clean_module
from onlydelete.cli import app, clean

PYTHON = "import os\nimport sys\n\n\ndef unused():\n    return os.name\n\n\nprint(sys.path)\n"
CLEANED = "import sys\n\n\nprint(sys.path)\n"
SCRIPT = "export {};\n\nfunction unused() {}\n"


def git(*args: str) -> str:
    config = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    done = subprocess.run(["git", *config, *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


def save(files: dict[str, str]) -> None:
    for name, text in files.items():
        Path(name).parent.mkdir(parents=True, exist_ok=True)
        Path(name).write_text(text, newline="\n")


def run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, ["clean", *args])
    return result.exit_code, result.output


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    git("init", "-q", "-b", "main")
    git("config", "core.autocrlf", "false")
    save({"start.py": "import app\n", "app.py": PYTHON, "web/a.js": SCRIPT})
    git("add", "-A")
    git("commit", "-qm", "c")
    return tmp_path


def test_deletes_and_can_be_undone(repo: Path) -> None:
    code, output = run()
    assert code == 0
    assert Path("app.py").read_text() == CLEANED
    assert Path("web/a.js").read_text() == "export {};\n"
    assert "deleted function unused (line 5)" in output
    assert "deleted import os (line 1)" in output
    assert "Deleted 3 unused things in 2 files. Lines removed: 7" in output
    assert "git restore :/" in output
    git("restore", ":/")
    assert Path("app.py").read_text() == PYTHON and git("status", "--porcelain") == ""


def test_second_run_finds_nothing(repo: Path) -> None:
    run()
    git("commit", "-qam", "c")
    code, output = run()
    assert code == 0 and "Found nothing" in output
    assert git("status", "--porcelain") == ""


def test_the_python_part_passes_our_own_check(repo: Path) -> None:
    run("--json")
    git("restore", "web")
    assert CliRunner().invoke(app, []).exit_code == 0


def test_dry_run_changes_nothing(repo: Path) -> None:
    save({"start.py": "import app  # edited\n"})
    code, output = run("--dry-run")
    assert code == 0 and "would delete function unused" in output and "undo" not in output
    assert Path("app.py").read_text() == PYTHON


@pytest.mark.parametrize("staged", [False, True])
def test_refuses_if_something_is_not_committed(staged: bool, repo: Path) -> None:
    save({"start.py": "import app  # edited\n"})
    if staged:
        git("add", "-A")
    code, output = run()
    assert code == 2 and "not committed" in output
    assert Path("app.py").read_text() == PYTHON


def test_new_files_are_searched_but_never_changed(repo: Path) -> None:
    save({"new.py": PYTHON.replace("unused", "fresh"), "notes.txt": "call unused() first\n"})
    code, _ = run()
    assert code == 0
    assert "def fresh" in Path("new.py").read_text()
    assert Path("app.py").read_text() == PYTHON


def test_files_that_git_would_not_bring_back_stay(repo: Path) -> None:
    git("update-index", "--assume-unchanged", "app.py")
    save({"app.py": PYTHON + "print(1)\n"})
    run()
    assert Path("app.py").read_text() == PYTHON + "print(1)\n"


def test_only_cleans_the_given_folder(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run("web")[0] == 0
    assert git("diff", "--name-only") == "web/a.js"
    git("restore", ":/")
    monkeypatch.chdir(repo / "web")
    assert run()[0] == 0
    assert git("diff", "--name-only") == "web/a.js"


@pytest.mark.skipif(sys.platform == "win32", reason="links need special rights on Windows")
def test_does_not_follow_links(repo: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp("outside") / "a.py"
    outside.write_text(PYTHON)
    os.symlink(outside, "link.py")
    git("add", "-A")
    git("commit", "-qm", "c")
    run()
    assert outside.read_text() == PYTHON


def test_stops_if_a_file_changes_meanwhile(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan_cleanup = clean_module.plan_cleanup

    def slow(*args: object) -> object:
        plan = plan_cleanup(*args)  # type: ignore[arg-type]
        save({"web/a.js": SCRIPT + "edited();\n"})
        return plan

    monkeypatch.setattr("onlydelete.cli.plan_cleanup", slow)
    code, output = run()
    assert code == 2 and "web/a.js changed" in output
    assert Path("app.py").read_text() == PYTHON


def test_says_that_it_works_only_to_a_person(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    assert "Looking for" not in run("--dry-run")[1]
    terminal = Terminal()
    monkeypatch.setattr(sys, "stderr", terminal)
    clean(dry_run=True)
    assert terminal.getvalue().startswith("Looking for unused code in 3 files.")


def test_json_names_everything(repo: Path) -> None:
    save({"hook.py": "def helper():\n    pass\n"})
    git("add", "-A")
    git("commit", "-qm", "c")
    payload = json.loads(run("--json")[1])
    assert payload["dry_run"] is False and payload["lines_removed"] == 7
    assert {(d["path"], d["kind"], d["name"]) for d in payload["deleted"]} == {
        ("app.py", "function", "unused"),
        ("app.py", "import", "os"),
        ("web/a.js", "function", "unused"),
    }
    (kept,) = payload["kept"]
    assert kept["path"] == "hook.py" and "tool may load it" in kept["reason"]


def test_branch_with_the_name_of_a_command(repo: Path) -> None:
    git("checkout", "-q", "-b", "clean")
    git("checkout", "-q", "main")
    result = CliRunner().invoke(app, ["check", "main", "clean"])
    assert result.exit_code == 0 and "Nothing changed" in result.output


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("import os\nx = 1\n", "x = 1\n"),
        ("import os  # noqa\nx = 1\n", None),
        ("import readline\nx = 1\n", None),  # it changes how input() works
        ("import django\nx = 1\n", None),  # importing it may do something
        ("from a import (\n    b,\n    C,\n)\nx = C\n", "from a import (\n    C,\n)\nx = C\n"),
        ("from a import (\n    app,\n    C,\n)\nx = C\n", None),  # app is a module
        ("try:\n    import json\nexcept ImportError:\n    x = 1\n", None),
        ("import os\n__all__ = ['os']\n", None),
        ("import os\nx = 'os.path'\n", None),
    ],
)
def test_python_imports(text: str, left: str | None, repo: Path) -> None:
    save({"m.py": text})
    git("add", "-A")
    git("commit", "-qm", "c")
    run()
    assert Path("m.py").read_text() == (text if left is None else left)


@pytest.mark.parametrize("user", ["from m import os\n", "x = 'm.os'\n", "from m import *\n"])
def test_python_import_that_another_file_takes(user: str, repo: Path) -> None:
    save({"m.py": "import os\nx = 1\n", "user.py": user})
    git("add", "-A")
    git("commit", "-qm", "c")
    run()
    assert Path("m.py").read_text() == "import os\nx = 1\n"
