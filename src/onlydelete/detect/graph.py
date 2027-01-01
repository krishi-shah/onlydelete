"""Decides what is dead by following references from everything that runs."""

from collections import defaultdict
from dataclasses import dataclass, replace

from onlydelete.detect.project import Module, Project, Unit
from onlydelete.engine import delete
from onlydelete.gates import Gates
from onlydelete.models import Candidate, GateResult


@dataclass(frozen=True)
class Finding:
    candidate: Candidate
    result: GateResult


@dataclass(frozen=True)
class Scan:
    passed: list[Finding]
    kept: list[Finding]
    lines_removable: int


def scan_project(project: Project) -> Scan:
    """Find units that nothing reaches, then let the gates veto them.

    Something a gate keeps may itself call other code. So it counts as running from then on, and
    the search starts again until no gate objects.
    """
    gates = Gates(project)
    doubts: dict[Unit, GateResult] = {}
    while True:
        dead = _unreached(project, doubts)
        tops = [u for u in dead if u.module.offered and (u.parent is None or u.parent not in dead)]
        new = {u: doubt for u in tops if (doubt := gates.first_doubt(u, dead))}
        if not new:
            new, lines = _engine_doubts(tops)
        if not new:
            break
        doubts |= new

    groups = _groups(project, tops)
    passed = GateResult("all", "pass", "no reference was found")
    return Scan(
        [Finding(replace(u.candidate, group_id=groups[u]), passed) for u in tops],
        [Finding(u.candidate, doubts[u]) for u in _still_unused(project, doubts, dead)],
        lines,
    )


def _still_unused(project: Project, doubts: dict[Unit, GateResult], dead: set[Unit]) -> list[Unit]:
    """Leave out units that turned out to be used by other code that is kept."""
    users: defaultdict[str, set[Unit | Module]] = defaultdict(set)
    for module in project.modules:
        if not module.is_test:
            for name in module.refs:
                users[name].add(module)
            for unit in module.units:
                if unit not in dead:
                    for name in unit.refs:
                        users[name].add(unit)
    return [u for u in doubts if not users[u.name] - {u}]


def _unreached(project: Project, kept: dict[Unit, GateResult]) -> set[Unit]:
    """Names are matched without types, so one use of `run` keeps every `run` alive."""
    running: set[str] = set()
    waiting: list[Unit] = []
    for module in project.modules:
        if not module.is_test:
            running |= module.refs
            waiting += module.units
    alive: set[Unit] = set()
    while True:
        later = []
        for unit in waiting:  # parents come before their children
            # Python calls methods such as `__init__` itself, so they live as long as their class.
            special = unit.name.startswith("__") and unit.name.endswith("__")
            reached = special or unit.name in running or unit in kept or not unit.module.offered
            if reached and (unit.parent is None or unit.parent in alive):
                alive.add(unit)
                running |= unit.refs
            else:
                later.append(unit)
        if len(later) == len(waiting):
            return set(later)
        waiting = later


def _engine_doubts(tops: list[Unit]) -> tuple[dict[Unit, GateResult], int]:
    """Ask the engine whether it would really do it, and how many lines would go."""
    by_module: defaultdict[Module, list[Unit]] = defaultdict(list)
    for unit in tops:
        by_module[unit.module].append(unit)
    doubts: dict[Unit, GateResult] = {}
    lines = 0
    for module, units in by_module.items():
        result = delete(module.source, [u.candidate for u in units])
        reasons = {refusal.candidate: refusal.reason for refusal in result.refused}
        for unit in units:
            if unit.candidate in reasons:
                doubts[unit] = GateResult("engine", "doubt", reasons[unit.candidate])
        lines += len(module.source.splitlines()) - len(result.source.splitlines())
    return doubts, lines


def _groups(project: Project, tops: list[Unit]) -> dict[Unit, str]:
    """Units that mention each other have to go together, so they share a group."""
    leader = {unit: unit for unit in tops}

    def find(unit: Unit) -> Unit:
        while leader[unit] is not unit:
            unit = leader[unit]
        return unit

    for unit in tops:
        for mention in project.mentions.get(unit.name, []):
            for around in mention.unit.chain() if mention.unit else ():
                if around in leader:
                    leader[find(around)] = find(unit)
    return {unit: find(unit).candidate.id for unit in tops}
