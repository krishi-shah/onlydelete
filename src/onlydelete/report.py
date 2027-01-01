"""Turns verifier results into text."""

from collections.abc import Sequence
from typing import TYPE_CHECKING

from onlydelete.explain import RemovedUnit
from onlydelete.verifier import FileReport

if TYPE_CHECKING:  # the GitHub Action does not need the parsers that this would load
    from onlydelete.clean import Item, Plan


def is_clean(reports: Sequence[FileReport]) -> bool:
    return not any(report.problems for report in reports)


def as_text(reports: Sequence[FileReport]) -> str:
    if not reports:
        return "Nothing changed."
    lines = []
    for report in reports:
        lines.append(printable(report.path))
        lines += [f"  rejected: {printable(problem)}" for problem in report.problems]
        lines += [f"  {_as_line(unit)}" for unit in report.removed]
    if is_clean(reports):
        removed = sum(report.lines_removed for report in reports)
        added = sum(report.lines_added for report in reports)
        note = " (shortened imports)" if added else ""
        lines.append(f"Only deletions. Lines removed: {removed}. Added lines: {added}{note}")
    else:
        lines.append(f"Not only deletions. {_left_to_read(reports)}")
    return "\n".join(lines)


def _left_to_read(reports: Sequence[FileReport]) -> str:
    bad = sum(bool(report.problems) for report in reports)
    if len(reports) == 1:
        return "This file needs a closer look."
    return f"{bad} of {len(reports)} files {'needs' if bad == 1 else 'need'} a closer look."


def _as_line(unit: RemovedUnit) -> str:
    if unit.kind == "file":
        return "removed the whole file" + (f" ({unit.end_line} lines)" if unit.end_line else "")
    return f"removed {unit.kind} {unit.qualname} (line {unit.start_line})"


def cleanup_as_text(plan: "Plan", unsearched: Sequence[str], dry_run: bool) -> str:
    lines = []
    for path in dict.fromkeys(item.path for item in plan.deleted):
        lines.append(printable(path))
        lines += [f"  {_as_deleted(i, dry_run)}" for i in plan.deleted if i.path == path]
    if plan.deleted:
        count, files = len(plan.deleted), len(plan.changed)
        lines.append(
            f"{'Would delete' if dry_run else 'Deleted'} {count} unused {_many('thing', count)} "
            f"in {files} {_many('file', files)}. Lines removed: {plan.lines_removed}"
        )
    else:
        lines.append("Found nothing that is safe to delete.")
    if plan.kept:
        note = f"Kept {len(plan.kept)} more that may be unused, because something could still"
        lines.append(f"{note} use them. See why with: onlydelete clean --dry-run --json")
    if plan.not_read:
        shown = ", ".join(f"{count} {suffix}" for suffix, count in plan.not_read.items())
        lines.append(f"Not cleaned, because these languages are not supported yet: {shown}")
    lines += [f"Warning: could not read {printable(path)}" for path in unsearched]
    if plan.deleted and not dry_run:
        lines.append("Run your tests now. To undo everything: git restore :/")
    return "\n".join(lines)


def _as_deleted(item: "Item", dry_run: bool) -> str:
    verb = "would delete" if dry_run else "deleted"
    return f"{verb} {item.kind} {printable(item.name)} (line {item.line})"


def _many(word: str, count: int) -> str:
    return word if count == 1 else f"{word}s"


def printable(path: str) -> str:
    """File names come from the repo, so never let them send control codes to the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in path)
