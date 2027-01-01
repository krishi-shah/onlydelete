# Only Delete

> The AI that makes your codebase smaller.

**Early development. Not usable yet.** The command line tool installs, but it cannot find or delete anything so far.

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
