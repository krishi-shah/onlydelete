import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from onlydelete.cli import app

runner = CliRunner()
NAME = "é m.py"
BEFORE = b"import os\n\n\ndef f():\n    pass\n\n\nx = 1\n"


def git(*args: str) -> None:
    config = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    subprocess.run(["git", *config, *args], check=True, capture_output=True)


def commit() -> None:
    git("add", "-A")
    git("commit", "-qm", "change")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    (tmp_path / NAME).write_bytes(BEFORE)
    commit()
    return tmp_path


def test_accepts_a_pure_deletion(repo: Path) -> None:
    (repo / NAME).write_bytes(b"import os\n\n\nx = 1\n")
    commit()
    result = runner.invoke(app, ["verify", "HEAD~1", "HEAD", "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert payload["lines_removed"] == 4
    assert payload["files"][0]["removed"][0]["qualname"] == "f"
    assert "Added lines: 0" in runner.invoke(app, ["verify", "HEAD~1", "HEAD"]).output


def test_rejects_an_edit_with_exit_code_four(repo: Path) -> None:
    (repo / NAME).write_bytes(b"import os\n\n\nx = 2\n")
    commit()
    result = runner.invoke(app, ["verify", "HEAD~1", "HEAD"])
    assert result.exit_code == 4
    assert NAME in result.output


def test_rejects_a_rename(repo: Path) -> None:
    git("mv", NAME, "new.py")
    commit()
    assert runner.invoke(app, ["verify", "HEAD~1", "HEAD"]).exit_code == 4


def test_checks_the_whole_repo_from_a_subfolder(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / NAME).write_bytes(b"import os\n\n\nx = 2\n")
    commit()
    (repo / "sub").mkdir()
    monkeypatch.chdir(repo / "sub")
    assert runner.invoke(app, ["verify", "HEAD~1", "HEAD"]).exit_code == 4


@pytest.mark.parametrize("bad", ["nope", "--output=x"])
def test_bad_revision_exits_two(repo: Path, bad: str) -> None:
    assert runner.invoke(app, ["verify", "--", bad, "HEAD"]).exit_code == 2
    assert not (repo / "x").exists()


def test_outside_a_repo_exits_two(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert runner.invoke(app, ["verify", "HEAD", "HEAD"]).exit_code == 2


def test_a_deleted_file_is_named_as_a_whole_file(repo: Path) -> None:
    git("rm", "-q", NAME)
    git("commit", "-qm", "change")
    result = runner.invoke(app, ["verify", "HEAD~1", "HEAD"])
    assert result.exit_code == 0
    assert "  removed the whole file (8 lines)" in result.output
    assert "Lines removed: 8. Added lines: 0" in result.output


def test_moving_code_to_another_file_is_rejected(repo: Path) -> None:
    (repo / "other.py").write_bytes(b"y = 1\n")
    commit()
    git("rm", "-q", NAME)
    (repo / "other.py").write_bytes(b"y = 1\n" + BEFORE)
    commit()
    assert runner.invoke(app, ["verify", "HEAD~1", "HEAD"]).exit_code == 4


def test_the_summary_says_how_much_is_left_to_read(repo: Path) -> None:
    (repo / "bad.py").write_bytes(b"y = f()\n")
    (repo / "notes.md").write_bytes(b"old\n")
    commit()
    (repo / NAME).write_bytes(b"import os\n\n\nx = 1\n")
    (repo / "bad.py").write_bytes(b"y = g()\n")
    (repo / "notes.md").unlink()
    commit()
    result = runner.invoke(app, ["verify", "HEAD~1", "HEAD"])
    assert result.exit_code == 4
    assert "1 of 3 files needs a closer look" in result.output


def test_a_shortened_import_is_counted_like_git_does(repo: Path) -> None:
    (repo / NAME).write_bytes(b"from a import b, c\nb()\n")
    commit()
    (repo / NAME).write_bytes(b"from a import b\nb()\n")
    commit()
    result = runner.invoke(app, ["verify", "HEAD~1", "HEAD"])
    assert result.exit_code == 0
    assert "removed import c (line 1)" in result.output
    assert "Lines removed: 1. Added lines: 1 (shortened imports)" in result.output
    payload = json.loads(runner.invoke(app, ["HEAD~1", "HEAD", "--json"]).output)
    assert (payload["lines_removed"], payload["lines_added"]) == (1, 1)
