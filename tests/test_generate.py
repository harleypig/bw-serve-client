"""Tests for generating bw_serve_client/_generated/ (codegen/generate.py)."""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Callable, Dict, List, Set, TYPE_CHECKING

from _loader import load_tool
import pytest

generate = load_tool("codegen/generate.py", "_bw_test_generate_generate")
GENERATE_SOURCE = generate.ROOT / "codegen" / "generate.py"

if TYPE_CHECKING:
  from pytest_mock import MockerFixture

DANGLING = {"$ref": "#/components/parameters/gone"}
NAMELESS = {"in": "query"}

LONG = "Lock your vault. This action will destroy the session key required to authorize requests to most endpoints, " * 3


def spec() -> Dict[str, Any]:
  """Build a small spec: a request-only schema and response-only ones.

  The response-only schemas are reached both by ref and inline.

  Returns:
      Dict[str, Any]: The spec.
  """
  return {
    "paths": {
      "/object/folder": {
        "post": {
          "summary": "Add a folder.",
          "description": LONG,
          "requestBody": {
            "content": {
              "application/json": {
                "schema": {
                  "$ref": "#/components/schemas/folder"
                }
              }
            }
          },
          "responses": {
            "200": {
              "content": {
                "application/json": {
                  "schema": {
                    "$ref": "#/components/schemas/status"
                  }
                }
              }
            }
          },
        },
        "x-ignored": {},
      },
      "/object/folder/{id}": {
        "delete": {
          "parameters": [{
            "name": "id",
            "in": "path",
            "required": True,
            "schema": {
              "type": "string"
            }
          }, {
            "name": "force",
            "in": "query",
            "schema": {
              "type": "boolean"
            }
          }],
          "responses": {
            "200": {
              "content": {
                "application/json": {
                  "schema": {
                    "title": "DeletedSchema",
                    "properties": {
                      "ok": {
                        "type": "boolean"
                      }
                    }
                  }
                }
              }
            }
          },
        }
      },
    },
    "components": {
      "schemas": {
        "folder": {
          "title": "FolderSchema",
          "properties": {
            "name": {
              "type": "string"
            }
          }
        },
        "status": {
          "title": "StatusSchema",
          "properties": {
            "data": {
              "title": "StatusDataSchema",
              "properties": {
                "template": {
                  "$ref": "#/components/schemas/status"
                }
              }
            }
          },
        },
      }
    },
  }


def run_module(source: str) -> Dict[str, Any]:
  """Execute generated source and return its namespace.

  Arguments:
      source: The module's source.

  Returns:
      Dict[str, Any]: The module's globals.
  """
  with tempfile.TemporaryDirectory() as scratch:
    path = Path(scratch) / "generated_under_test.py"
    path.write_text(source, encoding="utf-8")
    found = importlib.util.spec_from_file_location(path.stem, path)
    assert found is not None
    assert found.loader is not None
    module = importlib.util.module_from_spec(found)

    # dataclasses looks the defining module up in sys.modules.
    sys.modules[path.stem] = module
    try:
      found.loader.exec_module(module)

    finally:
      del sys.modules[path.stem]

  return module.__dict__


class TestResponseModels:
  """Which models ignore unknown fields."""

  def test_only_response_models_are_named(self: TestResponseModels) -> None:
    """Response schemas, by ref, nested and inline, are named.

    Request schemas are not.
    """
    assert generate.response_models(spec()) == ["DeletedSchema", "StatusDataSchema", "StatusSchema"]

  def test_untitled_response_object_stops_generation(self: TestResponseModels) -> None:
    """A response object with no title gets a name no override can match."""
    untitled = spec()
    del untitled["paths"]["/object/folder/{id}"]["delete"]["responses"]["200"]["content"]["application/json"]["schema"]["title"]

    with pytest.raises(generate.GenerateError, match="no title.*ok"):
      generate.response_models(untitled)

  def test_shared_model_stops_generation(self: TestResponseModels) -> None:
    """A model a request and a response both use has no answer under #22."""
    shared = spec()
    shared["paths"]["/object/folder"]["post"]["responses"]["200"]["content"]["application/json"]["schema"] = {
      "$ref": "#/components/schemas/folder"
    }

    with pytest.raises(generate.GenerateError, match="FolderSchema"):
      generate.response_models(shared)


