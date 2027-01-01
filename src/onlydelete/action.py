"""Entry point of the GitHub Action. See action.yml."""

import json
import os
import secrets
import sys
from collections.abc import Mapping
from pathlib import Path

from onlydelete.gitops import GitError, changes_between, parents, resolve_commit
from onlydelete.report import as_text, is_clean
from onlydelete.verifier import verify_change

_SUMMARY_LIMIT = 900_000  # bytes, because GitHub drops a summary above 1 MiB


class SetupError(Exception):
    """The workflow is not set up in a way that can be checked. The message says how to fix it."""


def run(env: Mapping[str, str]) -> int:
    try:
        base, head = _commits(env)
        reports = [verify_change(change) for change in changes_between(base, head)]
    except (SetupError, GitError) as error:
        _show(str(error), env)
        print("::error::Only Delete could not check this change. The log says why.")
        return 2
    _show(as_text(reports), env)
    if is_clean(reports):
        return 0
    print("::error::This change does more than delete whole units. The log lists the files.")
    return 4


def _commits(env: Mapping[str, str]) -> tuple[str, str]:
    """Find the two commits that show everything the pull request would change.

    For a pull request, GitHub checks out a test merge. Its first parent is the target branch, so
    the difference to that parent is the whole effect. Any other checkout is refused, because the
    first parent of a normal commit would hide all earlier commits.
    """
    base, head = env.get("INPUT_BASE", ""), env.get("INPUT_HEAD", "")
    if base and head:
        return base, head
    if base or head:
        raise SetupError("Set both base and head, or neither.")
    if env.get("GITHUB_EVENT_NAME") != "pull_request":
        raise SetupError("Set base and head. They are only found for the pull_request event.")
    merge = resolve_commit("HEAD")
    if merge != env.get("GITHUB_SHA"):
        raise SetupError("Use actions/checkout without a ref, so that it gets the test merge.")
    found = parents(merge)
    if not found:
        raise SetupError("The history is missing. Add `fetch-depth: 2` to actions/checkout.")
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    if len(found) != 2 or found[1] != event["pull_request"]["head"]["sha"]:
        raise SetupError("The checkout is not the test merge of this pull request.")
    return found[0], merge


def _show(text: str, env: Mapping[str, str]) -> None:
    # File names come from the pull request. Without this, one could be read as a command.
    token = secrets.token_hex(16)
    print(f"::stop-commands::{token}\n{text}\n::{token}::")
    if summary := env.get("GITHUB_STEP_SUMMARY"):
        # Indented lines are always plain text in Markdown, while a fence could be closed early.
        block = "\n".join(f"    {line}" for line in text.splitlines()).encode(errors="replace")
        note = (
            "\n\nThis list was cut short. The log has all of it."
            if len(block) > _SUMMARY_LIMIT
            else ""
        )
        shown = block[:_SUMMARY_LIMIT].decode(errors="ignore") + note
        with Path(summary).open("a", encoding="utf-8") as file:
            file.write(f"### Only Delete\n\n{shown}\n\n")


if __name__ == "__main__":
    sys.exit(run(os.environ))
