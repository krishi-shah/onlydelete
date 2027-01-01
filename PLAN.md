# Only Delete: build plan for Claude Code

> The AI that makes your codebase smaller.

> **Direction changed on 31 December 2026.** Phase 2 was a no go, so Only Delete does not find or delete dead code. `onlydelete verify` is now the whole product, as a command and as a GitHub Action. Section 5 still describes the verifier. Everything about detection, sabotage, undo, reports and the plugin is kept only as a record. See [docs/progress.md](docs/progress.md).

**Owner:** Krishi Shah
**Target:** a public, MIT licensed Python CLI plus a Claude Code plugin
**Version 1 scope:** Python projects that use pytest and git

---

## 0. How to use this file

1. Create an empty folder named `onlydelete`, run `git init`, and save this file in it as `PLAN.md`.
2. Open Claude Code there and paste the kickoff prompt from section 14.
3. Build one phase per session. Do not start a phase until the previous one passes its acceptance checks.
4. Phase 2 ends with a go or no go decision. Respect it.

---

## 1. What makes this different

Dead code finders and cleanup skills already exist. Skylos detects dead code, can remove it with `skylos clean --apply`, can run the test suite, writes receipts, and flags tests without asserts. Its cloud service opens PRs. Several Claude Code skills delete code and then run tests. "Finds dead code and runs your tests" is not enough to stand out.

Only Delete competes on three promises:

| Promise | What it means |
| --- | --- |
| **It cannot add code** | The model never edits source files. A deterministic engine removes whole syntax units, and an independent verifier rejects any result that contains something new. |
| **It tests your tests** | Before trusting a green run, it breaks nearby live code on purpose, in a throwaway copy, to see whether the suite notices. |
| **Every deletion can be reversed** | Each removal is its own commit with its evidence attached, and one command reverses it. Receipts alone are not unique, since Skylos writes them too. |

### The problem with "tests still pass"

Truly dead code is almost never covered by tests. So deleting it and seeing green proves very little by itself: a weak suite stays green whatever you remove. Low coverage of the candidate is also not a reason to skip it, because that is what dead code looks like.

The useful question is: **would these tests have noticed if something in this area broke?** The sabotage check in section 6 answers that. It is the core idea of the project.

This is a small, targeted form of mutation testing. The README must credit that field and never imply that we invented it.

### What we will not claim

Static analysis and tests cannot prove that Python code is unused. Reflection, plugins and outside callers can always exist. The README says "evidence", explains the limits, and never says "100% safe".

---

## 2. Scope

### In version 1

* Unused functions, classes and methods
* Chains of dead code, where A is used only by B and B is unused
* Imports left orphaned by our own deletions
* Unused runtime packages declared in `pyproject.toml` or `requirements.txt`
* Duplicate helpers: **report only**, except when one copy already has no references
* CLI, receipts, undo, HTML and Markdown report
* Claude Code plugin

### Not in version 1

* JavaScript and TypeScript (version 2, using Knip as the detector)
* Merging duplicates that are both in use. That requires rewriting call sites, which means adding code and breaks the main promise.
* Deleting tests, docs, migrations, generated code or vendored code
* Opening PRs, pushing branches, or touching the main branch
* A hosted service, accounts or telemetry

---

## 3. Hard rules

These apply to the product and are tested in CI.

1. The model never writes to source files. It can only choose candidate IDs and explain them.
2. Every changed source file must pass the deletion only verifier in section 5.
3. All work happens in a separate git worktree on a new branch. The user's working tree is never modified. Receipts and caches live in the git common directory, not in the working tree.
4. Refuse to start if the working tree is dirty or the baseline tests fail.
5. Never delete test files or test functions.
6. Never push, merge or open a PR.
7. When evidence is missing or unclear, keep the code.
8. Only Delete's own code makes no network calls during a run, except installing packages for the package check. We cannot promise this for the user's test suite, and the README says so.
9. Sabotage edits exist only in a temporary worktree that is destroyed afterwards.
10. Warn clearly that a run executes the project's test suite, so users should only run it on code they trust.

---

## 4. Architecture

```text
 scan ──► candidates ──► static gates ──► sabotage check ──► delete in worktree
                                                                   │
 report ◄── receipts ◄── commit ◄── verifier ◄── tests, imports ◄──┘
```

### Folder layout