class TestRoutes:
  """The route list module."""

  def test_every_operation_becomes_a_route(self: TestRoutes) -> None:
    """Method, path, parameters, summary and description carry over.

    They keep the spec's order.
    """
    namespace = run_module(generate.render_routes(spec()))

    routes = namespace["ROUTES"]
    parameter = namespace["Parameter"]
    assert [(route.method, route.path) for route in routes] == [("POST", "/object/folder"), ("DELETE", "/object/folder/{id}")]
    assert routes[0].summary == "Add a folder."
    assert routes[1].summary == ""
    assert routes[1].parameters == (parameter("id", "path", True), parameter("force", "query", False))
    assert namespace["__all__"] == ["Parameter", "Route", "ROUTES"]

  def test_long_text_round_trips(self: TestRoutes) -> None:
    """A description split across literals is the spec's text exactly."""
    source = generate.render_routes(spec())

    assert run_module(source)["ROUTES"][0].description == LONG
    assert max(len(line) for line in source.splitlines()) <= 132

  @pytest.mark.parametrize(
    "text", ["", "short", LONG, "a" * 300, "line one\nline two " * 20, "a\tb " * 40, "\n" * 100, "it's \\ \"q\" " * 30]
  )
  def test_literal_is_exact_and_fits(self: TestRoutes, text: str) -> None:
    """Any string, tabs and escapes too, evaluates back to itself.

    This holds for literals that fit.
    """
    source = generate.literal(text, "    ")

    assert ast.literal_eval(source.strip()) == text
    assert max(len(line) for line in source.splitlines()) <= generate.CHUNK + len("      ")

  def test_splits_between_words(self: TestRoutes) -> None:
    """Text of short words, escapes included, splits only at whitespace."""
    chunks = generate._chunks("it's \\ \"q\" " * 30)  # noqa: SF01 - the splitting rule is what is under test.

    assert len(chunks) > 1
    assert all(chunk.endswith(" ") for chunk in chunks[:-1])


class TestParameters:
  """Parameters from the path and the operation, with references resolved."""

  def test_path_level_and_references(self: TestParameters) -> None:
    """Path parameters come first, and a reference resolves.

    The operation's own parameter replaces a same-named one.
    """
    raw = spec()
    item = raw["paths"]["/object/folder/{id}"]
    item["parameters"] = [{"name": "id", "in": "path", "description": "old"}, {"$ref": "#/components/parameters/session"}]
    raw["components"]["parameters"] = {"session": {"name": "session", "in": "header", "required": True}}

    found = generate.parameters(raw, "/object/folder/{id}", item["delete"])

    assert [(p["name"], p["in"], p.get("required")) for p in found] == [("id", "path", True), ("session", "header", True),
                                                                        ("force", "query", None)]

  @pytest.mark.parametrize(("parameter", "message"), [(DANGLING, "does not resolve"), (NAMELESS, "no name or location")])
  def test_bad_parameter_stops_generation(self: TestParameters, parameter: Dict[str, Any], message: str) -> None:
    """A dangling reference or nameless parameter is a named error.

    It is not a crash.
    """
    raw = spec()
    raw["paths"]["/object/folder/{id}"]["parameters"] = [parameter]

    with pytest.raises(generate.GenerateError, match=message):
      generate.render_routes(raw)


