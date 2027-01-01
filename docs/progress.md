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

* Random deletions in 1,455 standard library files on Python 3.11 and 3.14, 76,337 units in total. The engine and verifier never disagreed in the final run. An earlier run found one false rejection, now fixed and covered by a test.
* `onlydelete verify` on four merged cleanup PRs. It accepted psf/black#5041 and beetbox/beets#6473, where git also shows no added lines. It rejected pypa/pipenv#6776 and networkx/networkx#8572, where git shows added lines.

### Changed from the plan

* The engine only removes whole lines, so it keeps an unused name that shares an import line with others. PLAN.md section 5 explains why.
* `onlydelete verify` arrived here, because it needs nothing but the verifier.

### Not done

* The separate hostile review session that PLAN.md section 14 asks for after this phase.
* Deleting whole files and package entries. The verifier rejects both for now.

### Next

The hostile review, then Phase 2: detection and the decision point.