```text
onlydelete/
├── .claude-plugin/
│   ├── plugin.json
│   └── marketplace.json
├── skills/
│   └── onlydelete/SKILL.md
├── hooks/hooks.json
├── src/onlydelete/
│   ├── __init__.py
│   ├── cli.py              # commands and exit codes only
│   ├── config.py           # loads [tool.onlydelete]
│   ├── models.py           # dataclasses from section 7
│   ├── gitops.py           # worktrees, commits, revert
│   ├── runner.py           # runs pytest, parses results, timeouts
│   ├── detect/
│   │   ├── symbols.py      # Vulture adapter
│   │   ├── graph.py        # reference graph and dead chains
│   │   ├── packages.py     # deptry adapter
│   │   └── duplicates.py   # normalized AST hashing
│   ├── gates.py            # static safety gates
│   ├── sabotage.py         # tests the tests
│   ├── engine.py           # performs deletions
│   ├── verifier.py         # independent deletion only check
│   ├── receipts.py
│   ├── report.py
│   └── hook.py             # Claude Code PreToolUse guard
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/           # small sample projects
├── bench/
│   ├── repos.toml          # pinned commit for each repo
│   └── run.py
├── CLAUDE.md
├── PLAN.md
├── README.md
├── LICENSE
└── pyproject.toml
```

### Dependencies

| Need | Choice |
| --- | --- |
| CLI | `typer` |
| Terminal output | `rich` |
| Unused symbols | `vulture` Python API |
| Unused packages | `deptry` as a subprocess |
| Coverage per test | `pytest-cov` with test contexts, installed in the **target project's** environment |
| Editing TOML | `tomlkit` |
| Dev tools | `pytest`, `hypothesis`, `ruff`, `mypy` |

Use the standard library `ast` and `tokenize` for analysis and deletion. Check every tool's current flags with `--help` or its docs before writing an adapter. Do not guess flags.

### Two environments

Only Delete is installed in its own environment. Tests, coverage, type checkers and deptry run in the target project's environment. Consequences:

* `pytest-cov` is not our dependency. `doctor` checks that the target environment has it. Without it, sensitivity is "unknown", so the grade is at most B.
* deptry needs the target environment to map package names to import names. Unused packages are rule `DEP002`, and `--json-output` writes the findings.
* Vulture gives every unused function, class and method the same 60% confidence, so that number cannot rank candidates.

Each runtime dependency is added in the phase that first uses it.

---

## 5. The deletion only guarantee

### Engine

The engine takes candidate IDs, never text. Supported operations:

| Operation | Rule |
| --- | --- |
| Remove function, class or method | Remove the full node, including decorators and the comment block touching it from above |
| Remove an import statement | Remove the whole statement |
| Remove one name from an import | Only when the name sits on its own lines inside brackets. Otherwise keep it and report it. |
| Remove a declared package | Remove that one entry from the manifest |

**The engine only ever removes whole lines.** Turning `from a import b, c` into `from a import b` rewrites a line, and git counts that as one added line, which would break "Added lines: 0". The cost is that some unused names stay in shared import lines.

Refuse the operation when:

* The parent block would be left empty. Adding `pass` would be adding code. Keep it, unless the parent is also an approved candidate.
* Several statements share one line.
* The text after the unit would turn into a docstring, or a comment would move up and change the file encoding.
* It is a `__future__` import or a star import.
* It is an import inside a `try` body, which may test whether something is available.
* A comment would move to the first line and become a shebang.
* The file does not parse, or its encoding cannot be preserved.
* The file changed since the scan. Compare a stored SHA 256.

Comments that touch a function or class at the same indent go with it. Comments above all code stay, because they may be a license, a shebang, an encoding line or script metadata. Comments above an import always stay, because they are usually headings. Of the two blank gaps around a unit, the longer one stays.

The engine only cuts byte ranges. It never adjusts line endings, encoding or the end of the file. If the last function of a file with no final newline is removed, the newline before it stays, because trimming it would make git show an added line. Never run a formatter.

### Verifier

`verifier.py` must not import `engine.py`. It compares the original and final versions of each file and requires all of the following:

1. **Nothing new:** the final tokens, ignoring whitespace, newline and indent tokens, form a subsequence of the original tokens.
2. **Whole units only:** every removed region maps to an approved candidate. This matters because deleting a single `not` also passes rule 1.
3. **Everything else is identical:** the AST of each remaining node is unchanged, apart from approved import names.
4. **No new files, renames or mode changes.**
5. Python files still parse.
6. **Bytes match:** the final bytes equal the original bytes with the removed ranges cut out. The verifier works out those ranges itself, and never takes them from the engine. This catches whitespace edits that rule 1 ignores.

