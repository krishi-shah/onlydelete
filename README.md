<p align="center">
  <img src="https://raw.githubusercontent.com/krishi-shah/onlydelete/main/docs/assets/banner.svg" alt="Only Delete: deletes unused code, and nothing else" width="100%">
</p>

<p align="center">
  <a href="https://github.com/krishi-shah/onlydelete/actions/workflows/ci.yml"><img src="https://github.com/krishi-shah/onlydelete/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <img src="https://img.shields.io/badge/python-3.11%20to%203.14-3776AB" alt="Python 3.11 to 3.14">
  <a href="https://github.com/krishi-shah/onlydelete/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-2ea44f" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/status-early%20development-f0883e" alt="Status: early development">
</p>

Only Delete does two things:

* **`onlydelete clean`** finds the unused code in your project and deletes it. It reads 16 languages. It only ever cuts, so it never adds anything to your code.
* **`onlydelete`** checks a cleanup that someone else made, such as a person, a script or an AI agent. It proves that the change only deletes whole pieces of code, so that no edited line can hide among hundreds of deleted ones. It reads the same 16 languages.

<p align="center">
  <img src="https://raw.githubusercontent.com/krishi-shah/onlydelete/main/docs/assets/demo.gif" alt="Animated demo in two parts. First, onlydelete clean deletes an unused function from a Python file and another from a TypeScript file. Then a cleanup deletes an unused function but also changes return user.is_admin to return True, and onlydelete rejects it." width="100%">
</p>

