"""Turns verifier results into text."""

from collections.abc import Sequence

from onlydelete.verifier import FileReport


def is_clean(reports: Sequence[FileReport]) -> bool:
    return not any(report.problems for report in reports)


def as_text(reports: Sequence[FileReport]) -> str:
    if not reports:
        return "Nothing changed between these commits."
    lines = []
    for report in reports:
        lines.append(printable(report.path))
        lines += [f"  rejected: {problem}" for problem in report.problems]
        lines += [f"  removed {u.kind} {u.qualname} (line {u.start_line})" for u in report.removed]
    if is_clean(reports):
        removed = sum(report.lines_removed for report in reports)
        lines.append(f"Only deletions. Lines removed: {removed}. Added lines: 0")
    else:
        lines.append("This change does more than delete whole units.")
    return "\n".join(lines)


def printable(path: str) -> str:
    """File names come from the repo, so never let them send control codes to the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in path)
