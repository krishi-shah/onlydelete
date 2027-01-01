# Progress

## Phase 0: setup

| Check | Status | Evidence |
| --- | --- | --- |
| Name is free | Met | PyPI returned 404 for `onlydelete` on 31 December 2026. No GitHub repository or account with that name turned up. The name is not reserved until the first release. |
| Skylos read and tried on one repo | Met | [competitors.md](competitors.md) |
| `onlydelete --help` works after a local install | Met | Built wheel installed in a clean environment and run from another folder, on Windows |
| CI is green | **Not met** | The first run failed on every test job: Typer forces colors on GitHub Actions, which broke one text check in our tests. Fixed and reproduced locally, waiting for the next push. |

Local checks on Windows: tests on Python 3.11 and 3.14, ruff and mypy all pass. Python 3.12, Python 3.13 and Linux are only covered by CI.

### Skipped or simplified

* Only `typer` is a runtime dependency. Others arrive with the phase that uses them.
* There are no placeholder commands, so the command line tool only offers `--help` and `--version`.
* Ruff ignores Markdown, because it would reformat the code samples in PLAN.md.

### Next

Phase 1: engine and verifier, in a new session.
