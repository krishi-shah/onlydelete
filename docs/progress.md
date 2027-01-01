# Progress

## Phase 0: setup

| Check | Status | Evidence |
| --- | --- | --- |
| Name is free | Met | PyPI returned 404 for `onlydelete` on 31 December 2026. No GitHub repository or account with that name turned up. The name is not reserved until the first release. |
| Skylos read and tried on one repo | Met | [competitors.md](competitors.md) |
| `onlydelete --help` works after a local install | Met | Built wheel installed in a clean environment and run from another folder, on Windows |
| CI is green | Met | [Run 53071814719](https://github.com/krishi-shah/onlydelete/actions/runs/53071814719) passed on Ubuntu with Python 3.11 to 3.14 and on Windows with 3.13. The first run failed because Typer forces colors on GitHub Actions, which broke one text check in our tests. |

Local checks on Windows also pass: tests on Python 3.11, 3.13 and 3.14, ruff and mypy.

### Skipped or simplified

* Only `typer` is a runtime dependency. Others arrive with the phase that uses them.
* There are no placeholder commands, so the command line tool only offers `--help` and `--version`.
* Ruff ignores Markdown, because it would reformat the code samples in PLAN.md.

## Phase 1: engine and verifier

| Check | Status | Evidence |
| --- | --- | --- |
| 500 or more generated cases pass | Met | `tests/unit/test_deletion_properties.py` runs 600 random modules |
| All attacks are rejected | Met | `tests/unit/test_verifier.py`: inserted token, deleted `not`, changed constant, reorder, added `pass`, whitespace only, rename, and more |
| CRLF, decorators, comments, nested functions and non ASCII text survive | Met | `tests/unit/test_engine.py` and the random modules |
| Last function without a final newline adds no lines | Met | `test_no_final_newline_cuts_bytes_only` |

Extra checks, run once by hand and not part of the test suite:

* Random deletions in 1,455 standard library files on Python 3.11 and 3.14, 76,185 units in total. The engine and verifier never disagreed in the final run, which came after the hostile review. An earlier run found one false rejection, now fixed and covered by a test.
* `onlydelete verify` on four merged cleanup PRs. It accepted psf/black#5041 and beetbox/beets#6473, where git also shows no added lines. It rejected pypa/pipenv#6776 and networkx/networkx#8572, where git shows added lines.

### Changed from the plan

* The engine only removes whole lines, so it keeps an unused name that shares an import line with others. PLAN.md section 5 explains why.
* `onlydelete verify` arrived here, because it needs nothing but the verifier.

### Not done

* Deleting whole files and package entries. The verifier rejects both for now.

### Hostile review

The attacks are in `tests/unit/test_hostile.py` and `tests/integration/test_hostile_repos.py`. These got through at first. All are fixed, and each one is now a test.

| Found | Effect before the fix |
| --- | --- |
| A `.gitmodules` setting hid a submodule change | `verify` passed a change that did more than delete |
| A git replacement object hid an edit | `verify` passed a change that did more than delete |
| A license or script metadata below line 2 touched the first unit | It was deleted with that unit |
| A comment that looks like a shebang moved to line 1 | The file could start with another program |
| An import in a `try` body that tests for a feature | The engine removed it, which changes behavior |
| Strict mode ignored the file version of an approval | An old approval could cover new code |
| A file name that the console cannot show | `verify` crashed instead of giving a result |

The search also has a size limit now, so a file built to stall it is rejected instead.

Known and accepted: `verify` proves that whole units were deleted, not that they were unused. Deleting a live method that overrides another one passes. The README says so.

## Phase 2: detection and the decision point

**No go.** One of five apps reached 100 removable lines, and the rule needed three. On two apps the scanner had never seen, at least 10 of 15 candidates were in use. Details are in [bench/phase2.md](../bench/phase2.md).

The plan allows one round of work on the gates after a miss. That round is used.

### Decision

The owner chose to make `onlydelete verify` the whole product, which is one of the two ways on that PLAN.md names.

## Verify as the product

| Step | Status | Evidence |
| --- | --- | --- |
| GitHub Action | Met | `action.yml` and `tests/integration/test_github_action.py`. A CI job runs it on Linux and Windows. With the workflow from the README it passed [a clean pull request](https://github.com/krishi-shah/onlydelete/pull/1) and failed [one that hid an edit in an earlier commit](https://github.com/krishi-shah/onlydelete/pull/2). |
| Accept the deletion of a whole file | Not started | |
| Accept the removal of a constant | Not started | |

### Found while building the Action

On Windows, `verify` ran a `git.exe` from the repo it was checking, because Windows looks in the current folder first. A repo could fake its own result that way, or run any program. Git is now only taken from the full paths in PATH. `test_a_git_program_inside_the_repo_is_never_run` covers it.
