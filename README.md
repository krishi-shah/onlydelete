# Only Delete

> The AI that makes your codebase smaller.

**Early development.** One command works today: `onlydelete verify`. Finding and deleting dead code is not built yet.

## Check that a cleanup only deletes

```text
uv tool install git+https://github.com/krishi-shah/onlydelete
onlydelete verify main my-cleanup-branch
```

Run it inside a git repository. It compares two commits and passes only if every change removes whole Python functions, classes, methods or imports. An edited line, a new file or a deleted `not` makes it exit with code 4, so it can guard a cleanup in CI. Add `--json` for a result that scripts can read.

It compares the two commits directly. If `main` has moved on since the branch started, use the commit where they split, which `git merge-base main my-cleanup-branch` prints.

It does **not** tell you whether the deleted code was unused. It also rejects changes that may be fine but that it cannot prove, such as deleting a whole file, removing a constant, or removing one name from a shared import line.

## Where this is going

Only Delete will be a command line tool that removes dead code from Python projects that use pytest and git. It is built around three promises:

* **It cannot add code.** A deterministic engine removes whole units, and an independent verifier rejects any result that contains something new.
* **It tests your tests.** It breaks nearby live code in a throwaway copy to see whether your suite notices. This is a small form of mutation testing, an established idea.
* **Every deletion can be reversed.** Each removal is its own commit, with its evidence attached.

## Limits

* Static analysis and tests cannot prove that Python code is unused. Reflection, plugins and outside callers can always exist. Only Delete gathers evidence, not proof.
* A run will execute your project's test suite, so only use it on code you trust.

## Development

```text
uv sync
uv run pytest -q
```

The full design is in [PLAN.md](PLAN.md).

## License

MIT
