"""Plans a cleanup of the whole project in memory, and then writes it."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from onlydelete.config import Config
from onlydelete.detect.constants import unused_constants
from onlydelete.detect.files import Files, may_be_cleaned
from onlydelete.detect.graph import scan_project
from onlydelete.detect.imports import unused_imports
from onlydelete.detect.languages import UNKNOWN
from onlydelete.detect.other import Index, clean_others
from onlydelete.detect.project import read_project
from onlydelete.engine import delete
from onlydelete.models import Candidate, Kind
from onlydelete.verifier import verify_file


class CleanError(Exception):
    """The cleanup cannot go on. The message is meant for the user."""


@dataclass(frozen=True, order=True)
class Item:
    """One thing that went, or that stays for a reason. Lines count in the original file."""

    path: str
    line: int
    kind: Kind
    name: str
    reason: str = ""


@dataclass
class Plan:
    before: dict[str, bytes]
    after: dict[str, bytes]
    deleted: list[Item] = field(default_factory=list)
    kept: list[Item] = field(default_factory=list)
    not_read: dict[str, int] = field(default_factory=dict)

    @property
    def changed(self) -> list[str]:
        return [path for path, data in self.after.items() if data != self.before[path]]

    @property
    def lines_removed(self) -> int:
        """An import that only got shorter does not count."""
        return sum(
            len(self.before[path].splitlines()) - len(self.after[path].splitlines())
            for path in self.changed
        )


class _Work:
    """The files as they are after the rounds so far, and the original number of each line."""

    def __init__(self, files: Files) -> None:
        self.files = files
        self.plan = Plan(files.contents, dict(files.contents))
        self.index = Index()
        self._numbers: dict[str, list[int]] = {}

    def line(self, path: str, line: int) -> int:
        return self._lines(path)[line - 1]

    def _lines(self, path: str) -> list[int]:
        if path not in self._numbers:
            self._numbers[path] = list(range(1, self.plan.before[path].count(b"\n") + 2))
        return self._numbers[path]

    def replace(self, path: str, data: bytes, cut: Iterable[int]) -> None:
        gone = set(cut)
        self._numbers[path] = [n for i, n in enumerate(self._lines(path), 1) if i not in gone]
        self.plan.after[path] = data

    def current(self) -> Files:
        return replace(self.files, contents=self.plan.after)


def plan_cleanup(files: Files, config: Config) -> Plan:
    """Removing one thing can leave another one unused, so repeat until nothing is left."""
    work = _Work(files)
    while True:
        kept: list[Item] = []
        found = _python_round(work, config, kept)
        found += _other_round(work, config, kept)
        if not found:
            break
        work.plan.deleted += found
    work.plan.deleted.sort()
    work.plan.kept = sorted(kept)
    unknown = Counter(
        suffix
        for path, data in files.contents.items()
        if (suffix := PurePosixPath(path).suffix.lower()) in UNKNOWN
        and path in files.editable
        and may_be_cleaned(path, data, config)
    )
    work.plan.not_read = dict(unknown.most_common())
    return work.plan


def _python_round(work: _Work, config: Config, kept: list[Item]) -> list[Item]:
    files = work.current()
    if not any(path.endswith(".py") for path in files.contents):
        return []
    project = read_project(files, config)
    scan = scan_project(project)
    by_path: dict[str, list[Candidate]] = {}
    constants, in_doubt = unused_constants(project, files)
    found = [*(f.candidate for f in scan.passed), *unused_imports(project, files), *constants]
    for candidate in found:
        by_path.setdefault(candidate.path, []).append(candidate)
    results = {path: delete(files.contents[path], chosen) for path, chosen in by_path.items()}
    for path, result in results.items():
        # The engine made this change. The verifier shares no code with it and has to agree.
        if verify_file(path, files.contents[path], result.source, result.deleted).problems:
            work.files = replace(work.files, editable=work.files.editable - {path})
            return _python_round(work, config, kept)
    deleted = []
    for path, result in results.items():
        deleted += [
            Item(path, work.line(path, c.start_line), c.kind, c.qualname) for c in result.deleted
        ]
    for c, reason in (*((f.candidate, f.result.detail) for f in scan.kept), *in_doubt):
        kept.append(Item(c.path, work.line(c.path, c.start_line), c.kind, c.qualname, reason))
    for path, result in results.items():
        if result.deleted:
            work.replace(path, result.source, result.cut)
    return deleted


def _other_round(work: _Work, config: Config, kept: list[Item]) -> list[Item]:
    result = clean_others(work.current(), config, work.index)
    kept += [Item(k.path, work.line(k.path, k.line), k.kind, k.name, k.reason) for k in result.kept]
    deleted = [Item(r.path, work.line(r.path, r.line), r.kind, r.name) for r in result.removed]
    for path, edit in result.edits.items():
        work.replace(path, edit.data, edit.cut)
    return deleted


def write(plan: Plan, root: Path) -> None:
    """Look at every file once more first, so that nothing newer is overwritten."""
    for path in plan.changed:
        if (root / path).is_symlink() or (root / path).read_bytes() != plan.before[path]:
            raise CleanError(f"{path} changed while this ran, so nothing was deleted. Try again.")
    for path in plan.changed:
        try:
            (root / path).write_bytes(plan.after[path])
        except OSError as error:
            raise CleanError(
                f"could not write {path}: {error}. Some files may be done already. "
                f"Undo them with: git restore :/"
            ) from error
