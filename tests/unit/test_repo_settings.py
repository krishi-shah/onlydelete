import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_git_never_rewrites_fixture_line_endings() -> None:
    result = subprocess.run(
        ["git", "check-attr", "text", "--", "tests/fixtures/crlf/module.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip().endswith("text: unset")
