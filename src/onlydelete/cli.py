"""Command line entry point: commands and exit codes only."""

import io
import json
import sys
from collections.abc import Iterable
from dataclasses import asdict, replace
from typing import Annotated

import typer
from typer.core import TyperGroup

from onlydelete import __version__
from onlydelete.clean import CleanError, plan_cleanup, write
from onlydelete.config import ConfigError, load_config
from onlydelete.detect.files import load_files
from onlydelete.gitops import (
    GitError,
    Start,
    changes_between,
    find_start,
    has_uncommitted_changes,
    project_files,
    resolve_commit,
    uncommitted_changes,
)
from onlydelete.report import as_text, cleanup_as_text, is_clean, printable
from onlydelete.verifier import Change, verify_change

EXIT_USAGE = 2
EXIT_REJECTED = 4


class _Commands(TyperGroup):
    """`onlydelete` alone, or with names that are not a command, means `onlydelete check`."""

    def parse_args(self, ctx: typer.Context, args: list[str]) -> list[str]:  # type: ignore[override]
        if args[:1] == ["verify"]:  # the command had this name before version 0.3
            args = ["check", *args[1:]]
        elif args[:1] not in (["--help"], ["--version"], *([name] for name in self.commands)):
            args = ["check", *args]
        return super().parse_args(ctx, args)


app = typer.Typer(add_completion=False, cls=_Commands)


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
    """Only Delete removes unused code, and proves that a cleanup only deletes.

    onlydelete clean       deletes the unused code in this folder

    onlydelete             checks your current work, committed or not

    onlydelete BRANCH      checks another branch

    onlydelete BASE HEAD   checks everything between two commits

    Add --json to any of these for a result that scripts can read.
    """
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")


def _say(message: str) -> None:
    """Tell a person who waits at a terminal what is going on. Scripts never see it."""
    if sys.stderr.isatty():
        typer.echo(message, err=True)


@app.command()
def clean(
    folder: Annotated[str, typer.Argument(help="Only delete code inside this folder.")] = ".",
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show what would go, and change nothing.")
    ] = False,
    is_app: Annotated[
        bool, typer.Option("--app", help="No other project uses this code, so clean public names.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Delete the code that nothing in the project uses.

    All your work has to be committed first, so that you can undo everything with one command.
    """
    try:
        root, inside, names = project_files(folder)
        config = load_config(root)
        config = replace(config, app=config.app or is_app)
        if not dry_run and has_uncommitted_changes(root):
            raise CleanError(
                "you have changes that are not committed. Commit them first, so that you can undo "
                "the cleanup. To only look, use: onlydelete clean --dry-run"
            )
        editable = [n for n, safe in names.items() if safe and n.startswith(inside)]
        _say(f"Looking for unused code in {len(names)} files. Large projects can take a minute.")
        files = load_files(root, names, editable)
        plan = plan_cleanup(files, config)
        if not dry_run:
            write(plan, root)
    except (GitError, ConfigError, CleanError) as error:
        typer.echo(f"Error: {error}", err=True)
        raise typer.Exit(EXIT_USAGE) from error
    if as_json:
        payload = {
            "dry_run": dry_run,
            "lines_removed": plan.lines_removed,
            "deleted": [asdict(item) for item in plan.deleted],
            "kept": [asdict(item) for item in plan.kept],
            "not_read": plan.not_read,
            "unsearched": files.unsearched,
        }
        typer.echo(json.dumps(payload, indent=2))
    else:
        typer.echo(cleanup_as_text(plan, files.unsearched, dry_run))


@app.command()
def check(
    commits: Annotated[
        list[str] | None,
        typer.Argument(
            metavar="BRANCH | BASE HEAD",
            help="A branch to check, or two commits to compare.",
            show_default=False,
        ),
    ] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Prove that a cleanup only deletes. You can leave out the word check.

    Without arguments it checks your current work, committed or not.

    It does not check that the deleted code was unused.
    """
    try:
        compared, changes = _find_changes(commits or [])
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
