"""Turns verifier results into text."""

from collections.abc import Sequence

from onlydelete.verifier import FileReport, RemovedUnit


def is_clean(reports: Sequence[FileReport]) -> bool:
    return not any(report.problems for report in reports)


def as_text(reports: Sequence[FileReport]) -> str:
    if not reports:
        return "Nothing changed between these commits."
    lines = []
    for report in reports:
        lines.append(printable(report.path))
        lines += [f"  rejected: {printable(problem)}" for problem in report.problems]
        lines += [f"  {_as_line(unit)}" for unit in report.removed]
    if is_clean(reports):
        removed = sum(report.lines_removed for report in reports)
        lines.append(f"Only deletions. Lines removed: {removed}. Added lines: 0")
    else:
        lines.append("This change does more than delete whole units.")
    return "\n".join(lines)


def _as_line(unit: RemovedUnit) -> str:
    if unit.kind == "file":
        return f"removed the whole file ({unit.end_line} lines)"
    return f"removed {unit.kind} {unit.qualname} (line {unit.start_line})"


def printable(path: str) -> str:
    """File names come from the repo, so never let them send control codes to the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in path)
