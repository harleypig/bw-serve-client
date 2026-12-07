# Coding Conventions

**Version:** v1.0.0

Repository-specific overrides for `bw-serve-client`. General style rules
live in the global `code-style.md`; Python conventions and toolchain live
in the global `python.md`.

**Precedence:** This file > global `python.md` > global `code-style.md` >
global `CLAUDE.md`.

## Formatter

This repo formats with **ruff** (`ruff format`), configured in
`pyproject.toml` under `[tool.ruff]` and `[tool.ruff.format]`:

- `indent-width = 2`
- `line-length = 132`
- `target-version = "py310"`
- `quote-style = "preserve"`: string quotes are left as written. The code
  base mixes them (mostly double in hand-written code, mostly single in
  what the generator emits), and yapf never changed them, so neither
  `double` nor `single` could be adopted without rewriting hundreds of
  lines. Every triple-quoted string, docstrings included, uses double
  quotes.

Everything else is ruff's default style: a trailing comma on every
exploded collection or call, and a collection exploded one item per line
when it ends in a trailing comma (the "magic trailing comma").
To keep a short collection exploded, end it with a comma. Imports are
sorted by ruff's isort rules (`I`), set to isort's google profile: one
import per line, except from `typing` and `collections.abc`, sorted
within sections. `# fmt: off` / `# fmt: on` (and the older
`# yapf: disable` / `# yapf: enable`) fence code the formatter must
leave alone.

`line-length = 132` applies to **code lines only**, and the formatter
treats it as a target rather than a hard limit. Comments still wrap at 78
columns per the global `code-style.md`, which the `check-wrap` hook
enforces; widen a comment past 78 only when absolutely needed (e.g., an
unbreakable URL or a long literal that would mislead if split).

The one standing exception is separator comment lines: thin (`# ---…`)
and thick (`####…`) separators run to column 79, at every indent.

`pydocstringformatter` still formats docstrings, after ruff: ruff does
not rewrap or restructure docstrings.

### Why ruff, and what moving to it cost

Measured on 2026-12-06 against the yapf + isort + flake8 stack it
replaced (ruff 0.17.6; 79 Python files, 27,052 lines):

- **Churn.** The one-time reformat changed 2,356 lines (1,207 added,
  1,149 removed) in 55 files. 532 of those are in the generated package;
  the hand-written code took 1,824 changed lines in 52 files, about 8% of
  its 24,153 lines. With ruff's default double quotes it would have been
  4,570 lines (2,254 generated, 2,316 hand-written); preserving quotes is
  most of the difference. The kinds: exploded calls and collections gain
  a trailing comma, yapf's half-split dict arguments collapse to one
  line, long inline lists explode one item per line, and a slice with a
  complex bound gets spaces around the colon
  (`base_url[len(UNIX_SCHEME) :]`). Deeply nested literals in tests that
  would have collapsed onto one long line were kept one item per line
  with trailing commas.
- **Speed.** The format and lint hooks went from about 6.4 s to 3.1 s
  per `pre-commit run --all-files` (median of five warm runs each, every
  hook including pre-commit's own start-up of about 0.5 s). ruff itself
  checks and format-checks the tree in under 0.05 s; most of what is left
  is flake8.

## Linting

**ruff** (`ruff check`) is the main linter, configured under
`[tool.ruff.lint]`. It runs these rule sets, each the reimplementation
of a tool or flake8 plugin: `ANN` (flake8-annotations), `ARG`
(flake8-unused-arguments), `B` (flake8-bugbear, its B9 rules included),
`C4` (flake8-comprehensions), `C90` (mccabe, complexity 10), `D`
(pydocstyle, google convention), `E` and `W` (pycodestyle), `F`
(pyflakes), `I` (isort), `LOG` (flake8-logging), `PT`
(flake8-pytest-style), `RET` (flake8-return), `RSE` (flake8-raise), `S`
(flake8-bandit), `SIM` (flake8-simplify), `TC` (flake8-type-checking)
and `TRY` (tryceratops), plus `PLE0604` and `PLE0605` from its pylint
port. The ignore list and per-file ignores are in
`pyproject.toml`, each with its reason.

**flake8** stays, configured under `[tool.flake8]`, for the plugins ruff
has no equivalent for and that still earn their place. Its `select`
limits it to their codes, so it never repeats a ruff finding:

- `flake8-aaa` (`AAA`): tests follow Arrange-Act-Assert.
- `flake8-clean-block` (`CLB`): a blank line after an indented block,
  the house paragraph style.
- `flake8-docstrings-complete` (`DCO`): every argument, return and raise
  is documented. ruff's `D417` covers arguments only.
- `flake8-rst-docstrings` (`RST`): docstrings are valid reStructuredText,
  since Sphinx renders them.
- `pydoclint` (`DOC`): docstrings match signatures. ruff's `DOC` rules
  are preview-only.

ruff's `lint.external` lists those codes so their `# noqa` comments are
not read as unknown codes. `bandit` also still runs on its own, since
ruff's `S` rules are a partial port of it; a line it flags carries both
`# noqa: S…` and `# nosec B…`.

### Plugins and tools considered and declined

- **flake8-picky-parentheses**: declined. It flags parentheses the
  formatter adds or keeps (around a long lambda body, around a joined
  string), so the two fight; parentheses are the formatter's call.
- **flake8-annotations-complexity**: declined; no equivalent in ruff,
  and annotation depth has never been a problem here.
- **flake8-assertive**: declined; it checks `unittest` assert methods,
  and the suite uses plain pytest `assert`.
- **flake8-typing-imports**: declined; pyright, set to Python 3.10,
  already reports a `typing` name 3.10 does not have.
- **dlint** and **flake8-secure-coding-standard**: declined; ruff's `S`
  rules and bandit cover the same ground (`exec`, `pickle`, `subprocess`,
  `eval`).
- **flake8-encodings**: declined; nothing in ruff reimplements it, and
  ruff's `PLW1514` (`open` without an explicit encoding) is preview-only.
  Revisit when that rule is stable.
- **flake8-docstrings** and **pydocstyle**: replaced by ruff's `D` rules
  on the google convention, so docstring style has one configuration.
- **flake8-bandit**: adopted as ruff's `S` rules (see above).
- **flake8-dunder-all**: declined; nothing in ruff checks that a module
  defines `__all__`, and the package keeps one public surface, the
  `__all__` in `bw_serve_client/__init__.py`, which `tests/test_init.py`
  checks. A list in every module would be fourteen more to keep.
- **flake8-all-not-strings**: adopted as ruff's `PLE0604` and `PLE0605`
  (invalid objects in `__all__`), which pyflakes' `F822` complements.
- **pylint**: declined as a tool. ruff reimplements part of it (`PL`),
  and pyright plus the rule sets above cover what this code base needs.
- **yesqa**: covered by ruff's `RUF100` (unused `noqa`), not yet enabled.
  Its fix removes a whole comment, `# nosec` and reason included, and
  about a dozen `noqa` comments name codes only bandit or a disabled rule
  uses. Enabling it means sorting those out first.

## Type Checking

This repo uses `pyright` only, locally, in pre-commit and in CI. The
global `python.md` recommends `mypy` as a CI second pass, and this repo
declines it: pyright understands pydantic models natively, while mypy
needs the pydantic plugin, and two checkers that disagree on the same
code would double the suppressions to maintain.
