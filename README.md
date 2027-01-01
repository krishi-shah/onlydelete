<p align="center">
  <img src="docs/assets/banner.svg" alt="Only Delete: proof that a Python cleanup only deletes code" width="100%">
</p>

<p align="center">
  <a href="https://github.com/krishi-shah/onlydelete/actions/workflows/ci.yml"><img src="https://github.com/krishi-shah/onlydelete/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <img src="https://img.shields.io/badge/python-3.11%20to%203.14-3776AB" alt="Python 3.11 to 3.14">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/status-early%20development-f0883e" alt="Status: early development">
</p>

Cleanup changes are hard to review, because one edited line can hide among hundreds of deleted ones. Only Delete proves that a change removes whole Python files, functions, classes, methods, imports or constants, and does nothing else.

Run it on your own machine or as a GitHub Action. It does not matter whether a person, a script or an AI agent wrote the cleanup.

<p align="center">
  <img src="docs/assets/demo.gif" alt="Animated demo in two parts. First, a cleanup deletes an unused function and onlydelete passes it. Then another cleanup deletes the same function but also changes return user.is_admin to return True, and onlydelete rejects it." width="100%">
</p>

We tried it on 44 merged pull requests from different projects that say they remove unused or dead code. Only Delete could prove it for 14 of them. The other 30 also edited code, removed single lines inside a function, or changed files that are not Python. For those, it names the files that need a closer look.

## Quick start

Install it once. You need git and [uv](https://docs.astral.sh/uv/).

```text
uv tool install git+https://github.com/krishi-shah/onlydelete
```

Then delete some code in any git repository, and run:

```text
onlydelete
```

That is all. It checks your current branch against the main branch, including work that you have not committed yet.

| Command | What it checks |
| --- | --- |
| `onlydelete` | Your current work, committed or not |
| `onlydelete my-branch` | The commits of another branch |
| `onlydelete v1.0 v1.1` | Everything between two commits, tags or branches |

This is the real output for [a cleanup that was merged into Black](https://github.com/psf/black/pull/5041):

```text
src/black/mode.py
  removed class Deprecated (line 243)
src/black/nodes.py
  removed function is_function_or_class (line 845)
src/black/parsing.py
  removed function matches_grammar (line 105)
  removed function lib2to3_unparse (line 115)
Only deletions. Lines removed: 24. Added lines: 0
```

<details>
<summary>Use it in scripts</summary>

Add `--json` for a result that scripts can read. The exit code tells you the answer:

| Exit code | Meaning |
| --- | --- |
| 0 | Only whole units were deleted, or nothing changed |
| 2 | The check could not run, for example because of an unknown branch |
| 4 | The change does something else |

</details>

## Use it on pull requests

Save this as `.github/workflows/only-delete.yml`. It checks every pull request that has the label `cleanup`:

```yaml
name: Only Delete

on:
  pull_request:
    types: [opened, synchronize, reopened, labeled, unlabeled]

permissions:
  contents: read

jobs:
  only-delete:
    if: contains(github.event.pull_request.labels.*.name, 'cleanup')
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2
          persist-credentials: false
      - uses: krishi-shah/onlydelete@v0.4.0
```

The list of removed names appears in the summary of the run. For other events, set the inputs `base` and `head`. If the checkout is not in the workspace folder, set `path`.

Keep it in a job of its own, so that no code from the pull request runs before it. A pull request can also change the workflow file itself, so look at any change under `.github` by hand.

## How it works

1. It reads both versions of every changed file. It never runs your code, and it never changes your files.
2. It looks for a way to turn the old file into the new one by copying lines byte for byte and skipping whole units. If there is none, the change is rejected. A deleted file counts as one whole unit. An import line may be written again, but only with fewer names.
3. It compares the syntax trees and docstrings, so the code that is left must still mean the same.
4. It checks that a removed name does not fall back to an earlier definition in the same file.

An edited constant, a deleted `not`, an added `pass`, a new or renamed file and reformatted code are all rejected. Blank lines beside a removed unit may go with it, and so may the comments that touch a removed function, class or constant.

Step 4 matters because deleting a line can change a value. Without the last line of this file, `TIMEOUT` is 10 again, so that deletion is rejected:

```python
TIMEOUT = 10
TIMEOUT = 60
```

## Limits

* It does **not** tell you whether the deleted code was unused. Deleting a live security check, a setting, a test or a license passes too, so read the list of removed names. Static analysis and tests cannot prove that for Python, because reflection, plugins and outside callers can always exist.
* It looks at one file at a time. A removed name can still get a value from elsewhere, for example a method from a base class, or a function from a star import.
* A constant is one name at the top level of a file that gets plain data, such as `LIMIT = 60 * 60`. Anything that calls a function or reads another name is rejected, and so are class attributes and names such as `__all__`.
* It rejects some changes that may be fine but that it cannot prove, such as any constant in a file with a star import.
* It reads Python only. Any other file can be deleted as a whole, but a change inside it is rejected.
* It reads code with the Python version that it runs on. If your code uses newer syntax, install it with a newer Python: `uv tool install --python 3.14 ...`

## Scope

Finding dead code is not planned. We built a scanner and tried it on real apps, and too much of what it called dead was in use. The results are in [bench/phase2.md](bench/phase2.md).

[docs/competitors.md](docs/competitors.md) covers similar tools.

## Development

```text
git clone https://github.com/krishi-shah/onlydelete
cd onlydelete
uv sync
uv run pytest -q
```

Found a change that Only Delete accepts but should not? That is the most serious bug this project can have. Please [open an issue](https://github.com/krishi-shah/onlydelete/issues) with the code before and after.

## License

[MIT](LICENSE)
