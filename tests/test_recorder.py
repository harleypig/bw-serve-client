"""Tests for the fixture recorder's placeholder filling and payload writing.

The recorder itself needs Docker, so only the parts that do not are tested:
how a case's placeholders are filled from earlier responses, how a run's
payloads replace the ones on disk, and what the cleanup asks Docker to do.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
  from types import ModuleType

RECORDER = Path(__file__).resolve().parent / "fixtures" / "recorder" / "record.py"


def _load_recorder() -> ModuleType:
  """Load the recorder script by path, under a name no other module uses.

  Returns:
    The loaded module.
  """
  spec = importlib.util.spec_from_file_location("_bw_fixture_recorder", RECORDER)
  assert spec is not None
  assert spec.loader is not None
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)

  return module


record = _load_recorder()

FOLDER_ID = "3a84be8d-12e7-4223-98cd-ae0000eabdec"


def _case(name: str) -> object:
  """Return the recorder's case of that name.

  Args:
    name: The case name.

  Returns:
    The case.
  """
  return next(case for case in record.CASES if case.name == name)


# -----------------------------------------------------------------------------
class TestFill:
  """Placeholders are filled from kept values, or the case fails loudly."""

  def test_fills_path_placeholder(self: TestFill) -> None:
    """A path placeholder takes the value an earlier case kept."""
    path, data = record.fill(_case("folder-get"), {"folder_id": FOLDER_ID})  # act

    assert path == f"/object/folder/{FOLDER_ID}"
    assert data is None

  def test_fills_body_placeholder(self: TestFill) -> None:
    """A placeholder inside the JSON body is filled too."""
    _path, data = record.fill(_case("item-create"), {"folder_id": FOLDER_ID})  # act

    assert json.loads(data)["folderId"] == FOLDER_ID

  def test_sends_raw_body_as_written(self: TestFill) -> None:
    """A raw body is not treated as a template, so its braces survive."""
    _path, data = record.fill(_case("folder-create-malformed-json"), {})  # act

    assert data == "{not json"

  @pytest.mark.parametrize("name", ["folder-get", "item-create"])
  def test_missing_value_names_case_and_key(self: TestFill, name: str) -> None:
    """A missing value is a RuntimeError naming the case and the key.

    It must be the error ``record()`` catches, so the container log is
    attached, and nothing may be sent with the placeholder left empty.
    """
    with pytest.raises(RuntimeError, match=rf"^{name}: no value for {{folder_id}}"):
      record.fill(_case(name), {})

  def test_fills_placeholders_in_array_body(self: TestFill) -> None:
    """An array body, as the collection-id routes take, is filled per item."""
    values = {"shared_id": "s", "org_id": "o", "collection_id": "c1", "new_collection_id": "c2"}

    _path, data = record.fill(_case("item-collections-edit"), values)  # act

    assert json.loads(data) == ["c1", "c2"]


# -----------------------------------------------------------------------------
class TestMultipart:
  """The attachment upload is one well-formed multipart part named file."""

  def test_encodes_one_file_part(self: TestMultipart) -> None:
    """The part names the field and file, and the body closes the boundary."""
    result = record.multipart("a.txt", "hello\n", "XYZ")  # act

    assert result == (
      b'--XYZ\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n'
      b"Content-Type: text/plain\r\n\r\nhello\n\r\n--XYZ--\r\n"
    )


# -----------------------------------------------------------------------------
class TestSecretsOf:
  """A case's secrets are collected from successes only, never empty."""

  def test_collects_named_values(self: TestSecretsOf) -> None:
    """A Send's key and access URL are both collected."""
    body = {"data": {"key": "k", "accessUrl": "https://vw/#/send/a/k"}}

    result = record.secrets_of(_case("send-create"), 200, body)  # act

    assert result == ["k", "https://vw/#/send/a/k"]

  def test_collects_totp_code(self: TestSecretsOf) -> None:
    """The TOTP code is collected, though it expires within seconds."""
    result = record.secrets_of(_case("item-field-totp"), 200, {"data": {"object": "string", "data": "123456"}})  # act

    assert result == ["123456"]

  def test_failure_holds_none(self: TestSecretsOf) -> None:
    """A failed case is not read, since its body lacks the members."""
    result = record.secrets_of(_case("send-create"), 400, {"success": False})  # act

    assert result == []

  def test_drops_empty_value(self: TestSecretsOf) -> None:
    """An empty value is dropped; redacting it would mark every position."""
    result = record.secrets_of(_case("generate"), 200, {"data": {"data": ""}})  # act

    assert result == []

  @pytest.mark.parametrize(
    ("name", "body"),
    [
      ("send-create", {
        "data": {
          "key": "k"
        }
      }),
      ("send-create", {
        "success": True
      }),
      ("attachment-create", {
        "data": {
          "id": "i"
        }
      }),
      ("attachment-create", {
        "data": {
          "attachments": None
        }
      }),
    ],
  )
  def test_missing_member_names_case(self: TestSecretsOf, name: str, body: object) -> None:
    """A success lacking a member to redact fails as RuntimeError.

    The error names the case.
    """
    with pytest.raises(RuntimeError, match=f"^{name}: the response lacks a member to redact"):
      record.secrets_of(_case(name), 200, body)


