"""Loads the settings from pyproject.toml, or from onlydelete.toml for other projects."""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ConfigError(Exception):
    """The settings cannot be used. The message is meant for the user."""


@dataclass(frozen=True)
class Config:
    app: bool = False
    has_build_backend: bool = False
    exclude: tuple[str, ...] = ()
    keep: tuple[str, ...] = ()
    entry_points: frozenset[str] = frozenset()

    @property
    def is_library(self) -> bool:
        return self.has_build_backend and not self.app


_TYPES: dict[str, type] = {
    "app": bool,
    "exclude": list,
    "keep": list,
}


def load_config(root: Path) -> Config:
    data = _read(root / "pyproject.toml")
    own = _read(root / "onlydelete.toml")
    settings = {**_table(data, "tool", "onlydelete"), **own}
    for key, value in settings.items():
        if key not in _TYPES:
            raise ConfigError(
                f"unknown Only Delete setting {key!r}. Known are: {', '.join(_TYPES)}"
            )
        wrong_item = isinstance(value, list) and not all(isinstance(v, str) for v in value)
        if type(value) is not _TYPES[key] or wrong_item:
            raise ConfigError(f"the Only Delete setting {key!r} has the wrong type")
    return Config(
        app=settings.get("app", False),
        has_build_backend="build-backend" in _table(data, "build-system"),
        exclude=tuple(settings.get("exclude", ())),
        keep=tuple(settings.get("keep", ())),
        entry_points=frozenset(_entry_points(data)),
    )


def _read(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as error:
        raise ConfigError(f"cannot read {path.name}: {error}") from error


def _table(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    for key in keys:
        value = data.get(key)
        data = value if isinstance(value, dict) else {}
    return data


def _entry_points(data: dict[str, Any]) -> set[str]:
    """Collect the last name of targets such as `package.module:function`."""
    found: set[str] = set()
    pending: list[Any] = [
        _table(data, "project", "scripts"),
        _table(data, "project", "gui-scripts"),
        _table(data, "project", "entry-points"),
        _table(data, "tool", "poetry", "scripts"),
        _table(data, "tool", "poetry", "plugins"),
    ]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, str):
            found.update(item.partition(":")[2].split("[")[0].strip().split("."))
    return found - {""}
