"""The search that both checks share. It explains a change as copied lines and whole deletions.

It knows nothing about programming languages. Like the verifier, it must never import the engine.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, TypeVar

SEARCH_LIMIT = 1_000_000
_Move = Literal["copied", "cut", "skipping"]


@dataclass(frozen=True)
class RemovedUnit:
    kind: str
    qualname: str
    start_line: int
    end_line: int


class Piece(Protocol):
    """Something whole that a deletion may take."""

    @property
    def starts(self) -> tuple[int, ...]:
        """Lines where a cut may begin, counted from 0."""

    @property
    def stops(self) -> tuple[int, ...]:
        """Lines where the file may resume after the cut."""

    @property
    def takes_blanks(self) -> bool:
        """Whether blank lines beside it may go with it."""

    @property
    def rewritten(self) -> range:
        """Lines of the new file that replace it, for a shortened import."""


P = TypeVar("P", bound=Piece)


@dataclass(frozen=True)
class _Step:
    """One point of the search: `old` lines read, `new` lines explained, and the last move."""

    old: int
    new: int
    move: _Move


class Rejected(Exception):
    """The change is not a pure deletion. The message says why."""


def explain(
    old: Sequence[bytes],
    new: Sequence[bytes],
    units: Sequence[P],
    blanks: frozenset[int],
    shorten: Callable[[int, int], P | None] | None = None,
) -> list[P]:
    """Find units whose removal turns `old` into `new`, or reject.

    Every old line is either copied exactly or skipped. Only whole units may be skipped, and blank
    lines that touch one: after "cut" they may follow, and "skipping" has to end in a cut.
    With `shorten`, an import that starts at one old line and one new line may also have lost names.
    """
    begins: dict[int, list[P]] = {}
    for unit in units:
        for start in unit.starts:
            begins.setdefault(start, []).append(unit)

    surplus = len(old) - len(new)
    origin: dict[_Step, tuple[_Step, P | None]] = {}
    waiting: list[list[_Step]] = [[] for _ in range(len(old) + 1)]
    first = _Step(0, 0, "copied")
    waiting[0].append(first)
    furthest = 0

    def reach(step: _Step, source: _Step, unit: P | None) -> None:
        if step.old - step.new <= surplus and step not in origin:
            origin[step] = (source, unit)
            waiting[step.old].append(step)
            if len(origin) > SEARCH_LIMIT:
                raise Rejected("the file repeats itself too much to check")

    for i, line in enumerate(old):
        for step in waiting[i]:
            j = step.new
            furthest = max(furthest, j)
            if step.move != "skipping" and j < len(new) and line == new[j]:
                reach(_Step(i + 1, j + 1, "copied"), step, None)
            if i in blanks:
                move: _Move = "cut" if step.move == "cut" else "skipping"
                reach(_Step(i + 1, j, move), step, None)
            for unit in begins.get(i, ()):
                if unit.takes_blanks or step.move != "skipping":
                    for stop in unit.stops:
                        move_after: _Move = "cut" if unit.takes_blanks else "copied"
                        reach(_Step(stop, j, move_after), step, unit)
            if step.move != "skipping" and shorten and (found := shorten(i, j)):
                reach(_Step(found.stops[0], found.rewritten.stop, "copied"), step, found)

    ends = [s for s in waiting[len(old)] if s.new == len(new) and s.move != "skipping"]
    if not ends:
        furthest = max([furthest, *(s.new for s in waiting[len(old)])])
        place = min(furthest + 1, max(len(new), 1))
        raise Rejected(f"something changed that is not a whole deletion, at or before line {place}")
    cuts, step = [], ends[0]
    while step != first:
        step, cut = origin[step]
        if cut is not None:
            cuts.append(cut)
    return cuts[::-1]