# -----------------------------------------------------------------------------
class TestKeptOf:
  """A case's placeholder values come from successes, or the case is named."""

  def test_keeps_attachment_id(self: TestKeptOf) -> None:
    """The first attachment's id is kept for the download and delete paths."""
    body = {"data": {"attachments": [{"id": "a1"}, {"id": "a2"}]}}

    result = record.kept_of(_case("attachment-create"), 200, body)  # act

    assert result == {"attachment_id": "a1"}

  def test_keeps_list_entry_id(self: TestKeptOf) -> None:
    """A list case keeps the id of its first entry."""
    body = {"data": {"object": "list", "data": [{"id": "o1"}]}}

    result = record.kept_of(_case("organizations-list"), 200, body)  # act

    assert result == {"org_id": "o1"}

  def test_failure_keeps_none(self: TestKeptOf) -> None:
    """A failed case is not read, since its body lacks the members."""
    result = record.kept_of(_case("folder-create"), 400, {"success": False})  # act

    assert result == {}

  def test_case_without_keep_keeps_none(self: TestKeptOf) -> None:
    """A case that keeps nothing returns nothing, whatever its body."""
    result = record.kept_of(_case("folder-get"), 200, {"success": True})  # act

    assert result == {}

  # Each body breaks a different link of the chain the keep callable walks,
  # so the three exception types the guard turns into RuntimeError are all
  # reached: KeyError (a member missing), IndexError (an empty list) and
  # TypeError (null where a list should be). The match pins both the case
  # name and the member, which is what the bare exception never said.
  @pytest.mark.parametrize(
    ("name", "body", "member"),
    [
      ("attachment-create", {
        "data": {
          "id": "i"
        }
      }, r"KeyError: 'attachments'"),
      ("attachment-create", {
        "data": {
          "attachments": []
        }
      }, r"IndexError: "),
      ("attachment-create", {
        "data": {
          "attachments": None
        }
      }, r"TypeError: "),
      ("folder-create", {
        "success": True
      }, r"KeyError: 'data'"),
      ("organizations-list", {
        "data": {
          "data": []
        }
      }, r"IndexError: "),
    ],
  )
  def test_missing_member_names_case(self: TestKeptOf, name: str, body: object, member: str) -> None:
    """A success lacking a member to keep fails as RuntimeError.

    The error names the case and member.
    """
    with pytest.raises(RuntimeError, match=f"^{name}: the response lacks a member to keep \\({member}"):
      record.kept_of(_case(name), 200, body)


# -----------------------------------------------------------------------------
class TestWritePayloads:
  """A run's payloads replace the directory's, leaving no stale file."""

  def test_removes_stale_payloads(self: TestWritePayloads, tmp_path: Path) -> None:
    """A payload no case wrote this run is removed; other files are left."""
    (tmp_path / "renamed-case.json").write_text("{}\n")
    (tmp_path / "README.md").write_text("kept\n")
    payload = {"case": "status-locked", "response": {"status": 200}}

    record.write_payloads(tmp_path, [payload])  # act

    assert sorted(p.name for p in tmp_path.iterdir()) == ["README.md", "status-locked.json"]
    assert json.loads((tmp_path / "status-locked.json").read_text()) == payload


# -----------------------------------------------------------------------------
def _not_ready(base: str, container: str) -> None:  # noqa: U100 - stands in for wait_ready; no use for them.
  """Fail the way a bw serve that never answers does.

  Raises:
    RuntimeError: Always.
  """
  raise RuntimeError("bw serve never answered")


# -----------------------------------------------------------------------------
class _FakeDocker:
  """Records each docker() call and answers with a made-up container id."""

  def __init__(self: _FakeDocker) -> None:
    self.calls: list[tuple[str, ...]] = []

  def __call__(self: _FakeDocker, *args: str, **kwargs: object) -> str:  # noqa: U100 - takes docker()'s keywords; no use for them.
    """Record the call.

    Args:
      args: The docker arguments.
      kwargs: docker()'s keyword options, ignored.

    Returns:
      A made-up container id.
    """
    self.calls.append(args)

    return f"container-{len(self.calls)}"


# -----------------------------------------------------------------------------
class TestCleanup:
  """A run removes its containers together with their anonymous volumes."""

  def test_failed_run_removes_container_volumes(self: TestCleanup, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every container removal passes --volumes, even when the run fails.

    The Vaultwarden image declares ``VOLUME /data``, so a removal without
    ``--volumes`` leaves one anonymous volume behind per run (#109).
    """
    fake = _FakeDocker()
    monkeypatch.setattr(record, "docker", fake)
    monkeypatch.setattr(record, "wait_ready", _not_ready)

    with pytest.raises(RuntimeError, match="never answered"):
      record.record(8087, keep_image=True)  # act

    removals = [c for c in fake.calls if c[0] == "rm"]
    assert len(removals) == 2
    assert all("--volumes" in c for c in removals)
