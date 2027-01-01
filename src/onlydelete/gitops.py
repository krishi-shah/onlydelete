"""Read only git access."""

import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from onlydelete.verifier import Change

_ABSENT = "000000"
_SUBMODULE = "160000"
_NAME_BOTH = "Name both commits: onlydelete BASE HEAD"
_NO_ENV: Mapping[str, str] = {}
_STORE = ("index", "objects")


class GitError(Exception):
    """Git could not answer. The message is meant for the user."""


@dataclass(frozen=True)
class Start:
    """The commit where some work began, and the branch that it was found with."""

    commit: str
    branch: str


@cache
def _program() -> str:
    """Find git in the full paths of PATH.

    Given just a name, Windows looks in the current folder first. That is the repo being checked,
    which could bring its own git.exe.
    """
    name = "git.exe" if sys.platform == "win32" else "git"
    for folder in map(Path, os.get_exec_path()):
        program = folder / name
        # Unlike Path.is_file, this does not fail on a folder that may not be read.
        if folder.is_absolute() and os.path.isfile(program) and os.access(program, os.X_OK):
            return str(program)
    raise GitError("git was not found. Install git and try again.")


def _git(*args: str, env: Mapping[str, str] = _NO_ENV) -> bytes:
    return _run(*args, env=env)[0]


def _run(*args: str, env: Mapping[str, str] = _NO_ENV) -> tuple[bytes, str]:
    """Return the output and the warnings.

    Local replacement objects can swap a file for another one, so they are ignored. A folder in a
    repo can look like a bare repo with settings that start programs, so git must not use it.
    """
    options = ["--no-replace-objects", "-c", "safe.bareRepository=explicit"]
    command = [_program(), *options, "-c", "core.warnAmbiguousRefs=true", *args]
    english = {**os.environ, **env, "LC_ALL": "C"}
    done = subprocess.run(command, capture_output=True, check=False, env=english)
    messages = done.stderr.decode(errors="replace").strip()
    if done.returncode:
        raise GitError(messages or "git failed")
    return done.stdout, messages


def resolve_commit(revision: str) -> str:
    try:
        found, warnings = _run(
            "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"
        )
    except GitError as error:
        if "Needed a single revision" in str(error):
            raise GitError(f"there is no branch or commit named {revision!r}") from error
        raise GitError(f"cannot read {revision!r}: {error}") from error
    if "is ambiguous" in warnings:  # git would silently prefer a tag over a branch
        raise GitError(
            f"{revision!r} can mean more than one commit. Use the full commit hash, or a full name "
            f"such as refs/heads/main."
        )
    return found.decode().strip()


def parents(commit: str) -> list[str]:
    """Return the parents that are present. A shallow clone hides them."""
    return _git("rev-list", "--parents", "--max-count=1", commit, "--").decode().split()[1:]


def changes_between(base: str, head: str) -> Iterator[Change]:
    """Yield every path that differs. A rename shows up as one deletion and one addition."""
    yield from _changes(resolve_commit(base), resolve_commit(head))


def uncommitted_changes(base: str) -> list[Change]:
    """Compare a commit with the files on disk, including new ones that git does not ignore.

    Git can only compare what it has stored. So that the repo stays as it is, this stores the files
    in a temporary folder and uses a copy of the index.
    """
    base = resolve_commit(base)
    index, objects = (Path(_git("rev-parse", "--git-path", p).decode()[:-1]) for p in _STORE)
    with tempfile.TemporaryDirectory(prefix="onlydelete") as folder:
        if index.exists():
            copy = shutil.copyfile(index, Path(folder, "index"))
            # Git skips files whose size and time look the same as in the index, unless the index
            # is older than they are. A very old index makes it compare the content of every file.
            os.utime(copy, (1, 1))
        Path(folder, "objects").mkdir()
        real = objects.resolve().as_posix().replace("\\", "\\\\").replace('"', '\\"')
        others = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
        env = {
            "GIT_INDEX_FILE": str(Path(folder, "index")),
            "GIT_OBJECT_DIRECTORY": str(Path(folder, "objects")),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.pathsep.join(
                [f'"{real}"', *filter(None, [others])]
            ),
        }
        quiet = ["core.fsmonitor=false", "core.safecrlf=false", "core.hooksPath=/dev/null"]
        _git(*(part for setting in quiet for part in ("-c", setting)), "add", "--all", env=env)
        tree = _git("write-tree", env=env).decode().strip()
        return list(_changes(base, tree, env))


