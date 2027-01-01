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
    assert result.exit_code == 2
    assert "Usage" in result.output
    assert "--version" in result.output


def test_version_matches_metadata() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"onlydelete {version('onlydelete')}"


def test_unknown_command_exits_two() -> None:
    result = runner.invoke(app, ["nonsense"])
    assert result.exit_code == 2
    assert "nonsense" in result.output