We tried the check on 44 merged pull requests from different Python projects that say they remove unused or dead code. Only Delete could prove it for 14 of them. The others also edited code, removed single lines inside a function, or changed files such as settings and documents. For those, it names the files that need a closer look. [bench/check.md](https://github.com/krishi-shah/onlydelete/blob/main/bench/check.md) has the results for the other languages.

## Quick start

Install it once. You need git and [uv](https://docs.astral.sh/uv/).

```text
uv tool install git+https://github.com/krishi-shah/onlydelete
```

Commit your work, go to the folder of your project, and run:

```text
onlydelete clean
```

It deletes the code right away and lists everything that it deleted. Before it writes a file, the check below has to accept the result. Then run your tests. If something is missing, this brings all of it back:

```text
git restore :/
```

| Command | What it does |
| --- | --- |
| `onlydelete clean` | Deletes the unused code in this folder |
| `onlydelete clean --dry-run` | Shows what it would delete, and changes nothing |
| `onlydelete clean --app` | Also deletes unused public code, because no other project uses yours |
| `onlydelete` | Checks your current work, committed or not |
| `onlydelete my-branch` | Checks the commits of another branch |
| `onlydelete v1.0 v1.1` | Checks everything between two commits, tags or branches |

## What `clean` deletes

| Language | Unused code that it finds |
| --- | --- |
| Python | Functions, classes, methods, constants, imports |
| JavaScript, TypeScript | Functions, classes, types, constants, private methods, imports |
| Go | Functions, types, constants, private methods, and the imports that are left over |
| Rust | Functions, methods, types, constants |
| Java | Private methods, private classes, private constants, imports |
| C# | Private methods and constants |
| PHP | Private methods and constants, imports |
| Kotlin | Private functions and classes, imports |
| C, C++ | Static functions |
| Ruby, Scala, Swift | Private methods |
| Bash, Lua | Functions that only their own script can use |

Code counts as unused if its name is written nowhere else in the project. A name in a comment, a string, a template or a settings file counts as a use. For code that only its own file can reach, uses in that file count, and so do names in quotes anywhere else. Code that is only used by other unused code goes too.

When something could still use the code without writing its name, it stays. Examples are code with a decorator or an annotation, the public names of a library, plugins, tests, generated files, the constants in Python settings files, and anything that a comment calls deprecated. To see what stayed and why, add `--dry-run --json`.

To keep more, add this to `pyproject.toml`, or put the two settings into a file named `onlydelete.toml`:

```toml
[tool.onlydelete]
keep = ["shop.api.*"]
exclude = ["legacy/"]
```

**No tool can be sure that code is unused.** We tried `clean` on real projects and read what it deleted. [bench/clean.md](https://github.com/krishi-shah/onlydelete/blob/main/bench/clean.md) has the results, including the mistakes that we found and fixed.

## Check a cleanup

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
      - uses: krishi-shah/onlydelete@v0.7.0
```

The list of removed names appears in the summary of the run. For other events, set the inputs `base` and `head`. If the checkout is not in the workspace folder, set `path`.

Keep it in a job of its own, so that no code from the pull request runs before it. A pull request can also change the workflow file itself, so look at any change under `.github` by hand.

## How the check works

1. It reads both versions of every changed file. It never runs your code, and it never changes your files.
2. It looks for a way to turn the old file into the new one by copying lines byte for byte and skipping whole units. If there is none, the change is rejected. A deleted file counts as one whole unit. An import line may be written again, but only with fewer names.
3. It compares the syntax trees, so the code that is left must still be read in the same way.
4. It checks that a removed name does not get its value from somewhere else in the same file.

An edited constant, a deleted `not`, an added `pass`, a new or renamed file and reformatted code are all rejected. Blank lines beside a removed unit may go with it, and so may the comments that touch a removed function, class or constant.

Step 4 matters because deleting a line can change a value. Without the last line of this file, `TIMEOUT` is 10 again, so that deletion is rejected:

```python
TIMEOUT = 10
TIMEOUT = 60
```

Other languages have traps of their own, and the check knows these:

* Without `void save(int id)`, a call can end up in `void save(long id)`. So one of several functions with the same name cannot go alone.
* Without a method that is marked `override`, the one from the parent class runs.
* An attribute, a decorator or a comment such as `// @ts-ignore` would move on to the next function, so it has to go too.
* Without the function above it, the text `"use strict"` can become a directive.
* In a group of Go constants with `iota`, removing one line changes the values below it.

## Limits

* `clean` can be wrong. It cannot see uses in other projects, in files that git ignores, or in names that a program puts together while it runs. Run your tests after it.
* `clean` misses things on purpose. It does not look for unused files, variables inside functions or unused CSS, and it does not read Vue, Svelte, Dart and some other languages. It tells you which files it could not read.
* The check does **not** tell you whether the deleted code was unused. Deleting a live security check, a setting, a test or a license passes too, so read the list of removed names. Static analysis and tests cannot prove that for Python, because reflection, plugins and outside callers can always exist.
* The check looks at one file at a time. A removed name can still get a value from elsewhere, for example a method from a base class, or a function from a star import.
* A constant is one name at the top level of a file that gets plain data, such as `LIMIT = 60 * 60`. Anything that calls a function or reads another name is rejected, and so are class attributes and names such as `__all__`.
* It rejects some changes that may be fine but that it cannot prove, such as any constant in a file with a star import.
* The check rejects a file if its parser cannot read all of it. In C and C++ that is common, because of macros. `clean` leaves such files alone too.
* Outside these 16 languages, such as in JSON or CSS, a file can be deleted as a whole, but a change inside it is rejected.
* In languages other than Python, a name that is still written in the same file counts as used, so the check can reject a deletion that is fine.
* It reads Python code with the Python version that it runs on. If your code uses newer syntax, install it with a newer Python: `uv tool install --python 3.14 ...`

## Similar tools

[docs/competitors.md](https://github.com/krishi-shah/onlydelete/blob/main/docs/competitors.md) covers similar tools.

## Development

```text
git clone https://github.com/krishi-shah/onlydelete
cd onlydelete
uv sync
uv run pytest -q
```

Found a change that Only Delete accepts but should not? That is the most serious bug this project can have. Please [open an issue](https://github.com/krishi-shah/onlydelete/issues) with the code before and after.

## License

[MIT](https://github.com/krishi-shah/onlydelete/blob/main/LICENSE)
