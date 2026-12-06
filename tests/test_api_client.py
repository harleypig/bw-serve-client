"""Tests for ApiClient module."""

from __future__ import annotations

import contextlib
import http.server
import json
import logging
import socketserver
import tempfile
import threading
from typing import Any, Callable, Iterator, TYPE_CHECKING
from unittest.mock import Mock
from unittest.mock import patch

import httpx
import pytest

from bw_serve_client.api_client import _SUN_PATH_SIZE
from bw_serve_client.api_client import ApiClient
from bw_serve_client.errors import DefaultErrorHandler
from bw_serve_client.errors import ExternalServiceError
from bw_serve_client.errors import InternalError
from bw_serve_client.errors import UserError
from bw_serve_client.errors import ValidationError

if TYPE_CHECKING:
  from conftest import MakeClient
  from conftest import ReturningHandler
  from pytest_mock import MockerFixture


class TestApiClient:
  """Test cases for ApiClient class."""

  def test_init_default_values(self: "TestApiClient") -> None:
    """Test ApiClient initialization with default values."""
    # Arrange

    client = ApiClient()  # act

    # Assert
    assert client.base_url == "http://localhost:8087"
    assert client.timeout == 30
    assert client.session is not None

  def test_init_custom_values(self: "TestApiClient") -> None:
    """Test ApiClient initialization with custom values."""
    # Arrange
    logger = Mock()

    client = ApiClient(protocol="http", domain="test", port=8080, timeout=60, logger=logger)  # act

    # Assert
    assert client.base_url == "http://test:8080"
    assert client.timeout == 60
    assert client.logger == logger

  def test_init_custom_user_agent(self: "TestApiClient") -> None:
    """Test ApiClient initialization with custom user agent."""
    # Arrange

    client = ApiClient(user_agent="MyApp/2.0.0")  # act

    # Assert
    assert client.session.headers['User-Agent'] == "MyApp/2.0.0"

  def test_init_default_user_agent(self: "TestApiClient") -> None:
    """Test ApiClient initialization with default user agent."""
    # Arrange

    client = ApiClient()  # act

    # Assert
    assert client.session.headers['User-Agent'] == "bw-serve-client/0.1.1"

  def test_init_with_individual_parameters(self: "TestApiClient") -> None:
    """Test ApiClient initialization with individual parameters."""
    # Arrange

    client = ApiClient(protocol="https", domain="api.example.com", port=443, path="/v1")  # act

    # Assert
    assert client.base_url == "https://api.example.com:443/v1"
    assert client.timeout == 30

  def test_init_with_individual_parameters_defaults(self: "TestApiClient") -> None:
    """Test ApiClient initialization from individual default parameters."""
    # Arrange

    client = ApiClient(protocol="https", domain="secure.example.com")  # act

    # Assert
    assert client.base_url == "https://secure.example.com:8087"
    assert client.timeout == 30

  def test_init_with_path_only(self: "TestApiClient") -> None:
    """Test ApiClient initialization with custom path only."""
    # Arrange

    client = ApiClient(path="/api/v2")  # act

    # Assert
    assert client.base_url == "http://localhost:8087/api/v2"

  @pytest.mark.parametrize(
    ("domain", "base_url"),
    [("::1", "http://[::1]:8087"), ("fe80::1%eth0", "http://[fe80::1%eth0]:8087"), ("[::1]", "http://[::1]:8087"),
     ("127.0.0.1", "http://127.0.0.1:8087"), ("vault.example", "http://vault.example:8087")],
  )
  def test_init_brackets_bare_ipv6_domain(self: "TestApiClient", domain: str, base_url: str) -> None:
    """A bare IPv6 domain is bracketed.

    A bracketed one, IPv4 and a hostname are left alone.
    """
    client = ApiClient(domain=domain)  # act

    assert client.base_url == base_url

  def test_bare_ipv6_domain_reaches_server(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """A client built with domain="::1" sends to host ::1 on its port."""
    client = make_client(json_body={"ok": True}, domain="::1", port=9000)

    result = client.get("/status")  # act

    [request] = sent
    assert (request.url.host, request.url.port) == ("::1", 9000)
    assert result == {"ok": True}

  def test_serialize_data_json(self: "TestApiClient") -> None:
    """Test JSON data serialization."""
    # Arrange
    client = ApiClient()
    data = {"key": "value"}

    result = client._serialize_data(data, "application/json")  # act

    # Assert
    assert result == data

  def test_serialize_data_string(self: "TestApiClient") -> None:
    """Test string data serialization."""
    # Arrange
    client = ApiClient()
    data = '{"key": "value"}'

    result = client._serialize_data(data, "application/json")  # act

    # Assert
    assert result == {"key": "value"}

  def test_serialize_data_multipart(self: "TestApiClient") -> None:
    """Test multipart data serialization."""
    # Arrange
    client = ApiClient()
    data = {"file": "content"}

    result = client._serialize_data(data, "multipart/form-data")  # act

    # Assert
    assert result == data

  def test_deserialize_data_json(self: "TestApiClient") -> None:
    """Test JSON response deserialization."""
    # Arrange
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/json"})
    response.json.return_value = {"key": "value"}

    result = client._deserialize_data(response)  # act

    # Assert
    assert result == {"key": "value"}

  def test_deserialize_data_text(self: "TestApiClient") -> None:
    """Test text response deserialization."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "text/plain"})
    response.text = "plain text"

    result = client._deserialize_data(response)  # act

    assert result == "plain text"

  def test_handle_error_401(self: "TestApiClient") -> None:
    """Test error handling for 401 Unauthorized."""
    client = ApiClient()
    response = Mock()
    response.status_code = 401
    response.json.return_value = {"message": "Unauthorized"}

    with pytest.raises(UserError, match="Unauthorized"):  # act
      client._handle_error(response, client.error_handler)

  def test_handle_error_400(self: "TestApiClient") -> None:
    """Test error handling for 400 Bad Request."""
    client = ApiClient()
    response = Mock()
    response.status_code = 400
    response.json.return_value = {"message": "Bad Request"}

    with pytest.raises(ValidationError, match="Bad Request"):  # act
      client._handle_error(response, client.error_handler)

  def test_handle_error_404(self: "TestApiClient") -> None:
    """Test error handling for 404 Not Found."""
    client = ApiClient()
    response = Mock()
    response.status_code = 404
    response.json.return_value = {"message": "Not Found"}

    with pytest.raises(ValidationError, match="Not Found") as exc_info:  # act
      client._handle_error(response, client.error_handler)

    assert exc_info.value.status_code == 404

  def test_handle_error_500(self: "TestApiClient") -> None:
    """Test error handling for 500 Server Error."""
    client = ApiClient()
    response = Mock()
    response.status_code = 500
    response.json.return_value = {"message": "Server Error"}

    with pytest.raises(ExternalServiceError, match="Server Error"):  # act
      client._handle_error(response, client.error_handler)

  def test_get_request(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test GET request method."""
    client = make_client(json_body={"data": "test"})

    result = client.get("/test", params={"key": "value"})  # act

    [request] = sent
    assert request.method == "GET"
    assert str(request.url) == "http://localhost:8087/test?key=value"
    assert request.headers["Accept"] == "application/json"
    assert request.headers["User-Agent"] == "bw-serve-client/0.1.1"
    assert request.content == b""
    assert result == {"data": "test"}

  def test_post_request(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test POST request method."""
    client = make_client(json_body={"created": True})
    data = {"name": "test"}

    result = client.post("/test", data=data)  # act

    [request] = sent
    assert request.method == "POST"
    assert str(request.url) == "http://localhost:8087/test"
    assert request.headers["Content-Type"] == "application/json"
    assert json.loads(request.content) == data
    assert result == {"created": True}

  def test_post_request_with_files(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test POST request method with file upload."""
    client = make_client(json_body={"uploaded": True})
    data = {"name": "test"}
    files = {"file": ("note.txt", b"file content")}

    result = client.post("/test", data=data, files=files)  # act

    [request] = sent
    assert request.headers["Content-Type"].startswith("multipart/form-data; boundary=")
    assert b'name="name"' in request.content
    assert b'filename="note.txt"' in request.content
    assert b"file content" in request.content
    assert result == {"uploaded": True}

  def test_context_manager(self: "TestApiClient") -> None:
    """Test context manager functionality."""
    with ApiClient() as client:  # act
      assert not client.session.is_closed

    assert client.session.is_closed

  def test_close(self: "TestApiClient") -> None:
    """Test close method."""
    client = ApiClient()

    client.close()  # act

    assert client.session.is_closed

  def test_serialize_data_invalid_json(self: "TestApiClient") -> None:
    """Test JSON data serialization with invalid JSON string."""
    client = ApiClient()
    data = '{"invalid": json}'  # Invalid JSON

    result = client._serialize_data(data, "application/json")  # act

    assert result == data  # Should return original string

  def test_serialize_data_other_content_type(self: "TestApiClient") -> None:
    """Test data serialization with other content type."""
    client = ApiClient()
    data = {"key": "value"}

    result = client._serialize_data(data, "text/plain")  # act

    assert result == str(data)

  def test_serialize_data_none(self: "TestApiClient") -> None:
    """Test data serialization with None data."""
    client = ApiClient()

    result = client._serialize_data(None, "application/json")  # act

    assert result is None

  def test_serialize_data_list(self: "TestApiClient") -> None:
    """Test data serialization with list data."""
    client = ApiClient()
    data = [1, 2, 3, {"nested": "value"}]

    result = client._serialize_data(data, "application/json")  # act

    assert result == data

  def test_serialize_data_nested_dict(self: "TestApiClient") -> None:
    """Test data serialization with nested dictionary."""
    client = ApiClient()
    data = {"level1": {"level2": {"level3": "deep_value", "array": [1, 2, 3]}}}

    result = client._serialize_data(data, "application/json")  # act

    assert result == data

  def test_serialize_data_empty_string(self: "TestApiClient") -> None:
    """Test data serialization with empty string."""
    client = ApiClient()

    result = client._serialize_data("", "application/json")  # act

    assert result == ""

  def test_serialize_data_whitespace_string(self: "TestApiClient") -> None:
    """Test data serialization with whitespace-only string."""
    client = ApiClient()

    result = client._serialize_data("   ", "application/json")  # act

    assert result == "   "

  def test_serialize_data_unicode_string(self: "TestApiClient") -> None:
    """Test data serialization with unicode string."""
    client = ApiClient()
    data = '{"unicode": "测试", "emoji": "🚀"}'

    result = client._serialize_data(data, "application/json")  # act

    expected = {"unicode": "测试", "emoji": "🚀"}
    assert result == expected

  def test_deserialize_data_json_decode_error(self: "TestApiClient") -> None:
    """Test JSON response deserialization with decode error."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/json"})
    response.json.side_effect = json.JSONDecodeError("Invalid JSON", "", 0)
    response.text = "invalid json"

    result = client._deserialize_data(response)  # act

    assert result == "invalid json"

  def test_deserialize_data_empty_response(self: "TestApiClient") -> None:
    """Test deserialization with empty response."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/json"})
    response.json.return_value = {}
    response.text = ""

    result = client._deserialize_data(response)  # act

    assert result == {}

  def test_deserialize_data_none_response(self: "TestApiClient") -> None:
    """Test deserialization with None response."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/json"})
    response.json.return_value = None
    response.text = ""

    result = client._deserialize_data(response)  # act

    assert result is None

  def test_deserialize_data_list_response(self: "TestApiClient") -> None:
    """Test deserialization with list response."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/json"})
    response.json.return_value = [1, 2, 3, {"key": "value"}]
    response.text = ""

    result = client._deserialize_data(response)  # act

    expected_result: list[dict[str, str] | int] = [1, 2, 3, {"key": "value"}]
    assert result == expected_result

  def test_deserialize_data_nested_response(self: "TestApiClient") -> None:
    """Test deserialization with nested data response."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/json"})
    nested_data = {"level1": {"level2": {"level3": "deep_value", "array": [1, 2, 3]}}}
    response.json.return_value = nested_data
    response.text = ""

    result = client._deserialize_data(response)  # act

    assert result == nested_data

  def test_deserialize_data_unicode_response(self: "TestApiClient") -> None:
    """Test deserialization with unicode data response."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/json"})
    unicode_data = {"unicode": "测试", "emoji": "🚀"}
    response.json.return_value = unicode_data
    response.text = ""

    result = client._deserialize_data(response)  # act

    assert result == unicode_data

  def test_deserialize_data_mixed_content_type(self: "TestApiClient") -> None:
    """Test deserialization with mixed content type header."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/json; charset=utf-8"})
    response.json.return_value = {"key": "value"}
    response.text = ""

    result = client._deserialize_data(response)  # act

    assert result == {"key": "value"}

  def test_deserialize_data_no_content_type(self: "TestApiClient") -> None:
    """Test deserialization with no content type header."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers()
    response.text = "plain text response"

    result = client._deserialize_data(response)  # act

    assert result == "plain text response"

  def test_deserialize_data_xml_content_type(self: "TestApiClient") -> None:
    """Test deserialization with XML content type."""
    client = ApiClient()
    response = Mock()
    response.headers = httpx.Headers({"Content-Type": "application/xml"})
    response.text = "<root><item>value</item></root>"

    result = client._deserialize_data(response)  # act

    assert result == "<root><item>value</item></root>"

  # bw serve sends a downloaded attachment as application/octet-stream;
  # decoding it as text replaces every byte that is not valid UTF-8.
  def test_deserialize_data_octet_stream_is_raw_bytes(self: "TestApiClient") -> None:
    """An application/octet-stream body comes back as its exact bytes."""
    client = ApiClient()
    payload = b"\x89PNG\r\n\x1a\n\xff\xfe\x00"
    response = httpx.Response(200, content=payload, headers={"Content-Type": "application/octet-stream"})

    result = client._deserialize_data(response)  # act

    assert result == payload

  def test_deserialize_data_json_media_type_any_case(self: "TestApiClient") -> None:
    """The JSON media type is parsed whatever its case and parameters."""
    client = ApiClient()
    response = httpx.Response(200, content=b'{"key": "value"}', headers={"Content-Type": "Application/JSON; charset=utf-8"})

    result = client._deserialize_data(response)  # act

    assert result == {"key": "value"}

  @pytest.mark.parametrize(
    "content_type", ["application/json-seq", "application/problem+json", "text/plain; note=application/json"]
  )
  def test_deserialize_data_other_type_containing_json_is_text(self: "TestApiClient", content_type: str) -> None:
    """A media type merely containing application/json comes back as text."""
    client = ApiClient()
    response = httpx.Response(200, content=b'{"key": "value"}', headers={"Content-Type": content_type})

    result = client._deserialize_data(response)  # act

    assert result == '{"key": "value"}'

  def test_get_returns_downloaded_file_bytes(self: "TestApiClient") -> None:
    """ApiClient.get hands back a binary download byte for byte."""
    payload = bytes(range(256))
    response = httpx.Response(200, content=payload, headers={"Content-Type": "application/octet-stream"})
    client = ApiClient(transport=httpx.MockTransport(lambda _: response))  # noqa: U101 - every request gets the one answer.

    result = client.get("/object/attachment/abc", params={"itemid": "x"})  # act

    assert result == payload

  def test_handle_error_json_decode_error(self: "TestApiClient") -> None:
    """Test error handling with JSON decode error."""
    client = ApiClient()
    response = Mock()
    response.status_code = 400
    response.json.side_effect = json.JSONDecodeError("Invalid JSON", "", 0)
    response.text = "Bad Request"

    with pytest.raises(ValidationError, match="Bad Request"):  # act
      client._handle_error(response, client.error_handler)

  def test_handle_error_no_message_key(self: "TestApiClient") -> None:
    """Test error handling with no 'message' key in error data."""
    client = ApiClient()
    response = Mock()
    response.status_code = 400
    response.json.return_value = {"error": "Bad Request"}  # No 'message' key
    response.text = "Bad Request"

    with pytest.raises(ValidationError, match="API request failed with status 400"):  # act
      client._handle_error(response, client.error_handler)

  def test_handle_error_key_error(self: "TestApiClient") -> None:
    """Test error handling with KeyError in error data processing."""
    client = ApiClient()
    response = Mock()
    response.status_code = 400
    # Make response.json() raise a KeyError when called
    response.json.side_effect = KeyError("message")
    response.text = "Bad Request"

    with pytest.raises(ValidationError, match="Bad Request"):  # act
      client._handle_error(response, client.error_handler)

  def test_handle_error_other_status_code(self: "TestApiClient") -> None:
    """Test error handling for other status codes."""
    client = ApiClient()
    response = Mock()
    response.status_code = 418  # I'm a teapot
    response.json.return_value = {"message": "I'm a teapot"}

    with pytest.raises(ValidationError, match="I'm a teapot"):  # act
      client._handle_error(response, client.error_handler)

  def test_make_request_with_headers(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test _make_request with custom headers."""
    client = make_client(json_body={"data": "test"})
    custom_headers = {"Authorization": "Bearer token"}

    client._make_request("GET", "/test", headers=custom_headers)  # act

    [request] = sent
    assert request.headers["Authorization"] == "Bearer token"
    assert request.headers["Accept"] == "application/json"
    assert request.headers["User-Agent"] == "bw-serve-client/0.1.1"

  def test_make_request_exception(self: "TestApiClient") -> None:
    """Test _make_request with a transport error."""
    client = ApiClient(transport=httpx.MockTransport(_refuse))

    with pytest.raises(ExternalServiceError, match="Request failed: Connection failed") as exc_info:  # act
      client._make_request("GET", "/test")

    assert isinstance(exc_info.value.__cause__, httpx.ConnectError)

  @pytest.mark.parametrize(
    ("status", "error"),
    [(400, ValidationError), (401, UserError), (403, ValidationError), (404, ValidationError), (500, ExternalServiceError),
     (418, ValidationError)],
  )
  def test_make_request_error_status(self: "TestApiClient", status: int, error: type, make_client: MakeClient) -> None:
    """A server error status raises its domain error, keeping the status."""
    client = make_client(status=status, json_body={"message": "nope"})

    with pytest.raises(error, match="nope") as exc_info:  # act
      client.get("/test")

    assert exc_info.value.status_code == status

  @pytest.mark.parametrize("message", ["Vault is locked.", "You are not logged in."])
  def test_locked_vault_400_is_user_error(self: "TestApiClient", message: str, make_client: MakeClient) -> None:
    """Bw serve's 400 for a locked vault or no login is a user-side error."""
    client = make_client(status=400, json_body={"success": False, "message": message})

    with pytest.raises(UserError, match=message) as exc_info:  # act
      client.get("/list/object/folders")

    assert exc_info.value.status_code == 400

  # bw serve allows localhost, 127.0.0.1 and [::1] at its port, so a 403
  # comes from some other name, a port a proxy rewrote, or an Origin.
  @pytest.mark.parametrize(
    ("base_url", "host"),
    [
      ("http://127.0.0.2:8087", "127.0.0.2:8087"),
      ("http://[::1]:9000", "[::1]:9000"),
      ("http://localhost:8088", "localhost:8088"),
      ("http://vault.example.com:8087", "vault.example.com:8087"),
    ],
  )
  def test_forbidden_names_the_host(self: "TestApiClient", base_url: str, host: str, make_client: MakeClient) -> None:
    """Bw serve's Host-check 403 is a ValidationError naming the Host sent.

    It is not reported as a vault state.
    """
    client = make_client(status=403, text_body="Forbidden", base_url=base_url)

    with pytest.raises(ValidationError) as exc_info:  # act
      client.get("/status")

    message = str(exc_info.value)
    assert message.startswith("Forbidden: ")
    assert f"sent Host {host!r}" in message
    assert "Origin" in message
    assert exc_info.value.status_code == 403

  def test_put_request(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test PUT request method."""
    client = make_client(json_body={"updated": True})
    data = {"name": "updated"}

    result = client.put("/test", data=data)  # act

    [request] = sent
    assert request.method == "PUT"
    assert str(request.url) == "http://localhost:8087/test"
    assert json.loads(request.content) == data
    assert result == {"updated": True}

  def test_delete_request(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test DELETE request method."""
    client = make_client(json_body={"deleted": True})

    result = client.delete("/test")  # act

    [request] = sent
    assert request.method == "DELETE"
    assert str(request.url) == "http://localhost:8087/test"
    assert request.content == b""
    assert result == {"deleted": True}

  def test_serialization_integration_post(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test serialization integration with POST request."""
    client = make_client(json_body={"created": True})
    complex_data = {
      "user": {
        "name": "Test User",
        "settings": {
          "theme": "dark",
          "notifications": True
        },
        "tags": ["admin", "user"]
      },
      "metadata": {
        "created_at": "2023-01-01T00:00:00Z",
        "version": 1
      }
    }

    result = client.post("/users", data=complex_data)  # act

    [request] = sent
    assert json.loads(request.content) == complex_data
    assert result == {"created": True}

  def test_deserialization_integration_get(self: "TestApiClient", make_client: MakeClient) -> None:
    """Test deserialization integration with GET request."""
    complex_response = {
      "data": [
        {
          "id": 1,
          "name": "Item 1",
          "attributes": {
            "color": "red",
            "size": "large"
          },
        },
        {
          "id": 2,
          "name": "Item 2",
          "attributes": {
            "color": "blue",
            "size": "small"
          },
        },
      ],
      "pagination": {
        "page": 1,
        "total": 2,
        "per_page": 10
      }
    }
    client = make_client(json_body=complex_response)

    result = client.get("/items")  # act

    assert result == complex_response

  def test_serialization_string_data_post(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test serialization with string data in POST request."""
    client = make_client(json_body={"processed": True})
    json_string = '{"name": "test", "value": 123}'

    result = client.post("/process", data=json_string)  # act

    # The string is parsed by _serialize_data and sent as a JSON object.
    [request] = sent
    assert json.loads(request.content) == {"name": "test", "value": 123}
    assert result == {"processed": True}

  # The warning is what shows the JSON branch ran: the plain-text branch
  # returns the same string.
  def test_deserialization_error_fallback(self: "TestApiClient", make_client: MakeClient, caplog: pytest.LogCaptureFixture) -> None:
    """A JSON response that does not parse comes back as text, warned."""
    client = make_client(text_body="Invalid JSON response", content_type="application/json")
    caplog.set_level(logging.WARNING, logger="bw_serve_client.api_client")

    result = client.get("/test")  # act

    assert result == "Invalid JSON response"
    assert any(record.getMessage().startswith("Failed to parse JSON response") for record in caplog.records)

  def test_query_values_are_not_logged(self: "TestApiClient", make_client: MakeClient, caplog: pytest.LogCaptureFixture) -> None:
    """The debug log names the query parameters, leaving values out."""
    client = make_client(json_body={})
    caplog.set_level(logging.DEBUG, logger="bw_serve_client.api_client")

    client.get("/list/object/items", params={"search": "first-national-bank", "folderid": "f1"})  # act

    assert "Query parameters: ['folderid', 'search']" in caplog.messages
    assert "first-national-bank" not in caplog.text

  @patch('bw_serve_client.api_client.ApiClient._serialize_data')
  def test_serialize_data_called_in_post(self: "TestApiClient", mock_serialize: Mock, make_client: MakeClient) -> None:
    """Test that _serialize_data is called during POST requests."""
    mock_serialize.return_value = {"name": "test"}
    client = make_client(json_body={"created": True})
    data = {"name": "test"}

    client.post("/test", data=data)  # act

    mock_serialize.assert_called_once_with(data, "application/json")

  @patch('bw_serve_client.api_client.ApiClient._serialize_data')
  def test_serialize_data_called_in_put(self: "TestApiClient", mock_serialize: Mock, make_client: MakeClient) -> None:
    """Test that _serialize_data is called during PUT requests."""
    mock_serialize.return_value = {"name": "updated"}
    client = make_client(json_body={"updated": True})
    data = {"name": "updated"}

    client.put("/test", data=data)  # act

    mock_serialize.assert_called_once_with(data, "application/json")

  # httpx still sends a str passed as data=, with a DeprecationWarning; the
  # filter is what tells content= from data= here.
  @pytest.mark.filterwarnings("error::DeprecationWarning")
  def test_serialize_data_with_custom_content_type(
    self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]
  ) -> None:
    """A non-JSON content type sends the serialized text as the raw body."""
    client = make_client(text_body="Success", content_type="text/plain")
    data = {"name": "test"}

    result = client._make_request("POST", "/test", data=data, headers={"Content-Type": "text/plain"})  # act

    [request] = sent
    assert request.headers["Content-Type"] == "text/plain"
    assert request.content == str(data).encode()
    assert result.text == "Success"

  def test_make_request_unsupported_method(self: "TestApiClient") -> None:
    """Test that _make_request raises error for unsupported HTTP methods."""
    client = ApiClient()

    with pytest.raises(InternalError) as exc_info:  # act
      client._make_request("PATCH", "/test")

    assert "Unsupported HTTP method: PATCH" in str(exc_info.value)
    assert "Supported methods are: DELETE, GET, POST, PUT" in str(exc_info.value)

  def test_make_request_case_insensitive_method(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """Test that _make_request accepts case-insensitive HTTP methods."""
    client = make_client(json_body={"success": True})

    result = client._make_request("get", "/test")  # act

    [request] = sent
    assert result.status_code == 200
    assert request.method == "GET"
    assert str(request.url) == "http://localhost:8087/test"

  def test_none_query_params_are_omitted(self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """A query parameter whose value is None is left out, not sent empty."""
    client = make_client(json_body={})

    client.get("/list/object/items", params={"search": None, "folderid": "abc"})  # act

    [request] = sent
    assert request.url.query == b"folderid=abc"

  def test_json_content_type_with_parameters_sends_json(
    self: "TestApiClient", make_client: MakeClient, sent: list[httpx.Request]
  ) -> None:
    """A JSON content type with a charset still sends a JSON body."""
    client = make_client(json_body={})

    client._make_request("POST", "/test", data={"name": "x"}, headers={"Content-Type": "application/json; charset=utf-8"})  # act

    [request] = sent
    assert json.loads(request.content) == {"name": "x"}


class TestApiClientConnection:
  """How the client reaches bw serve: URL, Unix socket, or a transport."""

  def test_base_url_replaces_components(
    self: "TestApiClientConnection", make_client: MakeClient, sent: list[httpx.Request]
  ) -> None:
    """A base_url is used instead of the URL built from its parts."""
    client = make_client(json_body={}, base_url="https://vault.example:9000/")

    client.get("/status")  # act

    [request] = sent
    assert client.base_url == "https://vault.example:9000"
    assert str(request.url) == "https://vault.example:9000/status"

  @pytest.mark.parametrize("kwargs", [{"path": "/api"}, {"base_url": "http://vault.example:9000/api/"}], ids=["path", "base_url"])
  def test_base_path_is_kept(
    self: "TestApiClientConnection", kwargs: dict[str, Any], make_client: MakeClient, sent: list[httpx.Request]
  ) -> None:
    """The base URL's path prefixes every endpoint."""
    client = make_client(json_body={}, **kwargs)

    client.get("/object/folder")  # act

    [request] = sent
    assert request.url.path == "/api/object/folder"

  def test_default_transport_retries_connections(self: "TestApiClientConnection", mocker: MockerFixture) -> None:
    """The default transport retries failed connections max_retries times."""
    transport = mocker.patch('bw_serve_client.api_client.httpx.HTTPTransport', return_value=httpx.MockTransport(_ok))

    ApiClient(max_retries=5)  # act

    transport.assert_called_once_with(retries=5)

  def test_socket_transport(self: "TestApiClientConnection", mocker: MockerFixture) -> None:
    """A unix:// base_url builds a socket transport with the retry count."""
    transport = mocker.patch('bw_serve_client.api_client.httpx.HTTPTransport', return_value=httpx.MockTransport(_ok))

    client = ApiClient(base_url="unix:///run/bw.sock", port=8123, max_retries=2)  # act

    transport.assert_called_once_with(uds="/run/bw.sock", retries=2)
    assert client.base_url == "http://localhost:8123"

  # Port 80 is the case the explicit Host header exists for: httpx alone
  # drops a default port from the Host it derives from the URL.
  @pytest.mark.parametrize(("port", "path"), [(8087, ""), (80, ""), (8087, "/api")])
  def test_socket_round_trip(self: "TestApiClientConnection", port: int, path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A request over a real Unix socket reaches the server.

    It carries Host: localhost:<port> and goes under the base path.
    """
    # A relative socket path keeps under the AF_UNIX path limit (~108
    # bytes) however long TMPDIR is.
    with tempfile.TemporaryDirectory() as tmp:
      monkeypatch.chdir(tmp)
      server = _UnixHTTPServer("bw.sock", _EchoHostHandler)
      thread = threading.Thread(target=server.serve_forever, daemon=True)
      thread.start()

      try:
        with ApiClient(base_url="unix://bw.sock", port=port, path=path) as client:
          result = client.get("/status")  # act

      finally:
        server.shutdown()
        server.server_close()
        thread.join()
        monkeypatch.undo()

    assert result == {"host": f"localhost:{port}", "path": f"{path}/status"}

  def test_socket_url_without_path_raises(self: "TestApiClientConnection") -> None:
    """Unix:// with no socket path is rejected."""
    with pytest.raises(ValueError, match="no socket path"):  # act
      ApiClient(base_url="unix://")

  def test_socket_url_with_transport_raises(self: "TestApiClientConnection") -> None:
    """A socket URL and a caller's transport are mutually exclusive."""
    with pytest.raises(ValueError, match="not both"):  # act
      ApiClient(base_url="unix:///run/bw.sock", transport=httpx.MockTransport(_ok))

  # One byte over: CPython refuses a path that fills sun_path, since a
  # filesystem path needs room for its NUL. The multibyte case is under
  # the limit in characters and over it in bytes.
  @pytest.mark.parametrize(
    "socket_path", ["/" + "x" * (_SUN_PATH_SIZE - 1), "/" + "é" * (_SUN_PATH_SIZE // 2)], ids=["ascii", "multibyte"]
  )
  def test_too_long_socket_path_raises(self: "TestApiClientConnection", socket_path: str, mocker: MockerFixture) -> None:
    """A socket path over the AF_UNIX limit is a ValidationError (#172).

    The error names the cause, and nothing is sent.
    """
    handler = mocker.Mock(side_effect=_ok)
    mocker.patch('bw_serve_client.api_client.httpx.HTTPTransport', return_value=httpx.MockTransport(handler))
    client = ApiClient(base_url=f"unix://{socket_path}")
    expected = rf"is {len(socket_path.encode())} bytes, longer than the {_SUN_PATH_SIZE - 1} bytes an AF_UNIX"

    with pytest.raises(ValidationError, match=expected):  # act
      client.get("/status")

    handler.assert_not_called()

  def test_too_long_socket_path_goes_to_handler(self: "TestApiClientConnection", returning_handler: ReturningHandler) -> None:
    """The handler gets a too-long socket path as a ValidationError.

    See #172.
    """
    client = ApiClient(base_url="unix:///" + "x" * _SUN_PATH_SIZE, error_handler=returning_handler)

    result = client.get("/status")  # act

    assert result is returning_handler.result
    [(category, message, status_code, _)] = returning_handler.calls
    assert category is ValidationError
    assert "AF_UNIX" in message
    assert status_code is None

  def test_longest_socket_path_is_used(self: "TestApiClientConnection", mocker: MockerFixture) -> None:
    """A socket path one byte under sun_path's size is sent (#172)."""
    socket_path = "/" + "x" * (_SUN_PATH_SIZE - 2)
    transport = mocker.patch('bw_serve_client.api_client.httpx.HTTPTransport', return_value=httpx.MockTransport(_ok))

    result = ApiClient(base_url=f"unix://{socket_path}").get("/status")  # act

    transport.assert_called_once_with(uds=socket_path, retries=3)
    assert result == {}

  def test_caller_transport_used_as_is(self: "TestApiClientConnection", make_client: MakeClient, sent: list[httpx.Request]) -> None:
    """A caller's transport carries every request, with no Host override."""
    client = make_client(json_body={"ok": True}, domain="vault", port=9000)

    result = client.get("/status")  # act

    [request] = sent
    assert request.headers["Host"] == "vault:9000"
    assert result == {"ok": True}

  @pytest.mark.parametrize(("key", "value"), [("domain", "localhost"), ("base_url", "unix:///run/bw.sock"),
                                              ("transport", httpx.MockTransport(lambda request: httpx.Response(200)))],
                           ids=["default", "socket", "caller"])
  def test_session_ignores_environment_and_redirects(self: "TestApiClientConnection", key: str, value: Any) -> None:
    """The session trusts no environment settings and follows no redirect.

    This holds however the transport is chosen.
    """
    client = ApiClient(**{key: value})  # act

    assert client.session.trust_env is False
    assert client.session.follow_redirects is False

  # Followed, every hop would redirect again until httpx gives up and the
  # request raises.
  def test_redirect_is_not_followed(self: "TestApiClientConnection") -> None:
    """A redirect's own body comes back; its Location is never requested."""
    client = ApiClient(transport=httpx.MockTransport(_redirect))

    result = client.get("/status")  # act

    assert result == "moved"

  # Two real servers, because a proxy only matters once a request leaves
  # the process: a MockTransport would bypass the environment either way.
  def test_proxy_in_environment_is_not_used(
    self: "TestApiClientConnection", start_server: Callable[[], _Server], monkeypatch: pytest.MonkeyPatch
  ) -> None:
    """HTTP_PROXY and ALL_PROXY in the environment receive nothing.

    The request goes straight to bw serve.
    """
    proxy = start_server()
    target = start_server()
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
      monkeypatch.setenv(name, proxy.url)
    for name in ("NO_PROXY", "no_proxy"):
      monkeypatch.delenv(name, raising=False)
    client = ApiClient(base_url=target.url, max_retries=0)

    client.get("/status")  # act

    assert proxy.received == []
    assert target.received == ["/status"]

  @pytest.mark.parametrize(("key", "value"), [("domain", "vault.example"), ("domain", "192.168.1.5"), ("domain", "fe80::1%eth0"),
                                              ("base_url", "http://vault.example:9000/api")],
                           ids=["hostname", "ipv4", "link-local", "base_url"])
  def test_plain_http_to_other_host_warns(
    self: "TestApiClientConnection", key: str, value: Any, caplog: pytest.LogCaptureFixture
  ) -> None:
    """Plain HTTP to another host warns that secrets cross unencrypted.

    Any host other than this machine counts.
    """
    caplog.set_level(logging.WARNING, logger="bw_serve_client.api_client")

    client = ApiClient(**{key: value})  # act

    [record] = caplog.records
    assert record.levelno == logging.WARNING
    assert record.getMessage().startswith(f"{client.base_url} is plain HTTP to another machine")

  @pytest.mark.parametrize(("key", "value"), [("domain", "localhost"), ("domain", "LocalHost"), ("domain", "127.0.0.2"),
                                              ("domain", "::1"), ("base_url", "http://[::1]:8087"),
                                              ("base_url", "https://vault.example:8087"), ("base_url", "unix:///run/bw.sock"),
                                              ("base_url", "http://vault\x00.example")],
                           ids=[
                             "default", "localhost-any-case", "ipv4-loopback", "ipv6-loopback", "base_url-loopback", "https",
                             "socket", "unparseable"
                           ])
  def test_local_or_encrypted_target_does_not_warn(
    self: "TestApiClientConnection", key: str, value: Any, caplog: pytest.LogCaptureFixture
  ) -> None:
    """Loopback, a Unix socket and HTTPS log nothing.

    An unparseable URL is left for the request to report.
    """
    caplog.set_level(logging.WARNING, logger="bw_serve_client.api_client")

    ApiClient(**{key: value})  # act

    assert caplog.records == []


class TestApiClientErrorHandling:
  """Failures go through the injected or default error handler."""

  def test_default_logger_is_left_unconfigured(self: "TestApiClientErrorHandling") -> None:
    """Without a logger, the module logger is used.

    No handler or level is set on it.
    """
    client = ApiClient()  # act

    assert client.logger is logging.getLogger("bw_serve_client.api_client")
    assert client.logger.handlers == []
    assert client.logger.level == logging.NOTSET

  def test_default_handler_logs_to_client_logger(self: "TestApiClientErrorHandling") -> None:
    """The default handler is a DefaultErrorHandler on the client's logger."""
    logger = logging.getLogger("test.api_client.injected")

    client = ApiClient(logger=logger)  # act

    assert isinstance(client.error_handler, DefaultErrorHandler)
    assert client.error_handler.logger is logger

  def test_returning_handler_result_replaces_response(
    self: "TestApiClientErrorHandling", returning_handler: ReturningHandler, make_client: MakeClient
  ) -> None:
    """A handler that returns has its value come back from the request."""
    handler = returning_handler
    client = make_client(status=500, json_body={"message": "boom"}, error_handler=handler)

    result = client.get("/test")  # act

    assert result is handler.result
    assert handler.calls == [(ExternalServiceError, "boom", 500, None)]

  def test_returning_handler_receives_transport_failure(
    self: "TestApiClientErrorHandling", returning_handler: ReturningHandler
  ) -> None:
    """A transport failure reaches the handler with its cause."""
    handler = returning_handler
    client = ApiClient(transport=httpx.MockTransport(_refuse), error_handler=handler)

    result = client.get("/test")  # act

    assert result is handler.result
    [(category, _, status_code, cause)] = handler.calls
    assert category is ExternalServiceError
    assert status_code is None
    assert isinstance(cause, httpx.ConnectError)

  def test_invalid_url_goes_to_handler(
    self: "TestApiClientErrorHandling", returning_handler: ReturningHandler, make_client: MakeClient, sent: list[httpx.Request]
  ) -> None:
    """A URL httpx cannot build is a ValidationError for the handler.

    It is not passed on as a raw httpx error.
    """
    handler = returning_handler
    client = make_client(json_body={}, error_handler=handler)

    result = client.post("/object/folder\x00", data={"password": "hunter2"})  # act

    assert result is handler.result
    assert sent == []
    [(category, message, status_code, cause)] = handler.calls
    assert category is ValidationError
    assert message.startswith("Invalid URL:")
    assert "hunter2" not in message
    assert status_code is None
    assert isinstance(cause, httpx.InvalidURL)

  def test_invalid_url_raises_without_context(self: "TestApiClientErrorHandling", make_client: MakeClient) -> None:
    """The default handler raises it from httpx's error, with no context."""
    client = make_client(json_body={})

    with pytest.raises(ValidationError, match="Invalid URL") as exc_info:  # act
      client.get("/status\x00")

    assert isinstance(exc_info.value.__cause__, httpx.InvalidURL)
    assert exc_info.value.__context__ is None

  def test_undecodable_error_body_goes_to_handler(self: "TestApiClientErrorHandling") -> None:
    """An error body that is not UTF-8 still raises its status's error."""
    client = ApiClient(transport=httpx.MockTransport(_undecodable))

    with pytest.raises(ExternalServiceError) as exc_info:  # act
      client.get("/status")

    assert exc_info.value.status_code == 500
    assert exc_info.value.__context__ is None

  def test_per_request_handler_overrides_client_handler(
    self: "TestApiClientErrorHandling", returning_handler: ReturningHandler, make_client: MakeClient
  ) -> None:
    """A handler passed to one request is used instead of the client's."""
    client = make_client(status=404, json_body={"message": "Not found."})
    handler = returning_handler

    result = client._make_request("GET", "/test", error_handler=handler)  # act

    assert result is handler.result
    assert handler.calls == [(ValidationError, "Not found.", 404, None)]

  # 500 is the cap: the body below puts a marker just past it.
  def test_long_non_json_error_body_is_cut(
    self: "TestApiClientErrorHandling", make_client: MakeClient, caplog: pytest.LogCaptureFixture
  ) -> None:
    """A non-JSON error body over 500 characters is cut.

    The error and its log record are both cut, and give its length.
    """
    body = "x" * 500 + "s3cret" + "y" * 994
    client = make_client(status=502, text_body=body)

    with pytest.raises(ExternalServiceError) as exc_info:  # act
      client.get("/status")

    assert str(exc_info.value) == "x" * 500 + "... (1500 characters)"
    assert caplog.records
    assert "s3cret" not in caplog.text

  def test_short_non_json_error_body_is_kept(self: "TestApiClientErrorHandling", make_client: MakeClient) -> None:
    """A non-JSON error body of 500 characters or fewer is kept whole."""
    body = "x" * 500
    client = make_client(status=502, text_body=body)

    with pytest.raises(ExternalServiceError) as exc_info:  # act
      client.get("/status")

    assert str(exc_info.value) == body


# -----------------------------------------------------------------------------
# Helpers


def _ok(request: httpx.Request) -> httpx.Response:  # noqa: U100 - MockTransport passes it; no use for it here.
  """Answer any request with an empty JSON object.

  Returns:
      An empty JSON 200 response.
  """
  return httpx.Response(200, json={})


def _undecodable(request: httpx.Request) -> httpx.Response:  # noqa: U100 - MockTransport passes it; no use for it here.
  """Answer any request with a 500 whose JSON body is not valid UTF-8.

  Returns:
      The error response.
  """
  return httpx.Response(500, content=b"\x80 bad", headers={"Content-Type": "application/json"})


def _refuse(request: httpx.Request) -> httpx.Response:
  """Fail any request the way a refused connection does.

  Args:
      request: The request being refused.

  Raises:
      ConnectError: Always.
  """
  raise httpx.ConnectError("Connection failed", request=request)


def _redirect(request: httpx.Request) -> httpx.Response:  # noqa: U100 - MockTransport passes it; no use for it here.
  """Answer any request with a redirect to another host.

  Returns:
      A 302 response with a body of its own.
  """
  return httpx.Response(302, text="moved", headers={"Location": "http://elsewhere.example/"})


class _Server:
  """A loopback HTTP server's URL, and the request target of every GET it got.

  A direct request's target is a path; a proxied one's is a full URL.
  """

  def __init__(self: "_Server", url: str) -> None:
    self.url = url
    self.received: list[str] = []


@pytest.fixture
def start_server() -> Iterator[Callable[[], _Server]]:
  """Start _EchoHostHandler servers on free loopback ports.

  Each is stopped after the test.
  """
  with contextlib.ExitStack() as stack:
    yield lambda: stack.enter_context(_http_server())


@contextlib.contextmanager
def _http_server() -> Iterator[_Server]:
  """Serve _EchoHostHandler on a free loopback port for the block.

  Yields:
      The running server.
  """
  served = _Server("")

  class Handler(_EchoHostHandler):

    def do_GET(self: "Handler") -> None:  # noqa: N802 - BaseHTTPRequestHandler's dispatch name.
      """Record the request target, then echo."""
      served.received.append(self.path)
      super().do_GET()

  server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
  served.url = f"http://127.0.0.1:{server.server_address[1]}"
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()

  try:
    yield served

  finally:
    server.shutdown()
    server.server_close()
    thread.join()


class _UnixHTTPServer(socketserver.UnixStreamServer):
  """HTTP server on a Unix socket, standing in for bw serve."""


class _EchoHostHandler(http.server.BaseHTTPRequestHandler):
  """Answer every GET with the Host header and path it arrived with."""

  def do_GET(self: "_EchoHostHandler") -> None:  # noqa: N802 - BaseHTTPRequestHandler's dispatch name.
    """Echo the Host header and path as JSON."""
    body = json.dumps({"host": self.headers["Host"], "path": self.path}).encode()
    self.send_response(200)
    self.send_header("Content-Type", "application/json")
    self.send_header("Content-Length", str(len(body)))
    self.end_headers()
    self.wfile.write(body)

  def log_message(self: "_EchoHostHandler", *args: Any) -> None:  # noqa: U100 - overridden only to discard them.
    """Keep the test output quiet; the default logs every request to stderr.

    Args:
        args: The format string and its arguments, ignored.
    """
