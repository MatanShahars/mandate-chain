# Contributing

1. Fork, branch, keep the library dependency-free (Python stdlib only).
2. Add tests first: `python3 -m unittest discover -s tests -v`
3. Run the demo: `python3 -m mandate_chain`
4. Open a PR describing the guarantee added or strengthened.

Guarantee changes (narrowing rules, verification, compensation) need a
test that fails without the change. Security-sensitive PRs: please open
a private issue first.
