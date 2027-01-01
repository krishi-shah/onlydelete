"""What people get when they install this, and whether the README works outside GitHub."""

import re
import tomllib
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text(encoding="utf-8")
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def test_parsers_have_the_version_that_these_tests_use() -> None:
    """With a newer parser `clean` could misread code, and nobody would have tested that."""
    parsers = [d for d in PROJECT["dependencies"] if d.startswith("tree-sitter")]
    assert len(parsers) == 16
    for name, _, wanted in (parser.partition("==") for parser in parsers):
        assert version(name) == wanted


def test_links_in_the_readme_work_outside_github() -> None:
    links = re.findall(r"\]\(([^)]+)\)", README) + re.findall(r'(?:src|href)="([^"]+)"', README)
    assert len(links) > 10
    assert [link for link in links if not link.startswith("https://")] == []


def test_links_to_our_own_files_lead_somewhere() -> None:
    own = r"krishi-shah/onlydelete/(?:blob/)?main/([\w./]+)"
    paths = re.findall(own, README)
    assert len(paths) >= 5
    assert [path for path in paths if not (ROOT / path).is_file()] == []


def test_the_action_in_the_readme_is_this_version() -> None:
    workflow = (ROOT / ".github/workflows/only-delete.yml").read_text(encoding="utf-8")
    for text in (README, workflow):
        assert re.findall(r"krishi-shah/onlydelete@(\S+)", text) == [f"v{PROJECT['version']}"]