How it is built: the verifier searches for any way to turn the old file into the new one by copying lines byte for byte and skipping whole units. This enforces rules 1, 2 and 6 at once. It then compares syntax trees and docstrings for rule 3. Blank lines beside a removed unit may stay or go, and so may the comments that touch a removed function or class. In strict mode, an approval counts only for the exact file version it was made for. Git settings, `.gitmodules` and replacement objects must never hide a change.

The verifier has two modes:

| Mode | Used by | Rule 2 means |
| --- | --- | --- |
| Strict | `onlydelete run` | Every removed region is an approved candidate |
| Standalone | `onlydelete verify BASE HEAD` | Every removed region is a whole unit that the engine supports, since no candidate list exists |

Standalone mode proves that a change only deletes whole units. It does not say that deleting them was safe.

Lockfiles are the one exception. They are regenerated by the package manager, listed separately in the report, and never counted in the line total.

Verifier failure aborts the whole run with exit code 4 and keeps nothing.

---

## 6. Evidence pipeline

Run the gates in this order: 0, 1, 3, 4, 2, 5, 6. Gate 4 comes before gate 2 because a text search would also find the test references, and "only tests use this" could then never be reported.

### Gate 0: baseline

* Git tree is clean and the project is a git repo.
* Run the full suite twice, **inside the run worktree**. Both runs must pass with the same test IDs and outcomes.
* Prove that the tests exercise the worktree. With an editable install, they can import the user's original source instead, and every deletion would then look safe. Put the worktree's source roots first on `PYTHONPATH`, then check that each project module's `__file__` is inside the worktree. If any is not, stop with exit code 3. Repeat this check in gates 5 and 6.
* Set `COVERAGE_CORE=ctrace`. On Python 3.14 the default core is `sysmon`, which does not support per test contexts. Coverage dropped them silently before 7.15.3 and only warns since.
* Empty coverage contexts are an error, never "no tests cover this". Contexts under xdist are undocumented, so test that case in Phase 4.
* Tests that change between runs are flaky. Stop and list them, unless the user excludes them in config.
* Record duration, collected test IDs, and coverage contexts.

### Gate 1: no static references

* Candidates come from both Vulture and our own reference graph, and the graph must confirm each one. Vulture alone is not enough: it counts a name as used if anything loads it, so it never finds dead code that calls itself in a cycle.
* Group dead chains into connected components and treat each one as a single candidate.
* Repeat the scan after each accepted batch until nothing new appears, up to 5 rounds.

### Gate 2: no textual references

Search the whole repo for the symbol name, including strings, YAML, TOML, JSON, templates, shell scripts, Dockerfiles, CI files and docs. Any match outside the candidate blocks automatic deletion and is shown to the user. Matches inside the same dead chain do not count.

### Gate 3: not reachable by convention

Keep the symbol if any of these is true:

* It is listed in `__all__`, exported from `__init__.py`, or named in an entry point.
* It has a decorator that is not on a small safe list: `staticmethod`, `classmethod`, `property`, `functools.cache`, `functools.lru_cache`, `functools.wraps`, `contextlib.contextmanager`.
* It is a dunder method, overrides a base class method, or belongs to a class with an unresolved outside base class.
* It matches a framework pattern, such as PyInstaller hooks, Django models and migrations, pytest hooks and fixtures, Celery tasks, Click commands, or Pydantic validators.
* Its module uses `getattr` with a dynamic name, `globals()`, `importlib`, `eval` or `exec`.
* The project is a library and the name is public. Library mode is on by default when the project has a build backend and no `app = true` setting. Many applications have a build backend, so the report says when library mode is the only reason something was kept.

Orphaned imports: importing a module can have side effects, such as registering a plugin. Remove an import only if our own deletion orphaned it and it also passes gates 2, 3 and 6. Otherwise report it.

### Gate 4: referenced only by tests

Report these as "only tests use this". Never delete them in version 1.

### Gate 5: sabotage check

Goal: find out whether a green suite means anything for this module.

1. Using the coverage contexts, list live functions in the same file that tests execute and that return a value.
2. Pick up to 3, chosen with a fixed seed.
3. In a temporary worktree, replace one function body with `return None`. Skip generators, async functions, properties, and functions that can already return None.
4. Run only the tests that cover it, then record whether any fail.
5. Destroy the worktree.