def find_start(revision: str) -> Start | None:
    """Find where a branch left the main branch. None if there is no other branch to compare with.

    The main branch may exist here and on the remote, and either can be out of date. Git then finds
    the newest commit that the work shares with any of them.
    """
    commit = resolve_commit(revision)
    own = _git("rev-parse", "--symbolic-full-name", "--end-of-options", revision).decode().strip()
    if own.startswith("--end-of-options"):
        own = own.split("\n", 1)[-1]
    name = _main_branch()
    refs = [ref for ref in _existing(name) if ref != own]
    if not refs:
        return None
    try:
        found = _git("merge-base", commit, *refs).decode().strip()
    except GitError as error:
        raise GitError(f"{revision} shares no history with {name}. {_NAME_BOTH}") from error
    return Start(found, name)


def _main_branch() -> str:
    try:
        target = _git("symbolic-ref", "refs/remotes/origin/HEAD").decode().strip()
        names = [target.removeprefix("refs/remotes/origin/")]
    except GitError:  # not a clone
        names = []
    for name in [*names, "main", "master"]:
        if _existing(name):
            return name
    raise GitError(f"cannot tell which branch is the main one. {_NAME_BOTH}")


def _existing(name: str) -> list[str]:
    """Full names, so that a tag can never be mistaken for the branch."""
    refs = [f"refs/heads/{name}", f"refs/remotes/origin/{name}"]
    return _git("for-each-ref", "--format=%(refname)", *refs).decode().split()


def _changes(base: str, head: str, env: Mapping[str, str] = _NO_ENV) -> Iterator[Change]:
    # The repo's own settings must never hide a change, so override every one that could.
    options = ["--no-renames", "--no-abbrev", "--no-relative", "--ignore-submodules=none"]
    raw = _git("diff-tree", "-r", "-z", "--raw", *options, base, head, "--", env=env)
    fields = raw.split(b"\0")[:-1]
    for meta, path in zip(fields[::2], fields[1::2], strict=True):
        old_mode, new_mode, old_id, new_id, _ = meta.decode().lstrip(":").split(" ")
        yield Change(
            path.decode(errors="surrogateescape"),
            None if old_mode == _ABSENT else old_mode,
            None if new_mode == _ABSENT else new_mode,
            _blob(old_mode, old_id, env),
            _blob(new_mode, new_id, env),
        )


def project_files(folder: str) -> tuple[Path, str, dict[str, bool]]:
    """Return the repo's root, the folder inside it, and every file that git does not ignore.

    The value of a file says whether git can bring it back after a change. That is not so for new
    files, and not for files that git was told to treat as unchanged.
    """
    root = _git("-C", folder, "rev-parse", "--show-toplevel").decode().rstrip("\r\n")
    inside = _git("-C", folder, "rev-parse", "--show-prefix").decode().rstrip("\r\n")
    files = {}
    for new, option in ((True, "--others"), (False, "--cached")):
        listed = _git("-C", root, "ls-files", "-z", "-v", option, "--exclude-standard")
        for entry in listed.split(b"\0")[:-1]:
            files[entry[2:].decode(errors="surrogateescape")] = not new and entry[:1] == b"H"
    return Path(root), inside, files


def has_uncommitted_changes(root: Path) -> bool:
    """New files do not count, because a cleanup never touches them."""
    options = ["--porcelain", "-z", "--untracked-files=no", "--ignore-submodules=all"]
    return bool(_git("-c", "core.fsmonitor=false", "-C", str(root), "status", *options))


def _blob(mode: str, object_id: str, env: Mapping[str, str]) -> bytes:
    if mode in (_ABSENT, _SUBMODULE):
        return b""
    return _git("cat-file", "blob", object_id, env=env)
