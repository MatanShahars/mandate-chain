# Contributing

1. Fork, branch, keep the library dependency-free (Python stdlib only).
2. Add tests first: `python3 -m unittest discover -s tests -v`
3. Run the demo: `python3 -m mandate_chain`
4. Open a PR describing the guarantee added or strengthened.

## Quality gates

The library is stdlib-only; lint and type-check tools are dev-only
extras. Install them once:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

Then run all three gates before opening a PR (CI runs the same):

```sh
python3 -m unittest discover -s tests -v   # behavior
ruff check mandate_chain tests             # lint
ruff format --check mandate_chain tests    # formatting (run `ruff format` to fix)
mypy mandate_chain                         # types (mandate_chain/ only)
```

`mypy` runs on `mandate_chain/` only; `tests/` are linted but not
type-checked.

Guarantee changes (narrowing rules, verification, compensation) need a
test that fails without the change. Security-sensitive PRs: please open
a private issue first.
