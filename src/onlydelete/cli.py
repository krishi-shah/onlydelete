"""Command line entry point: commands and exit codes only."""

from typing import Annotated

import typer

from onlydelete import __version__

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
