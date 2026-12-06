# Codegen

Generates `bw_serve_client/_generated/` from the patched spec in
`upstream/vault-management-api-fixed.json`. The package is generated, never
edited by hand.

| File | What it is |
|------|------------|
| `generate.py` | Writes the three generated modules, below. |
| `snippets/` | The fixed text written into them, read at run time. |

| Snippet | What it is |
|---------|------------|
| `header.txt` | The module docstring every generated module opens with: as is for `models.py` (`custom-file-header-path`), with its first line swapped for the module's summary elsewhere. |
| `route-types.txt` | The imports and the `Parameter` and `Route` dataclasses at the top of `routes.py`. |
| `route.txt` | One `Route(...)` entry in `ROUTES`, with a `{name}` slot per field. |

| Generated module | What it holds |
|------------------|---------------|
| `models.py` | The pydantic 2 models, by [datamodel-code-generator][dcg], with its settings in `pyproject.toml` under `[tool.datamodel-codegen]`, among them a path and a query parameter model per route (*Parameter models*, below). |
| `routes.py` | `ROUTES`: one `Route` per operation in the spec, with its method, path, parameters, summary, description and tags. |
| `__init__.py` | Re-exports both. |

Each module defines `__all__`. The package root, `bw_serve_client`,
re-exports every model from `models.__all__`, so no list of model names is
kept by hand.

To regenerate, run this from the repository root:

```bash
poetry run python pipeline.py build
```

It applies the spec fixes, runs `generate.py`, and formats the result with
the pre-commit fix config's formatters. A second run changes nothing. CI
runs it on every pull request and fails if anything it writes differs from
what is committed. See `upstream/README.md` for the rest of the pipeline.

## Parameter models

Decided on #112: each route gets a model for its path parameters and a model
for its query parameters, named after the route the way the generator names
its own models. `DELETE /object/item/{id}` has
`ObjectItemIdDeletePathParameters` (`id`) and
`ObjectItemIdDeleteQueryParameters` (`permanent`). A route with no parameters
in a location has no model for it.

The generator emits only one model per route, mixing both locations or
holding the query alone. So `pyproject.toml` leaves out its `parameters`
scope, and `generate.py` hands it a copy of the spec with an object schema
added per route and location, titled with the model name. Two cases stop the
build:

- A model name that a spec schema or another route already has.
- A parameter with no `schema`, such as one typed by `content`.

`model_name()` in `generate.py` copies the generator's naming rule, since the
generator's own is private. So before generating, `generate.py` has the
installed generator, with the settings in `pyproject.toml`, name a model for
every route in the patched spec. If any name differs from `model_name()`,
the build stops and names both. CI's generated-code check runs the build,
so a generator upgrade that changes the rule fails there instead of renaming
the models silently (#173). The check runs in the build rather than in the
test suite because the test environments do not install the generator.

Each parameter model is a class of its own. With `reuse-model`, the
generator made a model whose fields matched an earlier one a subclass of it,
whatever route or location that was:
`DeviceApprovalOrganizationIdGetPathParameters` subclassed
`ObjectOrgCollectionPostQueryParameters`. Validation was still per
route, but the hierarchy read as if the routes were related. The option
scopes reuse only by file, not by location, and only parameter models were
reused, so `pyproject.toml` turns it off (#173). Each parameter model now
repeats its fields, and six root models the reuse left unused (`IdSchema`
and the like) are no longer generated. To restore the old behaviour, set
`reuse-model = true` and rebuild; `tests/test_generated.py` then fails on
the subclasses.

Header and cookie parameters get no model, as the generator gives them none.
The patched spec has none today. When it
does, `generate.py` prints one warning per parameter on stderr, naming the
route, and `pipeline.py build` shows it; the build still succeeds (#173).

## Optional fields

Decided on #90: a field the spec does not list as `required` defaults to
`None`, so a caller leaves it out and a response that omits it still parses.
`pyproject.toml` once set `strip-default-none`, which made every nullable
field required: `StatusSchema.model_validate({"success": True})` failed on
the missing `data`. That setting was removed (#92), and
`tests/test_generated.py` (`TestOptionalFields`) pins it for a response
model, `LockUnlockDataSchema`, and a request model, `ItemTemplateSchema`, and
checks that a required field stays required.

## Model strictness

Decided on #22 (2026-10-31): what a generated model does with a field it does
not know depends on which way the data flows.

| Model | Unknown fields | Why |
|-------|----------------|-----|
| Request (what a caller sends) | Rejected (`extra="forbid"`) | A misspelled field fails at the caller, not silently at the server. |
| Response (what `bw serve` returns) | Ignored (`extra="ignore"`) | A field Bitwarden adds upstream never breaks a caller that does not use it. |

`pyproject.toml` sets `forbid` for every model. `generate.py` finds the models
only responses use, by walking each operation's responses in the spec, and
passes the generator a per-model `ignore` for each. Two cases stop the build
rather than guess:

- A model that both a request and a response use, since #22 does not decide
  it.
- A response model the generator did not produce, since its override would
  silently do nothing.

`RootModel` classes take no `extra` setting.

## Hidden custom fields

A hidden custom field (`type` 1) holds a secret, but a spec `format` cannot
depend on a sibling field's value (#127). So two spec fixes type the `value`
of `FieldSchema` and `FieldResponseSchema` as `str | SecretStr`, and
`base-class-map` in `pyproject.toml` gives both models the hand-written base
`CustomField` (in `bw_serve_client/_custom_field.py`), whose validator wraps a
hidden field's value in `SecretStr`. The base must not import the generated
models, since they import it.

[dcg]: https://github.com/koxudaxi/datamodel-code-generator