class TestParameterModels:
  """One path model and one query model per route (#112)."""

  @pytest.mark.parametrize(("method", "path", "expected"), [
    ("delete", "/object/item/{id}", "ObjectItemIdDeletePathParameters"),
    (
      "post", "/device-approval/{organizationId}/approve/{request-id}",
      "DeviceApprovalOrganizationIdApproveRequestIdPostPathParameters"
    ),
    ("get", "/list/object/items", "ListObjectItemsGetPathParameters"),
  ])
  def test_model_name_follows_the_generator(self: TestParameterModels, method: str, path: str, expected: str) -> None:
    """Names camel-case the path's words and keep each word's own capitals."""
    assert generate.model_name(method, path, "PathParameters") == expected

  def test_route_with_both_kinds_gets_two_models(self: TestParameterModels) -> None:
    """The path id and query flag land in separate schemas.

    Each is titled with its model name.
    """
    built = generate.parameter_schemas(spec())

    assert built == {
      "ObjectFolderIdDeletePathParameters": {
        "type": "object",
        "title": "ObjectFolderIdDeletePathParameters",
        "properties": {
          "id": {
            "type": "string"
          }
        },
        "required": ["id"],
      },
      "ObjectFolderIdDeleteQueryParameters": {
        "type": "object",
        "title": "ObjectFolderIdDeleteQueryParameters",
        "properties": {
          "force": {
            "type": "boolean"
          }
        },
        "required": [],
      },
    }

  def test_other_locations_get_no_model(self: TestParameterModels) -> None:
    """A header parameter is in neither model; the generator drops it."""
    raw = spec()
    raw["paths"]["/object/folder/{id}"]["delete"]["parameters"].append({"name": "session", "in": "header", "schema": {}})

    built = generate.parameter_schemas(raw)

    assert all("session" not in schema["properties"] for schema in built.values())

  def test_skipped_parameters_are_named(self: TestParameterModels) -> None:
    """Header and cookie parameters are listed with their route (#173).

    Path and query ones are not.
    """
    raw = spec()
    raw["paths"]["/object/folder/{id}"]["delete"]["parameters"] += [
      {
        "name": "session",
        "in": "header",
        "schema": {}
      },
      {
        "name": "theme",
        "in": "cookie",
        "schema": {}
      },
    ]

    assert generate.skipped_parameters(spec()) == []
    assert generate.skipped_parameters(raw) == [
      "DELETE /object/folder/{id}: header parameter session",
      "DELETE /object/folder/{id}: cookie parameter theme",
    ]

  def test_taken_name_stops_generation(self: TestParameterModels) -> None:
    """A spec schema named like a parameter model would be replaced.

    The replacement would be silent.
    """
    raw = spec()
    raw["components"]["schemas"]["ObjectFolderIdDeleteQueryParameters"] = {"type": "object"}

    with pytest.raises(generate.GenerateError, match="ObjectFolderIdDeleteQueryParameters is already taken"):
      generate.parameter_schemas(raw)

  def test_parameter_without_schema_stops_generation(self: TestParameterModels) -> None:
    """A parameter typed by content, not schema, is a named error.

    It is not a KeyError.
    """
    raw = spec()
    del raw["paths"]["/object/folder/{id}"]["delete"]["parameters"][1]["schema"]

    with pytest.raises(generate.GenerateError, match="a query parameter has no schema"):
      generate.parameter_schemas(raw)


