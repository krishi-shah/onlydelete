from importlib.metadata import version

from typer.testing import CliRunner

from onlydelete.cli import app

runner = CliRunner()


def test_help_exits_zero() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Only Delete" in result.output


def test_no_arguments_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "Usage" in result.output
    assert "Traceback" not in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_version_matches_metadata() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert version("onlydelete") in result.output


def test_unknown_command_exits_two() -> None:
    result = runner.invoke(app, ["nonsense"])
    assert result.exit_code == 2
