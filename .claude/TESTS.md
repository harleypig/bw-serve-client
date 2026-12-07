# Testing Strategy

**Version:** v1.0.0

Repository-specific testing notes for `bw-serve-client`. General Python
testing tools (pytest, pytest-mock, pytest-cov, tox) are described in
the global `python.md`.

**Precedence:** This file > global `python.md` > global `CLAUDE.md`.

## Layout

Current state:

```text
tests/
├── conftest.py          # Shared fixtures
├── fixtures/            # Recorded API payloads and their recorder
└── test_<module>.py     # One test file per source module
```

Each `bw_serve_client/<module>.py` SHOULD have a paired
`tests/test_<module>.py`. Shared fixtures go in `tests/conftest.py`;
recorded API payloads go in `tests/fixtures/`.

## What to Test

Per the API class contract in `WORKFLOW.md`, every API class MUST have
unit tests covering:

- Parameter validation (success and failure).
- Request body construction.
- Response parsing into pydantic models.
- HTTP status handling (success, 4xx, 5xx).
- No authentication header is sent: `bw serve` has no endpoint auth.
- Error path: how errors propagate through the injected error handler.

## Mocking

Use `pytest-mock` for any external call. Do not hit a live `bw serve`
instance from unit tests. Recorded fixtures in `tests/fixtures/` are the
source of truth for response shapes.

## Running

```bash
pytest                       # full suite
pytest tests/test_foo.py     # single file
pytest -k "auth"             # by keyword
pytest --cov=bw_serve_client # with coverage
tox                          # every env: py310–py314 and lint
tox -e py312                 # one Python version
tox -e lint                  # pre-commit check config
```

tox installs each env from the Poetry lockfile, so local runs match CI.
The test envs need Python 3.10–3.14 on `PATH`, and the lint env needs
3.12 (`uv python install 3.10 3.11 3.12 3.13` provides them).

## Examples Directory

Each public API surface MUST have a runnable example in `examples/`,
added in the same PR as the API. `tests/test_examples.py` compiles and
imports each example but never runs it, so examples MUST stay current;
update them when the public API changes.

## CI

`ci.yml` runs on every pull request and every push to `master`:

- **Tests**: `tox -e py` on each of Python 3.10–3.14.
- **Lint and type check**: `tox -e lint`, which runs the pre-commit check
  config (ruff, flake8, pyright, bandit and the rest).
- **Generated code is current**: `python pipeline.py build` must regenerate
  nothing and leave the tree clean, so `bw_serve_client/_generated/` never
  drifts from the patched spec and the generator.
- **CI gate**: runs after the three jobs above, even when one of them failed
  or was cancelled, and passes only when every one of them succeeded. It
  exists so that a branch rule can require one check whose name does not
  change when a Python version joins or leaves the test matrix. A new CI
  job is added to its `needs` list. A ruleset on `master` requires a pull
  request and a passing `CI gate` before anything merges, and blocks force
  pushes and deleting the branch; nobody bypasses it. `CI gate` is the only
  required check. The Dependency audit jobs are not required, since a newly
  published advisory fails them whatever the pull request changed; they
  still run and show on every pull request.

Coverage prints in the test log for reading; there is no threshold.
`pyright` is the only type checker. A `mypy` second pass is not run.

`security.yml` runs on every pull request, every push to `master` and
weekly:

- **Dependency audit**: `pip-audit` over every dependency group as exported
  from `poetry.lock`, on each of Python 3.10–3.14, since the lock pins
  different releases for different Pythons. A known vulnerability fails the
  job; an advisory with no fix for a supported Python is ignored by ID in
  the workflow, with the reason beside it.

Dependabot (`.github/dependabot.yml`) opens weekly update pull requests for
the Poetry dependencies, the workflow actions and the recorder image.

`docs.yml` builds and deploys the Sphinx docs separately.

`detect.yml` runs `python pipeline.py detect` weekly and on demand: exit 2
opens or updates one *Upstream change detected* issue, exit 1 fails the
run. `docs/developer/update-pipeline.md` describes it.

Every job in every workflow runs on `ubuntu-26.04`, named explicitly rather
than as `ubuntu-latest`, so a runner image move is a reviewed change to the
workflows instead of one that arrives unannounced. It is the image
`ubuntu-latest` already resolved to when it was pinned (2026-12-06). To
move, change every `runs-on` together and let CI prove the new image.