| Result | Meaning |
| --- | --- |
| At least 2 tried, all caught | Suite is **sensitive** here |
| Some caught | Suite is **partial** here |
| None caught | Suite is **blind** here |
| Fewer than 2 suitable functions | **Unknown** |

Cache the result per file and commit, because every candidate in a file shares it.

The report must state the limit: this measures the tests around the candidate. It does not show that the candidate itself is unused.

### Gate 6: delete and check

In the run worktree:

1. Apply the deletion and run the verifier.
2. Compile every Python file.
3. Import every module that imported successfully at baseline.
4. If the project configures mypy or pyright, compare errors and allow no new ones.
5. Collected test IDs must match the baseline exactly. A dead function whose docstring is collected as a doctest therefore fails this check. Keep it and report the reason.
6. The full suite must pass.

### Batching

Test runs are the slow part, so:

* Apply up to 20 independent candidates at once.
* If the batch is green, accept all of them.
* If it is red, split in half and repeat until the culprit is found.
* Reject culprits and record which test caught them.
* After all batches, run the full suite once more on the final combined result.
* Commits are split per candidate group after the batch passes, so the states between them are not tested. Each receipt says which batch was tested.

### Grades

| Grade | Requirements | Action |
| --- | --- | --- |
| **A** | All gates pass and the suite is sensitive | Deleted by default |
| **B** | All gates pass and the suite is partial or unknown | Deleted only with `--include-b` |
| **C** | Suite is blind, or any gate found a doubt | Report only |

### Packages

1. Get unused dependency findings from deptry.
2. Search CI files, Dockerfiles, Makefiles, scripts, config and entry points for the package name, import name and console commands.
3. Keep known indirect packages: database drivers, pytest plugins, type stubs, WSGI and ASGI servers, and packages that register entry points.
4. Create a fresh virtual environment without that package, then run the import check and full suite.
5. If the package is still installed because another package needs it, say so. Removing the declaration is fine, but the evidence is weaker, so cap the grade at B.

### Duplicates

1. Parse functions of 5 or more statements.
2. Normalize local names, drop docstrings, and hash the AST.
3. Report groups with an identical hash and matching signature.
4. If one copy has no references, pass it through the normal gates.
5. Otherwise show the group and say that merging needs a human.

---

## 7. Data model

```python
@dataclass(frozen=True)
class Candidate:
    id: str                 # stable hash of path, qualified name and kind
    kind: Literal["function", "class", "method", "import", "package", "duplicate"]
    path: str
    qualname: str
    start_line: int
    end_line: int
    file_sha256: str
    group_id: str | None    # dead chain this belongs to


@dataclass(frozen=True)
class GateResult:
    gate: str
    status: Literal["pass", "doubt", "fail", "skipped"]
    detail: str


@dataclass(frozen=True)
class Receipt:
    candidate: Candidate
    grade: Literal["A", "B", "C"]
    decision: Literal["deleted", "kept", "reported"]
    gates: list[GateResult]
    sabotage: dict          # functions tried, caught or missed
    tests: dict             # command, count, duration, outcome
    lines_removed: int
    base_commit: str
    commit: str | None
    tool_version: str
```

Store receipts as JSON in `onlydelete/runs/<run_id>/` inside the git common directory (`git rev-parse --git-common-dir`). Include a `schema_version` field. Nothing is written to the working tree, so no ignore entry is needed.

---

## 8. Commands

| Command | Purpose |
| --- | --- |
| `onlydelete scan` | Find candidates. Changes nothing. Fast. |
| `onlydelete run` | Full pipeline on a new branch |
| `onlydelete explain ID` | Show every gate result for one candidate |
| `onlydelete report` | Write Markdown and HTML for the latest run |
| `onlydelete undo ID` | Revert one deletion commit on the run branch, then rerun the suite |
| `onlydelete verify BASE HEAD` | Run only the verifier, in standalone mode, on any two commits |
| `onlydelete doctor` | Check git, tests, flakiness and config |

Useful flags: `--json`, `--max-candidates`, `--include-b`, `--only packages`, `--path`, `--test-command`, `--time-budget`, `--dry-run`.

