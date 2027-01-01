"""Command line entry point: commands and exit codes only."""

import io
import json
import sys
from dataclasses import asdict
from typing import Annotated

import typer

from onlydelete import __version__
from onlydelete.gitops import GitError, changes_between
from onlydelete.report import as_text, is_clean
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
    """Only Delete proves that a cleanup of Python code only deletes."""
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")


@app.command()
def verify(
    base: Annotated[str, typer.Argument(help="The commit before the cleanup.")],
    head: Annotated[str, typer.Argument(help="The commit after the cleanup.")],
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Check that the change from BASE to HEAD only deletes whole files, functions, classes, imports
    or constants.

    This does not check that the deleted code was unused.
    """
    try:
        reports = [verify_change(change) for change in changes_between(base, head)]
    except GitError as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(EXIT_USAGE) from error

    if as_json:
        lines = sum(report.lines_removed for report in reports)
        files = [asdict(report) for report in reports]
        payload = {"ok": is_clean(reports), "lines_removed": lines, "files": files}
        typer.echo(json.dumps(payload, indent=2))
    else:
        typer.echo(as_text(reports))
    if not is_clean(reports):
        raise typer.Exit(EXIT_REJECTED)
