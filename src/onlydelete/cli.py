"""Command line entry point: commands and exit codes only."""

import io
import json
import sys
from dataclasses import asdict
from typing import Annotated

import typer

from onlydelete import __version__
from onlydelete.gitops import GitError, changes_between
from onlydelete.verifier import verify_change

EXIT_USAGE = 2
EXIT_REJECTED = 4

app = typer.Typer(no_args_is_help=True, add_completion=False)


def _print_version(requested: bool) -> None:
    if requested:
        typer.echo(f"onlydelete {__version__}")
        raise typer.Exit


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_print_version, is_eager=True, help="Show the version and exit."
        ),
    ] = False,
) -> None:
    """Only Delete removes dead Python code and can never add any."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")


@app.command()
def verify(
    base: Annotated[str, typer.Argument(help="The commit before the cleanup.")],
    head: Annotated[str, typer.Argument(help="The commit after the cleanup.")],
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Check that the change from BASE to HEAD only deletes whole functions, classes or imports.

    This does not check that the deleted code was unused.
    """
    try:
        reports = [verify_change(change) for change in changes_between(base, head)]
    except GitError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(EXIT_USAGE) from error

    ok = not any(report.problems for report in reports)
    lines = sum(report.lines_removed for report in reports)
    if as_json:
        files = [asdict(report) for report in reports]
        typer.echo(json.dumps({"ok": ok, "lines_removed": lines, "files": files}, indent=2))
    else:
        for report in reports:
            typer.echo(_printable(report.path))
            for problem in report.problems:
                typer.echo(f"  rejected: {problem}")
            for unit in report.removed:
                typer.echo(f"  removed {unit.kind} {unit.qualname} (line {unit.start_line})")
        if not reports:
            typer.echo("Nothing changed between these commits.")
        elif ok:
            typer.echo(f"Only deletions. Lines removed: {lines}. Added lines: 0")
        else:
            typer.echo("This change does more than delete whole units.")
    if not ok:
        raise typer.Exit(EXIT_REJECTED)


def _printable(path: str) -> str:
    """File names come from the repo, so never let them send control codes to the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in path)