`onlydelete verify` is useful by itself: a team can use it in CI to confirm that a cleanup PR really only deletes.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Finished |
| 1 | Unexpected error |
| 2 | Bad usage or config |
| 3 | Baseline not usable: dirty tree, failing or flaky tests |
| 4 | Verifier failure, nothing kept |

### Config

```toml
[tool.onlydelete]
app = true
test_command = "pytest -q"
exclude = ["migrations/", "vendor/", "generated/"]
keep = ["mypkg.plugins.*"]
time_budget_minutes = 30
```

### Target terminal output

```text
  Only Delete

  Baseline     412 tests passed twice
  Candidates   63 found
  Sabotage     14 of 17 planted breaks caught

  Deleted      31 symbols, 2 packages
  Kept         30 (run `onlydelete report` to see why)

  18,204 ──► 16,911 lines    1,293 fewer
  Added lines: 0

  Branch: onlydelete/20270104_1012
```

The numbers above are a layout example. Never publish them as results.

---

## 9. Claude Code plugin

### Role of the model

The CLI must work fully without any model. Claude adds judgment on top:

* Chooses which folders to start with
* Reads grade B and C candidates and explains the doubt in plain words
* Spots dynamic use the gates missed, and can only move a grade **down**
* Summarizes the result for a reviewer

The model can never raise a grade or skip a gate.

### Skill

`skills/onlydelete/SKILL.md` frontmatter:

```yaml
---
name: onlydelete
description: Safely shrink a Python codebase by removing dead code and unused packages, with evidence for each deletion. Use when the user asks to remove dead code, clean up, or make the codebase smaller.
---
```

Body, in order:

1. Run `onlydelete doctor --json`. If it fails, explain the reason and stop.
2. Run `onlydelete scan --json` and summarize the candidates.
3. Ask the user to confirm before the first `onlydelete run`, since it executes their tests.
4. Run it, then read the receipts.
5. Explain what was deleted, what was kept and why, and how to undo.
6. Never edit source files. If something needs an edit, describe it and stop.

### Hook

`hooks/hooks.json` registers a PreToolUse guard for file editing tools:

```json
{
  "description": "Blocks file edits while an Only Delete session is active",
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Edit|Write|NotebookEdit",
        "hooks": [
          { "type": "command", "command": "onlydelete hook" }
        ]
      }
    ]
  }
}
```

`hook.py` reads JSON from stdin. To block, it exits 0 and prints:

```json
{
  "hookSpecificOutput": {
    "hookEventName": "PreToolUse",
    "permissionDecision": "deny",
    "permissionDecisionReason": "Only Delete is active. Source files can only change through the deletion engine."
  }
}
```

Important details:

* **Only block while a session is active.** Use a marker file holding the session ID and a start time, and ignore it after 2 hours. Otherwise, installing the plugin would block all of the user's normal edits.
* A shell command can still write files, so the hook is a convenience. The verifier is the real guarantee. Say this in the README.
* If the CLI is missing, edits still go through, but Claude Code shows a failure notice each time. The README must say to install the CLI first.
* The hook receives `session_id` on stdin. How the CLI learns that ID for the marker file is an open question for this phase.
* The marketplace entry uses `"source": "./"`, and the skill appears as `onlydelete:onlydelete`.

Test locally with `claude --plugin-dir .` and run `claude plugin validate .` before each release. Confirm the current hook and plugin format in the official docs when you reach this phase.

---

## 10. Phases

### Phase 0: setup

* Check that the name `onlydelete` is free on PyPI and GitHub. If not, pick another before writing code.
* Read the current Skylos README, and try it on one repo. Write `docs/competitors.md` with what it does better and what we do that it does not.
* Scaffold the package, linting, types, tests and CI for Python 3.11 to 3.14, with one Windows job.

**Accept when:** `onlydelete --help` works after a local install, and CI is green.

### Phase 1: engine and verifier

Build this first because it is the main promise.

* Write the verifier tests before the verifier.
* Add property tests: generate random modules, delete random units, and check that the verifier accepts.
* Add attack tests: insert a token, delete a `not`, change a constant, reorder functions, add `pass`, change only whitespace, rename a file. All must be rejected.
* Test removing the last function of a file with no final newline. Git must show zero added lines.

**Accept when:** 500 or more generated cases pass, all attacks are rejected, and files with CRLF endings, decorators, comments, nested functions and non ASCII text survive unchanged outside the deletion.

### Phase 2: detection and the decision point

