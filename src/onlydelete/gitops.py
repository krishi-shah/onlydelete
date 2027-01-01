"""Read only git access."""

import os
import subprocess
import sys
from collections.abc import Iterator
from functools import cache
from pathlib import Path

from onlydelete.verifier import Change

_ABSENT = "000000"
_SUBMODULE = "160000"


class GitError(Exception):
    """Git could not answer. The message is meant for the user."""


@cache
def _program() -> str:
    """Find git in the full paths of PATH.

    Given just a name, Windows looks in the current folder first. That is the repo being checked,
    which could bring its own git.exe.
    """
    name = "git.exe" if sys.platform == "win32" else "git"
    for folder in map(Path, os.get_exec_path()):
        if folder.is_absolute() and (folder / name).is_file() and os.access(folder / name, os.X_OK):
            return str(folder / name)
    raise GitError("git was not found. Install git and try again.")


def _git(*args: str) -> bytes:
    # Local replacement objects can swap a file for another one, so always ignore them.
    command = [_program(), "--no-replace-objects", *args]
    done = subprocess.run(command, capture_output=True, check=False)
    if done.returncode:
        raise GitError(done.stderr.decode(errors="replace").strip() or "git failed")
    return done.stdout


def resolve_commit(revision: str) -> str:
    try:
        found = _git("rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}")
    except GitError as error:
        raise GitError(f"cannot find the commit {revision!r}: {error}") from error
    return found.decode().strip()


def parents(commit: str) -> list[str]:
    """Return the parents that are present. A shallow clone hides them."""
    return _git("rev-list", "--parents", "--max-count=1", commit).decode().split()[1:]


def changes_between(base: str, head: str) -> Iterator[Change]:
    """Yield every path that differs. A rename shows up as one deletion and one addition."""
    base, head = resolve_commit(base), resolve_commit(head)
    # The repo's own settings must never hide a change, so override every one that could.
    options = ["--no-renames", "--no-abbrev", "--no-relative", "--ignore-submodules=none"]
    raw = _git("diff-tree", "-r", "-z", "--raw", *options, base, head)
    fields = raw.split(b"\0")[:-1]
    for meta, path in zip(fields[::2], fields[1::2], strict=True):
        old_mode, new_mode, old_id, new_id, _ = meta.decode().lstrip(":").split(" ")
        yield Change(
            path.decode(errors="surrogateescape"),
            None if old_mode == _ABSENT else old_mode,
            None if new_mode == _ABSENT else new_mode,
            _blob(old_mode, old_id),
            _blob(new_mode, new_id),
        )


def _blob(mode: str, object_id: str) -> bytes:
    if mode in (_ABSENT, _SUBMODULE):
        return b""
    return _git("cat-file", "blob", object_id)
