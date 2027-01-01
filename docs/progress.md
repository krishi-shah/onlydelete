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

### Next

Phase 1: engine and verifier, in a new session.