* Build the symbol detector, reference graph, gates 1 to 4, and `scan`.
* Create the fixtures in section 11.
* Write the list of 5 repos, with pinned commits, before the first scan. Choose applications, not libraries, and set `app = true`. Polished libraries have little dead code left: 21 merged Skylos cleanup PRs removed 993 lines in total.
* Run `scan` on those 5 apps and check 50 candidates by hand.

**Go** if at least 80% of candidates that pass gates 1 to 4 look truly dead to you, and at least 3 of the 5 repos have 100 or more removable lines.

**No go** otherwise. Spend one session tightening the gates. If it still misses, stop and use `onlydelete verify` as a smaller standalone tool, or move to the Handoff idea.

### Phase 3: baseline, worktrees and test loop

* Git worktrees, test runner, flaky detection, batching with bisection, cleanup after Ctrl C or a crash.

**Accept when:** the user's working tree is byte for byte identical after a normal run, a failed run and an interrupted run. In the `editable_install` fixture, breaking the worktree copy must turn the suite red, or the run must stop with exit code 3.

### Phase 4: sabotage check and grades

* Coverage contexts, function selection, sabotage runs, caching, grading.

**Accept when:** the strong suite fixture is graded sensitive, the fixture whose tests have no assertions is graded blind, missing coverage contexts stop with an error on Python 3.14, and no sabotage text can ever reach a commit.

### Phase 5: receipts, undo and report

* One commit per candidate group, receipts, `explain`, `undo`, Markdown and HTML.
* The HTML is one self contained file with a before and after line count, a list of deletions, and a shareable summary card.

**Accept when:** undoing a middle deletion works and the suite still passes, and a conflicting undo stops with a clear message.

### Phase 6: packages and duplicates

**Accept when:** the unused package fixture is cleaned, a package used only in a Dockerfile is kept, and duplicates that are both in use are only reported.

### Phase 7: Claude Code plugin

**Accept when:** installing the plugin has no effect on normal edits, edits are blocked during a session, and the full flow works from one request.

### Phase 8: benchmark

See section 12.

### Phase 9: launch

See section 13.

---

## 11. Test fixtures

Each is a tiny project with its own tests and an `expected.json`.

| Fixture | Must do |
| --- | --- |
| `simple_dead` | Delete one unused function |
| `dead_chain` | Delete A, B and C together |
| `string_dispatch` | Keep a function called through `getattr` |
| `flask_routes` | Keep every route |
| `django_small` | Keep models, migrations and template tags |
| `plugin_entry_point` | Keep the entry point target |
| `external_hook` | Keep a `hook` function that PyInstaller calls by name |
| `library_public_api` | Keep public names |
| `only_tests_use_it` | Report, do not delete |
| `no_assertions` | Grade the suite as blind |
| `flaky_suite` | Stop with exit code 3 |
| `swallowed_error` | Keep code whose failure is hidden by `except Exception` |
| `empty_parent` | Refuse instead of adding `pass` |
| `docker_only_package` | Keep the package |
| `duplicate_helpers` | Delete the unused copy, report the used pair |
| `editable_install` | Test the worktree copy, or stop with exit code 3 |
| `dead_cycle` | Delete A and B, which only call each other |
| `side_effect_import` | Keep an import that registers something |
| `no_final_newline` | Delete the last function with zero added lines in git |
| `no_pytest_cov` | Report sensitivity as unknown, never as sensitive |

**Release rule:** zero wrong deletions across all fixtures. Missing some dead code is acceptable. Deleting live code is not.

---

## 12. Benchmark

Nobody will trust this tool without numbers, and these numbers also go on the resume.

### Choosing repos

Write the rule in `bench/README.md` before looking at results: 20 Python applications (scanned with `app = true`) with a passing pytest suite, 500 or more stars, a permissive license, and a suite that finishes in under 10 minutes. Pin each commit. Publish results for all 20, including failures. Run everything in a container with no secrets, because it executes other people's code.

### What to measure

| Metric | How |
| --- | --- |
| Lines removed | Source lines, excluding blanks and comments |
| Wrong deletions | Two methods below |
| Recall | Plant 200 dead functions across the repos and count how many are found |
| Sabotage caught | Share of planted breaks the suites noticed |
| Runtime | Total, and compared with the plain test suite |

**Wrong deletion method 1, hand check:** take a random sample of 100 deletions and review each one. Record the seed and the reasoning.

