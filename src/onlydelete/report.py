"""Turns verifier results into text."""

from collections.abc import Sequence

from onlydelete.verifier import FileReport, RemovedUnit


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


def printable(path: str) -> str:
    """File names come from the repo, so never let them send control codes to the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in path)
