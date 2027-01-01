"""Finds Python constants whose name is written nowhere else in the project."""

import fnmatch
import re
from collections import Counter

from onlydelete.detect.files import ON_PURPOSE, Files, with_comments_above
from onlydelete.detect.project import WORD, Module, Project, words_in
from onlydelete.engine import candidates_in
from onlydelete.gates import is_started_by_itself
from onlydelete.models import Candidate

# Other names may be part of what a framework expects, such as `app_name` in Django.
_LOOKS_LIKE_A_CONSTANT = re.compile(r"_\w+|[A-Z][A-Z0-9_]*")
# Frameworks read every name in files like these.
_SETTINGS = re.compile(r"setting|config|conf$|default|option|preference|formats$", re.IGNORECASE)
# Ansible, Home Assistant and Hatch look for these.
_READ_BY_TOOLS = {"DOCUMENTATION", "EXAMPLES", "RETURN", "ANSIBLE_METADATA", "VERSION",
                  "PARALLEL_UPDATES"}  # fmt: skip
_FOR_A_TOOL = re.compile(rb"#.*\b(noqa|pylint|pyright|mypy|type:|ruff|fmt:|nosec|yapf)")
_PROSE = (".md", ".rst", ".txt")


def unused_constants(
    project: Project, files: Files
) -> tuple[list[Candidate], list[tuple[Candidate, str]]]:
    """Return those that can go, and those that stay with the reason."""
    found: list[tuple[Module, Candidate]] = []
    for module in project.modules:
        if module.offered:
            words = Counter(WORD.findall(module.source.decode("utf-8", "replace")))
            found += [
                (module, c)
                for c in candidates_in(module.path, module.source)
                if c.kind == "constant"
                and words[c.qualname] == 1
                and _LOOKS_LIKE_A_CONSTANT.fullmatch(c.qualname)
            ]
    names = frozenset(c.qualname for _, c in found)
    if not names:
        return [], []
    written = Counter(name for data in files.contents.values() for name in names & words_in(data))
    unused, kept = [], []
    for module, candidate in found:
        if written[candidate.qualname] > 1:
            continue
        if reason := _doubt(project, files, module, candidate):
            kept.append((candidate, reason))
        else:
            unused.append(candidate)
    return unused, kept


def _doubt(project: Project, files: Files, module: Module, candidate: Candidate) -> str | None:
    name, config = candidate.qualname, project.config
    for pattern in config.keep:
        if fnmatch.fnmatchcase(f"{module.dotted}.{name}", pattern):
            return f"the keep setting {pattern!r} matches"
    around = with_comments_above(module.source, candidate.start_line, candidate.end_line)
    if ON_PURPOSE.search(around) or _FOR_A_TOOL.search(around):
        return "a comment says that it is there on purpose"
    if name in _READ_BY_TOOLS or name in config.entry_points:
        return "tools look for constants with this name"
    if any(_SETTINGS.search(part) for part in module.dotted.split(".")):
        return "its file looks like settings, which frameworks read by name"
    if module.dynamic:
        return "its module is used in a way that can look up names at run time"
    if not module.imported and not is_started_by_itself(module):
        return "nothing in the project imports this file, so a tool may load it"
    if config.is_library and not name.startswith("_"):
        return "the project is a library and the name is public. Set app = true if it is not"
    if any(template.fullmatch(name) for template in project.templates):
        return "a string built at run time could spell this name"
    if where := _loaded_as_a_whole(files, module):
        return f"{where} seems to load everything from its file"
    return None


def _loaded_as_a_whole(files: Files, module: Module) -> str | None:
    """Find a star import of the module, or its dotted name in a string or a settings file."""
    *_, home, stem = ["", *module.dotted.split(".")]
    star = re.compile(rf"\bfrom\s+[\w.]*\b{re.escape(stem)}\s+import\s*\(?\s*\*".encode())
    dotted = f"{home}.{stem}".encode() if home else None
    quoted = re.compile(rb"\b" + re.escape(dotted or b"") + rb"""["':]""")
    for path, data in files.contents.items():
        if path == module.path or path.endswith(_PROSE):
            continue
        if b"*" in data and star.search(data):
            return path
        if dotted and dotted in data and (not path.endswith(".py") or quoted.search(data)):
            return path
    return None
