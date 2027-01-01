"""Shared data types. The engine and the verifier may share these and nothing else."""

from dataclasses import dataclass
from typing import Literal

Kind = Literal[
    "function", "class", "method", "import", "package", "duplicate", "type", "constant"
]  # fmt: skip


@dataclass(frozen=True)
class Candidate:
    """One thing that may be deleted.

    Lines start at 1 and include decorators. For an import, `qualname` is the name it binds and
    the lines are those of that one name.
    """

    id: str
    kind: Kind
    path: str
    qualname: str
    start_line: int
    end_line: int
    file_sha256: str
    group_id: str | None = None


@dataclass(frozen=True)
class GateResult:
    gate: str
    status: Literal["pass", "doubt", "fail", "skipped"]
    detail: str
