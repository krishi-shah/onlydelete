"""Command line entry point: commands and exit codes only."""

import io
import json
import sys
from collections.abc import Iterable
from dataclasses import asdict
from typing import Annotated

import typer

from onlydelete import __version__
from onlydelete.gitops import (
    GitError,
    Start,
    changes_between,
    find_start,
    resolve_commit,
    uncommitted_changes,
)
from onlydelete.report import as_text, is_clean, printable
from onlydelete.verifier import Change, verify_change

EXIT_USAGE = 2
EXIT_REJECTED = 4

app = typer.Typer(add_completion=False)


def _print_version(requested: bool) -> None:
    if requested:
        typer.echo(f"onlydelete {__version__}")
        raise typer.Exit


@app.command()
def main(
    commits: Annotated[
        list[str] | None,
        typer.Argument(
            metavar="BRANCH | BASE HEAD",
            help="A branch to check, or two commits to compare.",
            show_default=False,
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_print_version, is_eager=True, help="Show the version and exit."
        ),
    ] = False,
) -> None:
    """Only Delete proves that a cleanup of Python code only deletes.

    Without arguments it checks your current work, committed or not.

    It does not check that the deleted code was unused.
    """
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    names = commits or []
    if names[:1] == ["verify"]:  # the command had this name before version 0.3
        names = names[1:]
    try:
        compared, changes = _find_changes(names)
        reports = [verify_change(change) for change in changes]
    except GitError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(EXIT_USAGE) from error

    if as_json:
        lines = sum(report.lines_removed for report in reports)
        files = [asdict(report) for report in reports]
        added = sum(report.lines_added for report in reports)
        payload = {
            "ok": is_clean(reports),
            "lines_removed": lines,
            "lines_added": added,
            "files": files,
        }
        typer.echo(json.dumps(payload, indent=2))
    else:
        typer.echo(compared + as_text(reports))
    if not is_clean(reports):
        raise typer.Exit(EXIT_REJECTED)


def _find_changes(names: list[str]) -> tuple[str, Iterable[Change]]:
    """Return a line that says what is compared, and the changes."""
    if len(names) > 2:
        raise GitError("that is too many names. Use: onlydelete BASE HEAD")
    if len(names) == 2:
        return "", changes_between(*names)
    start = find_start(names[0] if names else "HEAD")
    if not names:
        base = start.commit if start else "HEAD"
        return _compared(start) if start else "", uncommitted_changes(base)
    if start is None or start.commit == resolve_commit(names[0]):
        raise GitError(
            f"{names[0]} is already part of the main branch, so there is nothing to check. "
            f"To check one commit, use: onlydelete {names[0]}~1 {names[0]}"
        )
    return _compared(start), changes_between(start.commit, names[0])


def _compared(start: Start) -> str:
    return f"Compared with {printable(start.branch)} at {start.commit[:7]}\n"
