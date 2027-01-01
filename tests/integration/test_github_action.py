"""The GitHub Action has to judge a whole pull request, or refuse to judge it."""

import json
import subprocess
from pathlib import Path

import pytest

from onlydelete.action import run

BEFORE = "import os\n\n\ndef f():\n    pass\n\n\nx = 1\n"
CLEAN = "import os\n\n\nx = 1\n"
EDITED = "import os\n\n\nx = 2\n"


def git(repo: Path, *args: str) -> str:
    config = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    done = subprocess.run(
        ["git", *config, *args], cwd=repo, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


class PullRequest:
    """A repo in the state that actions/checkout leaves it in for a pull request."""

    def __init__(self, folder: Path, commits: list[dict[str, str]]) -> None:
        self.repo = folder / "repo"
        self.summary = folder / "summary.md"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        self.commit({"m.py": BEFORE})
        git(self.repo, "checkout", "-q", "-b", "cleanup")
        for files in commits:
            self.commit(files)
        self.head = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "main")
        # The target branch has moved on since the pull request started.
        self.commit({"other.py": "y = 1\n"})
        git(self.repo, "checkout", "-q", "--detach")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge", "cleanup")
        event = folder / "event.json"
        event.write_text(json.dumps({"pull_request": {"head": {"sha": self.head}}}))
        self.env = {
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_EVENT_PATH": str(event),
            "GITHUB_SHA": git(self.repo, "rev-parse", "HEAD"),
            "GITHUB_STEP_SUMMARY": str(self.summary),
        }

    def commit(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            (self.repo / name).write_text(text, encoding="utf-8", newline="\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "c")


def start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commits: list[dict[str, str]]
) -> PullRequest:
    pull = PullRequest(tmp_path, commits)
    monkeypatch.chdir(pull.repo)
    return pull


def test_passes_a_clean_pull_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pull = start(tmp_path, monkeypatch, [{"m.py": CLEAN}])
    assert run(pull.env) == 0
    summary = pull.summary.read_text(encoding="utf-8")
    assert "removed function f" in summary
    assert "other.py" not in summary


def test_checks_every_commit_of_the_pull_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    edited = {"m.py": BEFORE.replace("x = 1", "x = 2")}
    pull = start(tmp_path, monkeypatch, [edited, {"m.py": EDITED}])
    assert run(pull.env) == 4
    assert "::error::" in capsys.readouterr().out


def test_refuses_a_checkout_of_the_branch_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    edited = {"m.py": BEFORE.replace("x = 1", "x = 2")}
    pull = start(tmp_path, monkeypatch, [edited, {"m.py": EDITED}])
    git(pull.repo, "checkout", "-q", pull.head)  # HEAD^1 would hide the first commit
    assert run(pull.env) == 2
    assert run({**pull.env, "GITHUB_SHA": pull.head}) == 2


def test_refuses_a_merge_of_something_else(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pull = start(tmp_path, monkeypatch, [{"m.py": CLEAN}])
    Path(pull.env["GITHUB_EVENT_PATH"]).write_text('{"pull_request": {"head": {"sha": "0"}}}')
    assert run(pull.env) == 2


def test_refuses_a_shallow_checkout_and_says_how_to_fix_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pull = start(tmp_path, monkeypatch, [{"m.py": CLEAN}])
    git(pull.repo, "branch", "merged")
    clone = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth=1", "-b", "merged", pull.repo.as_uri(), str(clone))
    monkeypatch.chdir(clone)
    assert run(pull.env) == 2
    assert "fetch-depth: 2" in capsys.readouterr().out


@pytest.mark.parametrize("event", ["push", "pull_request_target", ""])
def test_other_events_need_explicit_commits(
    event: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pull = start(tmp_path, monkeypatch, [{"m.py": CLEAN}])
    env = {**pull.env, "GITHUB_EVENT_NAME": event}
    assert run(env) == 2
    assert run({**env, "INPUT_BASE": "HEAD^1"}) == 2
    assert run({**env, "INPUT_BASE": "HEAD^1", "INPUT_HEAD": "HEAD"}) == 0


def test_file_names_cannot_send_commands_or_break_the_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pull = start(tmp_path, monkeypatch, [{"m.py": CLEAN, "```": "x", "##[group]a": "x"}])
    assert run(pull.env) == 4
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("::stop-commands::")
    token = lines[0].removeprefix("::stop-commands::")
    assert len(token) >= 32
    assert lines.index("```") < lines.index(f"::{token}::")
    shown = pull.summary.read_text(encoding="utf-8").splitlines()
    assert "    ```" in shown
    assert "```" not in shown


def test_a_long_report_still_fits_in_the_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = "".join(f"def {'é' * 90}{n}(): pass\n" for n in range(6000)) + "y()\n"
    pull = start(tmp_path, monkeypatch, [{"big.py": source}, {"big.py": "y()\n"}])
    env = {**pull.env, "INPUT_BASE": "HEAD^2^", "INPUT_HEAD": "HEAD^2"}
    assert run(env) == 0
    assert pull.summary.stat().st_size < 1024 * 1024
    assert "cut short" in pull.summary.read_text(encoding="utf-8")


def test_action_file_keeps_the_pull_request_out() -> None:
    text = (Path(__file__).resolve().parents[2] / "action.yml").read_text(encoding="utf-8")
    script = text[text.index("steps:") :]
    for line in script.splitlines():
        if "${{" in line:  # values go through the environment, never into a script
            assert line.strip().split(":")[0] in {
                "INPUT_BASE", "INPUT_HEAD", "ACTION_PATH", "ENVIRONMENT", "working-directory",
            }  # fmt: skip
    assert "--no-config" in script
    assert "--locked" in script
    assert " -I " in script