**Wrong deletion method 2, look into the future:** check out each repo as it was 12 months earlier and run the tool. Then look at today's code. If a symbol we deleted is used today, inspect it: either we were wrong, or someone started using it later. If the maintainers removed it themselves, that supports our decision.

### Comparisons

Run Vulture and Skylos at their current versions on the same commits. Report where they win. A fair table earns more trust than a perfect one.

### Etiquette

* Do not send surprise PRs or issues to benchmark repos.
* If a repo looks bad in the results, describe the code neutrally.

---

## 13. Launch

### README order

1. Tagline and a 20 second GIF of the line count dropping while tests stay green
2. Install and run, in two commands
3. "Added lines: 0, and here is how we enforce it"
4. The sabotage check, with one picture
5. Benchmark table with a link to raw data
6. Limits, in plain language
7. How it compares with Vulture, Skylos and Knip

### Launch post

Lead with the finding, not the tool. The strongest angle is likely the sabotage result: "We broke live functions in 20 popular Python projects. Their tests missed X% of it." Use the real number, whatever it is.

### Checklist

* [ ] Fresh machine install works on macOS, Linux and Windows
* [ ] First useful output from `scan` in under 60 seconds on a medium repo
* [ ] GIF, report screenshot and social preview image
* [ ] 5 good first issues and a short contributing guide
* [ ] PyPI release and version tag
* [ ] Post on Hacker News as Show HN, r/Python, X and LinkedIn
* [ ] Stay available that day to answer every comment

### After launch

Fix any report of a wrong deletion first, add it as a fixture, and mention it in the changelog. Start TypeScript support only if users ask for it.

### Resume line

Fill in from measured results only:

> Built Only Delete, an open source agent that removed X lines across 20 Python projects with zero added lines and Y wrong deletions in a 100 sample review; used by Z repos.

---

## 14. Prompts to paste

### Kickoff

```text
Read PLAN.md fully. Do not write product code yet.

1. Tell me anything in the plan that is wrong, contradictory or risky.
2. Check the current docs for Vulture, deptry, coverage contexts and Claude Code
   plugins, and list any detail in the plan that is out of date.
3. Create CLAUDE.md from section 15.
4. Propose the exact steps for Phase 0 and wait for my approval.
```

### Start of each phase

```text
Read PLAN.md and CLAUDE.md. We are on Phase N only.

Write the acceptance tests first and show me that they fail. Then implement the
smallest version that passes. Do not start the next phase. If the plan turns out
to be wrong, stop and tell me instead of working around it.
```

### End of each phase

```text
Run the full test suite, ruff and mypy, and show me the real output.
Go through each acceptance check for Phase N and mark it met or not met, with evidence.
List what you skipped or simplified. Then update docs/progress.md.
```

### Attack session, after Phases 1, 4 and 6

```text
Act as a hostile reviewer. Your goal is to make Only Delete remove live code, or to
get an added token past the verifier. Write at least 10 small Python projects that
try this. Turn every success into a failing test, then fix it.
```

---

## 15. CLAUDE.md for the repo

```markdown
# Only Delete

Python CLI that removes dead code and can never add any. PLAN.md is the source of truth.

## Rules
* When unsure whether code is used, keep it. A wrong deletion is the worst bug we can ship.
* verifier.py must never import engine.py.
* The model never edits a target project's source. Only engine.py does.
* No feature without a test. Every wrong deletion becomes a fixture.
* Never weaken, skip or delete a test to get a green run.
* Do not invent numbers in the README or docs. Use bench output.
* Check library docs before using a flag or API you are unsure of.

## Commands
* Tests: uv run pytest -q
* Lint: uv run ruff check . && uv run ruff format --check .
* Types: uv run mypy

## Git
* Commit as Krishi Shah using the configured git identity.
* No AI attribution: no coauthor lines, session links or generated by footers.
* Small commits, one idea each. Never push without being asked.

## Style
* Python 3.11+, full type hints, small functions, standard library first.
* Error messages say what happened and what to do next.
* No hyphens in prose written for the README or docs.
```

---

## 16. Main risks

| Risk | Response |
| --- | --- |
| It deletes something live | Conservative gates, grade A only by default, one commit per deletion, easy undo |
| It finds too little to impress | Decision point in Phase 2, dead chains, apps instead of libraries |
| Runs are slow | Batching, per test coverage, cached sabotage results, time budget |
| Skylos adds the same features | Ship early, lead with the verifier and the sabotage findings |
| Scope grows | Python only until launch |
