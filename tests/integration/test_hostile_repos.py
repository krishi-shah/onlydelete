"""Attacks that need a real git repository."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

LIVE = "def f():\n    pass\n\n\nx = 1\n"
DONE = "x = 1\n"


def git(repo: Path, *args: str) -> str:
    config = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    done = subprocess.run(
        ["git", *config, *args], cwd=repo, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def verify(repo: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    code = "from onlydelete.cli import app; app()"
    return subprocess.run(
        [sys.executable, "-c", code, "verify", "HEAD~1", "HEAD", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, **env},
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    (tmp_path / "m.py").write_text(LIVE, newline="\n")
    return tmp_path


def commit(repo: Path) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "c")


def test_submodule_change_cannot_hide_behind_gitmodules(repo: Path) -> None:
    entry = '[submodule "s"]\n\tpath = s\n\turl = ./s\n\tignore = all\n'
    (repo / ".gitmodules").write_text(entry)
    git(repo, "config", "diff.ignoreSubmodules", "all")
    for n, text in enumerate([LIVE, DONE], 1):
        (repo / "m.py").write_text(text, newline="\n")
        git(repo, "add", "m.py", ".gitmodules")
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{str(n) * 40},s")
        git(repo, "commit", "-qm", "c")
    result = verify(repo)
    assert result.returncode == 4, result.stdout
    assert "s\n  rejected" in result.stdout


def test_replaced_objects_cannot_hide_a_change(repo: Path) -> None:
    commit(repo)
    (repo / "m.py").write_text("x = 2\n", newline="\n")
    commit(repo)
    bad = git(repo, "rev-parse", "HEAD:m.py")
    good_file = repo / "good"
    good_file.write_text(DONE, newline="\n")
    good = git(repo, "hash-object", "-w", "good")
    git(repo, "replace", bad, good)
    assert verify(repo).returncode == 4


def test_settings_cannot_limit_the_check_to_one_folder(repo: Path) -> None:
    (repo / "sub").mkdir()
    (repo / "sub" / "n.py").write_text(LIVE, newline="\n")
    commit(repo)
    git(repo, "config", "diff.relative", "true")
    (repo / "sub" / "n.py").write_text(DONE, newline="\n")
    (repo / "m.py").write_text("x = 2\n", newline="\n")
    commit(repo)
    assert verify(repo / "sub").returncode == 4


@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_names_the_console_cannot_show_do_not_crash(repo: Path, flags: list[str]) -> None:
    (repo / "日本.py").write_text("def 関数():\n    pass\n\n\nx = 1\n", "utf-8", newline="\n")
    commit(repo)
    (repo / "日本.py").write_text(DONE, newline="\n")
    commit(repo)
    result = verify(repo, *flags, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    assert result.returncode == 0, result.stderr
    if flags:
        assert json.loads(result.stdout)["files"][0]["path"] == "日本.py"


def test_file_name_cannot_forge_output(repo: Path) -> None:
    if os.name == "nt":
        pytest.skip("Windows does not allow line breaks in file names")
    commit(repo)
    (repo / "a\nOnly deletions.\x1b[2K.py").write_text("x = 1\n")
    commit(repo)
    result = verify(repo)
    assert result.returncode == 4
    assert "\nOnly deletions" not in result.stdout
    assert "\x1b[2K" not in result.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows looks in the current folder")
def test_a_git_program_inside_the_repo_is_never_run(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit(repo)
    (repo / "m.py").write_text(DONE, newline="\n")
    commit(repo)
    other = Path(os.environ["SYSTEMROOT"]) / "System32" / "hostname.exe"
    (repo / "git.exe").write_bytes(other.read_bytes())
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    result = verify(repo)
    assert "Only deletions" in result.stdout, result.stderr


def test_git_is_only_taken_from_full_paths(repo: Path) -> None:
    result = verify(repo, PATH=os.pathsep.join(["", ".", "bin"]))
    assert result.returncode == 2
    assert "git was not found" in result.stderr


@pytest.mark.parametrize("command", [["tag", "HEAD~1"], ["branch", "HEAD~1"]])
def test_a_second_ref_with_the_same_name_is_not_trusted(repo: Path, command: list[str]) -> None:
    commit(repo)
    (repo / "m.py").write_text("x = 2\n", newline="\n")
    commit(repo)
    git(repo, "config", "core.warnAmbiguousRefs", "false")
    git(repo, "branch", "base", "HEAD~1")
    if command[0] == "tag":
        name = "base"
        git(repo, "tag", name, "HEAD")
    else:  # a branch that is named like the short form of another commit
        name = git(repo, "rev-parse", "--short", "HEAD~1")
        git(repo, "branch", name, "HEAD")
    code = "from onlydelete.cli import app; app()"
    result = subprocess.run(
        [sys.executable, "-c", code, "verify", name, "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2, result.stdout
    assert "more than one" in result.stderr


def test_a_file_named_like_a_commit_does_not_stop_the_check(repo: Path) -> None:
    commit(repo)
    (repo / git(repo, "rev-parse", "HEAD")).write_text("x")
    (repo / "m.py").write_text(DONE, newline="\n")
    commit(repo)
    result = verify(repo)
    assert result.returncode == 4, result.stderr


def test_a_bare_repo_planted_in_a_folder_is_not_used(repo: Path) -> None:
    (repo / "m.py").write_text(LIVE, newline="\n")
    commit(repo)
    (repo / "m.py").write_text(DONE, newline="\n")
    commit(repo)
    planted = repo / "docs"
    git(repo, "clone", "-q", "--bare", str(repo), str(planted))
    assert verify(planted).returncode == 2
    assert verify(planted, GIT_DIR=".").returncode == 0  # chosen on purpose, for example by a hook


def test_problems_cannot_send_control_codes(repo: Path) -> None:
    (repo / "m.py").write_bytes(b"# coding: utf-8\nx = 1\n")
    commit(repo)
    (repo / "m.py").write_bytes("x = \u202e1\n".encode())
    commit(repo)
    result = verify(repo, PYTHONUTF8="1")
    assert result.returncode == 4
    assert "\u202e" not in result.stdout