class TestCheckModelNames:
  """The generator names each route's models as model_name() does.

  See #173.
  """

  def generator(self: TestCheckModelNames, names: Callable[[Dict[str, Any]], List[str]], code: int = 0) -> Any:
    """Stand in for datamodel-code-generator, writing a class per given name.

    Arguments:
        names: Gives the class names from the probe spec it was handed.
        code: The exit code to return.

    Returns:
        Any: A replacement for subprocess.run.
    """

    def run(args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
      assert kwargs["cwd"] == generate.ROOT
      assert args[args.index("--openapi-scopes") + 1:] == ["paths", "parameters"]
      probe = json.loads(Path(args[args.index("--input") + 1]).read_text(encoding="utf-8"))
      classes = "".join(f"class {name}:\n  pass\n\n\n" for name in names(probe))
      Path(args[args.index("--output") + 1]).write_text(classes, encoding="utf-8")
      return subprocess.CompletedProcess(args, code, "", "boom" if code else "")

    return run

  @staticmethod
  def expected(probe: Dict[str, Any]) -> List[str]:
    """Name each probe route's model the way model_name() does.

    Arguments:
        probe: The spec handed to the generator.

    Returns:
        List[str]: The names.
    """
    return [generate.model_name(method, path, "ParametersQuery") for path, item in probe["paths"].items() for method in item]

  def test_matching_names_pass(self: TestCheckModelNames, mocker: MockerFixture) -> None:
    """Names that agree for every route raise nothing, in one run."""
    run = mocker.patch.object(generate.subprocess, "run", side_effect=self.generator(self.expected))

    generate.check_model_names(spec())  # act

    assert run.call_count == 1

  @staticmethod
  def renamed(probe: Dict[str, Any]) -> List[str]:
    """Name the probe's models as a generator with another rule would.

    Arguments:
        probe: The spec handed to the generator.

    Returns:
        List[str]: The names, ``Folder`` shortened to ``Fold``.
    """
    return [name.replace("Folder", "Fold") for name in TestCheckModelNames.expected(probe)]

  def test_renamed_model_stops_generation(self: TestCheckModelNames, mocker: MockerFixture) -> None:
    """A generator naming routes differently stops the build.

    The error names both sets.
    """
    mocker.patch.object(generate.subprocess, "run", side_effect=self.generator(self.renamed))

    with pytest.raises(generate.GenerateError, match="it gives ObjectFolderIdDeleteParametersQuery.*ObjectFoldIdDelete"):
      generate.check_model_names(spec())

  def test_generator_failure_stops_generation(self: TestCheckModelNames, mocker: MockerFixture) -> None:
    """A failing generator is an error carrying its output."""
    mocker.patch.object(generate.subprocess, "run", side_effect=self.generator(self.expected, code=1))

    with pytest.raises(generate.GenerateError, match="exited 1: boom"):
      generate.check_model_names(spec())


class TestInit:
  """The package's __init__.py."""

  def test_reexports_models_and_routes(self: TestInit) -> None:
    """Every model and the route list are imported and listed in __all__."""
    source = generate.render_init(["FolderSchema", "StatusSchema"])

    assert "from .models import FolderSchema\n" in source
    assert "from .routes import ROUTES\n" in source
    assert source.endswith('__all__ = ["FolderSchema", "StatusSchema", "Parameter", "Route", "ROUTES"]\n')

  def test_name_clash_stops_generation(self: TestInit) -> None:
    """A model named like a route list export would shadow it."""
    with pytest.raises(generate.GenerateError, match="Route"):
      generate.render_init(["Route"])


class TestGenerateModels:
  """Running the generator and adding __all__."""

  @pytest.fixture
  def models(self: TestGenerateModels, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the models module into a temporary directory."""
    path = tmp_path / "models.py"
    monkeypatch.setattr(generate, "MODELS", path)
    return path

  def generator(self: TestGenerateModels, models: Path, code: int = 0) -> Any:
    """Stand in for datamodel-code-generator, writing two classes.

    Arguments:
        models: Where the generator writes.
        code: The exit code to return.

    Returns:
        Any: A replacement for subprocess.run.
    """

    def run(args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
      assert kwargs["cwd"] == generate.ROOT
      handed = json.loads(Path(args[args.index("--input") + 1]).read_text(encoding="utf-8"))
      assert {"folder", "ObjectFolderIdDeletePathParameters",
              "ObjectFolderIdDeleteQueryParameters"} <= set(handed["components"]["schemas"])
      template = Path(args[args.index("--extra-template-data") + 1]).read_text(encoding="utf-8")
      models.write_text(f"# {template}\nclass FolderSchema:\n  pass\n\n\nclass StatusSchema:\n  pass\n", encoding="utf-8")
      return subprocess.CompletedProcess(args, code, "", "boom" if code else "")

    return run

  def test_overrides_reach_the_generator_and_all_is_added(self: TestGenerateModels, models: Path, mocker: MockerFixture) -> None:
    """The ignore overrides are passed, and __all__ lists the classes.

    The classes are listed in order.
    """
    mocker.patch.object(generate.subprocess, "run", side_effect=self.generator(models))

    names = generate.generate_models(spec(), ["StatusSchema"])

    source = models.read_text(encoding="utf-8")
    assert names == ["FolderSchema", "StatusSchema"]
    assert """{"StatusSchema": {"config": {"extra": "'ignore'"}}}""" in source
    assert source.endswith('\n\n__all__ = ["FolderSchema", "StatusSchema"]\n')

  def test_override_for_a_missing_model_stops_generation(self: TestGenerateModels, models: Path, mocker: MockerFixture) -> None:
    """A response title with no generated class: its override did nothing."""
    mocker.patch.object(generate.subprocess, "run", side_effect=self.generator(models))

    with pytest.raises(generate.GenerateError, match="GoneSchema"):
      generate.generate_models(spec(), ["GoneSchema"])

  def test_generator_failure_stops_generation(self: TestGenerateModels, models: Path, mocker: MockerFixture) -> None:
    """A failing generator is an error carrying its output."""
    mocker.patch.object(generate.subprocess, "run", side_effect=self.generator(models, code=1))

    with pytest.raises(generate.GenerateError, match="exited 1: boom"):
      generate.generate_models(spec(), [])


class TestMain:
  """The command line."""

  def test_error_exits_1(
    self: TestMain, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
  ) -> None:
    """A spec that cannot be read exits 1 and says why."""
    monkeypatch.setattr(generate, "PATCHED_SPEC", tmp_path / "missing.json")

    assert generate.main() == 1
    assert "generate: error:" in capsys.readouterr().err

  def test_skipped_parameter_is_reported(
    self: TestMain, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
  ) -> None:
    """A header parameter is reported on stderr (#173).

    Generation still succeeds.
    """
    raw = spec()
    raw["paths"]["/object/folder/{id}"]["delete"]["parameters"].append({"name": "session", "in": "header", "schema": {}})
    (tmp_path / "spec.json").write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(generate, "PATCHED_SPEC", tmp_path / "spec.json")
    monkeypatch.setattr(generate, "PACKAGE", tmp_path)
    monkeypatch.setattr(generate, "ROUTES", tmp_path / "routes.py")
    monkeypatch.setattr(generate, "INIT", tmp_path / "__init__.py")
    mocker.patch.object(generate, "check_model_names")
    mocker.patch.object(generate, "generate_models", return_value=["FolderSchema"])

    assert generate.main() == 0
    assert capsys.readouterr().err == "generate: warning: no model for DELETE /object/folder/{id}: header parameter session\n"


def _docstrings(tree: ast.Module) -> Set[int]:
  """Collect the ids of the module, class and function docstring nodes.

  Arguments:
      tree: The parsed module.

  Returns:
      Set[int]: The ``id`` of each docstring's constant node.
  """
  found: Set[int] = set()

  for node in [tree, *ast.walk(tree)]:
    if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
      first = node.body[0]
      if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        found.add(id(first.value))

  return found


def _header_rest(source: str) -> str:
  """Drop a module's first line, its docstring summary, keep the rest.

  Arguments:
      source: The module's source.

  Returns:
      str: Everything after the summary line, up to and including the
          closing quotes.
  """
  rest = source.split("\n", 1)[1]
  return rest[:rest.index('"""') + 3]


class TestSnippets:
  """The fixed text generate.py writes lives in codegen/snippets/ (#91)."""

  def test_no_multiline_literal_in_generate(self: TestSnippets) -> None:
    """Multi-line text to write belongs in a snippet file.

    Docstrings are not written.
    """
    tree = ast.parse(GENERATE_SOURCE.read_text(encoding="utf-8"))
    docstrings = _docstrings(tree)

    multiline = [
      node.lineno
      for node in ast.walk(tree)
      if (isinstance(node, ast.JoinedStr) or isinstance(node, ast.Constant) and isinstance(node.value, str)) and
      id(node) not in docstrings and node.end_lineno != node.lineno
    ]

    assert multiline == []

  def test_every_snippet_is_used(self: TestSnippets) -> None:
    """Each snippet file is read or named, so none goes stale.

    generate.py reads it or pyproject.toml names it.
    """
    users = GENERATE_SOURCE.read_text(encoding="utf-8") + (generate.ROOT / "pyproject.toml").read_text(encoding="utf-8")
    snippets = sorted(path.name for path in generate.SNIPPETS.iterdir() if path.is_file())

    assert snippets
    assert [name for name in snippets if name not in users] == []

  def test_generated_modules_share_the_header(self: TestSnippets) -> None:
    """The three committed modules carry header.txt below their summary."""
    expected = _header_rest(generate.snippet("header.txt"))

    for module in (generate.MODELS, generate.ROUTES, generate.INIT):
      assert _header_rest(module.read_text(encoding="utf-8")) == expected, module.name

  def test_header_swaps_the_summary(self: TestSnippets) -> None:
    """The rendered header is a docstring opening with the given summary."""
    rendered = generate.header("A summary.")

    assert rendered.startswith('"""A summary.\n\n')
    assert ast.literal_eval(rendered).startswith("A summary.")

  def test_header_without_a_docstring_stops_generation(self: TestSnippets, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A header file that does not open a docstring is a named error."""
    (tmp_path / "header.txt").write_text("# not a docstring\n", encoding="utf-8")
    monkeypatch.setattr(generate, "SNIPPETS", tmp_path)

    with pytest.raises(generate.GenerateError, match="header.txt"):
      generate.header("A summary.")
