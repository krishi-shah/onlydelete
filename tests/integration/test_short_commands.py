"""`onlydelete` alone has to find the right comparison, and must never leave anything out."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from onlydelete.cli import app

BEFORE = "import os\n\n\ndef f():\n    pass\n\n\nx = f2()\n"
CLEAN = "import os\n\n\nx = f2()\n"
EDITED = "import os\n\n\nx = f3()\n"


def git(*args: str) -> str:
    config = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    done = subprocess.run(["git", *config, *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


def save(text: str, name: str = "m.py") -> None:
    Path(name).write_text(text, newline="\n")


def commit(text: str, name: str = "m.py") -> None:
    save(text, name)
    git("add", "-A")
    git("commit", "-qm", "c")


def check(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, list(args))
    return result.exit_code, result.output


@pytest.fixture(params=["main", "master"])
def repo(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A branch named work, while the main branch has moved on."""
    folder = tmp_path / "repo"
    folder.mkdir()
    monkeypatch.chdir(folder)
    git("init", "-q", "-b", request.param)
    commit(BEFORE)
    git("checkout", "-q", "-b", "work")
    git("checkout", "-q", request.param)
    commit("y = f4()\n", "other.py")
    git("checkout", "-q", "work")
    return folder


def main_branch() -> str:
    return "main" if git("branch", "--list", "main") else "master"


def test_checks_the_commits_of_this_branch(repo: Path) -> None:
    commit(CLEAN)
    code, output = check()
    assert code == 0, output
    assert f"Compared with {main_branch()}" in output
    assert "removed function f" in output
    assert "other.py" not in output


def test_checks_work_that_is_not_committed(repo: Path) -> None:
    save(CLEAN)
    assert check()[0] == 0
    save(EDITED)
    assert check()[0] == 4
    git("add", "-A")
    save(CLEAN)  # what is on disk counts, not what was staged before
    assert check()[0] == 0


def test_an_edit_with_the_same_size_and_time_is_found(repo: Path) -> None:
    past = 1_600_000_000
    save(CLEAN)
    os.utime("m.py", (past, past))
    git("add", "-A")
    assert len(EDITED) == len(CLEAN)
    save(EDITED)
    os.utime("m.py", (past, past))
    assert check()[0] == 4


def test_an_edit_in_a_commit_is_found_below_clean_work(repo: Path) -> None:
    commit(BEFORE.replace("f2", "f3"))
    save(EDITED)
    assert check()[0] == 4


def test_a_new_file_counts_unless_git_ignores_it(repo: Path) -> None:
    save(CLEAN)
    save("def f():\n    pass\n", "moved.py")
    code, output = check()
    assert code == 4
    assert "moved.py" in output
    Path(".git/info/exclude").write_text("moved.py\n")
    assert check()[0] == 0


def test_works_from_a_subfolder(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    save(EDITED)
    (repo / "sub").mkdir()
    monkeypatch.chdir(repo / "sub")
    assert check()[0] == 4


def test_leaves_the_repo_as_it_was(repo: Path) -> None:
    save("staged\n", "a.txt")
    git("add", "a.txt")
    save(CLEAN)
    save("new\n", "b.txt")

    def state() -> list[object]:
        files = sorted(p for p in Path(".git").rglob("*") if p.is_file())
        return [git("status", "--porcelain"), *((p, p.read_bytes()) for p in files)]

    before = state()
    assert check()[0] == 4
    assert state() == before


def test_checks_another_branch_by_name(repo: Path) -> None:
    git("checkout", "-q", "-b", "bad")
    commit(EDITED)
    git("checkout", "-q", "work")
    save("not part of the other branch\n", "junk.txt")
    assert check("bad")[0] == 4
    git("checkout", "-q", "-b", "good")
    Path("junk.txt").unlink()
    commit(CLEAN)
    git("checkout", "-q", "work")
    assert check("good")[0] == 0


def test_the_old_form_still_works(repo: Path) -> None:
    commit(CLEAN)
    plain = check("HEAD~1", "HEAD")
    assert plain[0] == 0
    assert check("verify", "HEAD~1", "HEAD") == plain
    assert check("verify") == check()
    payload = json.loads(check("--json")[1])
    assert payload["ok"] is True


def test_on_the_main_branch_only_new_work_is_checked(repo: Path, tmp_path: Path) -> None:
    git("checkout", "-q", main_branch())
    assert "Nothing changed" in check()[1]
    save(EDITED)
    assert check()[0] == 4
    save(CLEAN)
    assert check()[0] == 0
    # With a remote, commits that are not pushed yet count too.
    git("checkout", "-q", "--", "m.py")
    git("clone", "-q", "--bare", ".", str(tmp_path / "remote"))
    git("remote", "add", "origin", str(tmp_path / "remote"))
    git("fetch", "-q", "origin")
    commit(EDITED)
    assert check()[0] == 4


@pytest.mark.parametrize("stale", ["local", "remote"])
def test_an_out_of_date_main_branch_does_not_matter(repo: Path, tmp_path: Path, stale: str) -> None:
    main = main_branch()
    old, new = git("rev-parse", "work"), git("rev-parse", main)
    git("update-ref", f"refs/remotes/origin/{main}", old if stale == "remote" else new)
    git("checkout", "-q", "-B", "work", new)
    git("update-ref", f"refs/heads/{main}", old if stale == "local" else new)
    commit(CLEAN)
    code, output = check()
    assert code == 0, output
    assert "other.py" not in output


def test_finds_a_main_branch_with_another_name(repo: Path) -> None:
    main = main_branch()
    git("branch", "-q", "-m", main, "develop")
    save(CLEAN)
    code, output = check()
    assert code == 2
    assert "onlydelete BASE HEAD" in output
    git("update-ref", "refs/remotes/origin/develop", "develop")
    git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    code, output = check()
    assert code == 0
    assert "develop" in output


def test_a_tag_cannot_pose_as_the_main_branch(repo: Path) -> None:
    commit(EDITED)
    git("tag", main_branch(), "HEAD")
    assert check()[0] == 4


def test_a_commit_that_is_already_merged_is_not_called_clean(repo: Path) -> None:
    code, output = check(f"{main_branch()}~1")
    assert code == 2
    assert "already part of" in output


def test_bad_usage_says_what_to_do(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, output = check("nope")
    assert code == 2
    assert "no branch or commit named 'nope'" in output
    code, output = check("a", "b", "c")
    assert code == 2
    assert "onlydelete BASE HEAD" in output
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    code, output = check()
    assert code == 2
    assert "not a git repository" in output


def test_a_new_repo_without_commits_is_explained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    assert check()[0] == 2
