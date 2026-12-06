# Documentation

The written docs for `bw-serve-client`, a Python client for the HTTP API
that the Bitwarden CLI's `bw serve` provides. The installation and quick
start pages, the tutorials and the API reference, generated from the
docstrings, are published at [harleypig.github.io/bw-serve-client][pages].

## Using the library

- [When to use it][when] — whether this library fits what you are building.
- [Installation][install] — the package from git, and a running `bw serve`.
- [Quick start][quick] — reading and writing the vault, and handling
  errors.
- [Examples][examples] — one runnable script per resource class.
- [Tutorials and troubleshooting][guides] — on the docs site.
- [API architecture][arch] — every resource class, its methods and the
  routes they call.

## Working on the library

- [Development setup][dev] — install, test, lint and build the docs.
- [Contributing][contrib] — issues, pull requests and releases.
- [Update pipeline][pipeline] — how `pipeline.py` detects upstream
  changes and regenerates the models.
- [Releasing][releasing] — cutting a version, the release workflow, and
  publishing to PyPI.
- [Security review][security] — credential handling, defaults and
  transport, reviewed 2026-11-03, with its findings.

## Bitwarden

- [Bitwarden CLI][cli] — installing `bw`, logging in, and `bw serve`.
- [Vault Management API][vm-api] — Bitwarden's reference for the routes
  `bw serve` exposes.

[arch]: api-architecture.md
[cli]: https://bitwarden.com/help/cli/
[contrib]: developer/contributing.md
[dev]: development.md
[examples]: https://github.com/harleypig/bw-serve-client/tree/master/examples
[guides]: https://harleypig.github.io/bw-serve-client/#guides
[install]: user/installation.md
[pipeline]: developer/update-pipeline.md
[pages]: https://harleypig.github.io/bw-serve-client/
[quick]: user/quick-start.md
[releasing]: developer/releasing.md
[security]: developer/security-review.md
[vm-api]: https://bitwarden.com/help/vault-management-api/
[when]: when-to-use.md
