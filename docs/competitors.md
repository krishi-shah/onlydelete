# Competitors

Checked on 31 December 2026. Each claim is marked **tested** (we ran it) or **from their docs** (we only read it).

## Skylos 5.14.0

### How we tested it

* Project: [HTTPie](https://github.com/httpie/cli) at commit `5b604c37c6c67e18e7c3e9aee6c88a8c22b98345`
* Static scans only, on Windows. None of HTTPie's code was run.

```text
skylos REPO --json --no-upload
skylos REPO --json --no-upload --no-grep-verify
skylos clean REPO --dry-run
```

| Measure | Default scan | Without text verification |
| --- | --- | --- |
| Unused functions reported | 6 | 17 |
| Unused imports reported | 3 | 3 |
| Unused classes reported | 0 | 1 |
| Unused variables reported | 31 | 34 |
| Time | 121 seconds | 30 seconds |

The default scan shared the machine with a second scan, so read its time as rough. `skylos clean --dry-run` would have removed 5 items: 3 imports and 2 functions.

### Hand check

We searched the whole repo for each name. These are all 9 functions and imports from the default scan, plus one variable.

| Finding | Skylos confidence | Verdict |
| --- | --- | --- |
| `boldify` in `palette.py` | 90 | Unused. A method elsewhere has the same name. |
| `enable_highlighter` | 90 | Unused |
| `to_help_message` | 70 | Unused |
| `unpack_argument` | 70 | Unused. Only `to_help_message` calls it, so this is a dead chain. |
| `humanize_bytes` | 70 | Unused apart from examples in its own docstring |
| `hook` in `hook-pip.py` | 70 | **Wrong.** PyInstaller calls it by name. |
| import `Path` in `hook-pip.py` | 100 | Unused |
| import `pygments.lexer` in `colors.py` | 100 | Unused |
| import `httpie.cli.constants` in `test_auth.py` | 90 | Unused |
| variable `DEFAULT_SESSIONS_DIR` | 60 | Unused |

Nine of ten were right. The wrong one was reported but not selected by `clean`. This is one project and a small sample, so it is not an accuracy figure.

The five functions that are really unused span 176 lines, counting docstrings and blank lines inside them.

### What Skylos does better

* It works today, and its default scan was careful here. **Tested.**
* It finds dead chains. **Tested.**
* Its text verification removed 11 function reports. At least 10 of those were live code, such as `get_auth` and `iter_body`. **Tested.**
* It covers many languages, plus security, secrets and dependency checks. **From their docs.**
* It can trace calls at runtime, run the test suite, write receipts, and flag deleted tests or tests without asserts. **From their docs.**
* It has a Claude Code plugin and an MCP server. **From their docs.**
* It has a public record: 21 cleanup PRs merged into 19 projects, including an honest list of those that failed. **From their docs.**

### What we plan that it does not mention

We found none of these in its README, its PyPI page or the help pages we read. That does not prove they are missing.

* A separate verifier that rejects any change that is not a pure deletion of whole units
* Breaking live code on purpose to measure whether the tests would notice
* One commit per deletion, with a command to undo it

Only Delete has not built any of these yet.

### What this means for us

* Finding dead code is not our advantage. Proving the deletion is.
* Text search matters. Keep gate 2 strict.
* `hook` belongs in our fixtures: a function that an outside tool calls by name, with no reference in the repo.

## Vulture 2.17

Run on the `httpie` folder only. **Tested.**

* It reported `render_as_string`, which a script in `extras` uses, and `unregister`, which only tests use. Both reports come from the narrow path we gave it, so always scan the whole repo.
* It did not report `unpack_argument`, because it does not follow dead chains. Skylos did.
