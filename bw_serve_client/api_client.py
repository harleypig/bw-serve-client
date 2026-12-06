"""ApiClient - Base HTTP communication layer for Bitwarden Vault Management API.

This module provides the core HTTP communication functionality for interacting
with the Bitwarden Vault Management API via the 'bw serve' command.
"""

import contextlib
import ipaddress
import json
import logging
import os
import sys
from typing import Any, Dict, List, Optional, Union

import httpx
from pydantic import SecretStr

from .errors import category_for_status
from .errors import DefaultErrorHandler
from .errors import ErrorHandler
from .errors import ExternalServiceError
from .errors import InternalError
from .errors import ValidationError

# Type aliases for complex types
RequestData = Optional[Union[Dict[str, Any], List[Any], str]]
QueryParams = Optional[Dict[str, Any]]

UNIX_SCHEME = "unix://"

# The size of sockaddr_un's sun_path, which Python's socket module does not
# expose: 104 bytes in the macOS and BSD <sys/un.h>, 108 in Linux's and in
# Windows' <afunix.h>. CPython refuses a filesystem path that fills it, so
# the longest usable path is one byte less.
_SUN_PATH_SIZE = 104 if sys.platform.startswith(("darwin", "freebsd", "openbsd", "netbsd", "dragonfly")) else 108

# A non-JSON error body can be any page that answered on the port, secrets
# and all; this many characters are enough to recognise it.
_ERROR_BODY_LIMIT = 500


# -----------------------------------------------------------------------------
def _media_type(content_type: str) -> str:
  """Reduce a Content-Type header value to its media type.

  Args:
      content_type: A header value such as ``application/json; charset=utf-8``.

  Returns:
      The media type, lower case, without parameters.
  """
  return content_type.split(';', 1)[0].strip().lower()


# -----------------------------------------------------------------------------
def _reveal(value: Any) -> Any:
  """Replace every ``SecretStr`` in a request body with its value.

  Args:
      value: A body, or any part of one.

  Returns:
      The same structure, with secrets in the clear for sending.
  """
  if isinstance(value, SecretStr):
    return value.get_secret_value()

  if isinstance(value, dict):
    return {key: _reveal(item) for key, item in value.items()}

  if isinstance(value, list):
    return [_reveal(item) for item in value]

  return value


# -----------------------------------------------------------------------------
def _is_local(url: str) -> bool:
  """Say whether a URL's host is this machine.

  Args:
      url: A base URL.

  Returns:
      True for ``localhost`` or a loopback address, and for a URL httpx
      cannot parse, which fails on its first request instead.
  """
  try:
    host = httpx.URL(url).host

  except httpx.InvalidURL:
    return True

  if host == 'localhost':
    return True

  try:
    return ipaddress.ip_address(host).is_loopback

  except ValueError:
    return False


class ApiClient:
  """Base HTTP client for Bitwarden Vault Management API communication.

  Handles all HTTP requests, response processing, error handling, and
  data serialization/deserialization for the Bitwarden API.

  The client connects to a running ``bw serve``; it never starts or stops
  it. It reaches the server one of three ways:

  - **URL** (the default): built from ``protocol``, ``domain``, ``port``
    and ``path``, or given whole as ``base_url``.
  - **Unix socket**: ``base_url="unix:///path/to/bw.sock"``, joined with
    ``path``. Requests go over the socket with ``Host: localhost:<port>``,
    so ``port`` must match the port ``bw serve`` was started with. A path
    too long for an AF_UNIX address (107 bytes on Linux, 103 on macOS) fails
    each request with a ``ValidationError`` before any connection is tried.
  - **Caller's transport**: any ``httpx.BaseTransport`` as ``transport``,
    used as-is, so ``max_retries`` does not apply to it.

  ``max_retries`` retries failed connection attempts only; an HTTP error
  status is never retried.

  Every failure -- an error status, a failed connection, a timeout -- goes
  to ``error_handler``, whose return value comes back in place of the
  response when it does not raise. The default handler raises, and logs to
  ``logger``; the default logger is the module's, with no handler or level
  set, so where its records go is the application's choice.

  Args:
      protocol: Protocol to use (http, https) - default: http
      domain: Domain or IP address - default: localhost; a bare IPv6 address is bracketed
      port: Port number - default: 8087
      path: Base path - default: empty string
      timeout: Request timeout in seconds
      max_retries: Connection attempts to retry
      user_agent: Custom User-Agent string (default: 'bw-serve-client/<version>')
      logger: Optional logger instance for logging requests/responses
      base_url: Full base URL, or ``unix://<socket path>``; replaces the URL parts
      transport: Caller-supplied httpx transport
      error_handler: Where failures go; a :class:`DefaultErrorHandler` by default

  Raises:
      ValueError: If a ``unix://`` base_url has no path or comes with a transport.

  Attributes:
      session: The underlying ``httpx.Client`` for HTTP communication
  """

  session: httpx.Client

  # ---------------------------------------------------------------------------
  # for use with 'with'

  def __enter__(self: "ApiClient") -> "ApiClient":
    """Context manager entry.

    Returns:
        ApiClient: The instance itself for context management.
    """
    return self

  def __exit__(self: "ApiClient", _exc_type: Any, _exc_val: Any, _exc_tb: Any) -> None:
    """Context manager exit."""
    self.close()

  def close(self: "ApiClient") -> None:
    """Close the session and clean up resources."""
    self.session.close()

  # ---------------------------------------------------------------------------
  # Class methods

  def __init__(
    self: "ApiClient",
    protocol: str = "http",
    domain: str = "localhost",
    port: int = 8087,
    path: str = "",
    timeout: int = 30,
    max_retries: int = 3,
    user_agent: Optional[str] = None,
    logger: Optional[logging.Logger] = None,
    *,
    base_url: Optional[str] = None,
    transport: Optional[httpx.BaseTransport] = None,
    error_handler: Optional[ErrorHandler] = None
  ) -> None:
    from . import __version__

    headers = {'Accept': 'application/json', 'User-Agent': user_agent or f'bw-serve-client/{__version__}'}
    self._socket_problem: Optional[str] = None

    if base_url is not None and base_url.startswith(UNIX_SCHEME):
      if transport is not None:
        raise ValueError("pass either a unix:// base_url or a transport, not both")

      socket_path = base_url[len(UNIX_SCHEME):]

      if not socket_path:
        raise ValueError(f"no socket path in base_url {base_url!r}")

      # Not raised here: each request reports it to the error handler, as
      # a ValidationError rather than the failed connection httpx reports.
      size = len(os.fsencode(socket_path))

      if size >= _SUN_PATH_SIZE:
        self._socket_problem = (
          f"socket path {socket_path!r} is {size} bytes, longer than the {_SUN_PATH_SIZE - 1} bytes an AF_UNIX"
          " address holds on this platform; put the socket at a shorter path"
        )

      transport = httpx.HTTPTransport(uds=socket_path, retries=max_retries)
      base_url = f"http://localhost:{port}{path}"

      # bw CLI 2026.6.0+ 403s any other Host (bitwarden/clients#22867).
      headers['Host'] = f"localhost:{port}"

    elif base_url is None:
      host = domain

      with contextlib.suppress(ValueError):
        if ipaddress.ip_address(domain).version == 6:
          host = f"[{domain}]"

      base_url = f"{protocol}://{host}:{port}{path}"

    if transport is None:
      transport = httpx.HTTPTransport(retries=max_retries)

    self.base_url = base_url.rstrip('/')
    self.timeout = timeout
    self.logger = logger if logger is not None else logging.getLogger(__name__)
    self.error_handler = error_handler if error_handler is not None else DefaultErrorHandler(logger=self.logger)

    if self.base_url.startswith('http://') and not _is_local(self.base_url):
      self.logger.warning(
        f"{self.base_url} is plain HTTP to another machine: bw serve has no TLS, so the master password and vault"
        " secrets would cross the network unencrypted; reach it through an SSH tunnel instead"
      )

    # No default Content-Type: httpx sets it per body (JSON, multipart
    # with its boundary), and a client default would override that.
    # trust_env=False keeps HTTP_PROXY and its kin from carrying the
    # master password elsewhere. Passing a transport also switches them
    # off, but only as a side effect httpx does not document.
    self.session = httpx.Client(transport=transport, headers=headers, timeout=timeout, trust_env=False, follow_redirects=False)

  def _make_request(
    self: "ApiClient",
    method: str,
    endpoint: str,
    data: RequestData = None,
    params: QueryParams = None,
    files: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    *,
    error_handler: Optional[ErrorHandler] = None
  ) -> Union[httpx.Response, Any]:
    """Make an HTTP request to the API.

    A failure goes to ``error_handler``, or to the client's handler when
    that is ``None``: an unsupported method as an ``InternalError``, a URL
    httpx cannot build or a Unix socket path too long for an AF_UNIX
    address as a ``ValidationError``, a transport failure as an
    ``ExternalServiceError``, and an error status as the category
    ``category_for_status()`` picks.

    Query parameters whose value is ``None`` are left out.

    Args:
        method: HTTP method: GET, POST, PUT or DELETE, in any case.
        endpoint: API endpoint path
        data: Request body data
        params: Query parameters
        files: Files to upload (for multipart requests)
        headers: Additional headers
        error_handler: Handler for this request's failures.

    Returns:
        The response, or the handler's return value when it does not raise.
    """
    handler = error_handler if error_handler is not None else self.error_handler

    supported_methods = {'GET', 'POST', 'PUT', 'DELETE'}
    method_upper = method.upper()

    if method_upper not in supported_methods:
      return handler.handle(
        InternalError, f"Unsupported HTTP method: {method}. "
        f"Supported methods are: {', '.join(sorted(supported_methods))}"
      )

    # Use uppercase method for the actual request
    method = method_upper

    # Not urljoin: base_url has no trailing slash, so urljoin would drop
    # its last path segment.
    url = f"{self.base_url}/{endpoint.lstrip('/')}"

    params = {key: value for key, value in (params or {}).items() if value is not None} or None

    # Log request
    self.logger.debug(f"Making {method} request to {url}")

    if params:
      self.logger.debug(f"Query parameters: {sorted(params)}")

    # Names only, for the query and the body: a search term can name what
    # is in the vault, a body can carry the master password or vault
    # secrets, and a debug log is no place for any of them.
    if isinstance(data, dict) and not files:
      self.logger.debug(f"Request fields: {sorted(data)}")

    content_type = httpx.Headers(headers).get('Content-Type', 'application/json')
    use_json = not files and _media_type(content_type) == 'application/json'

    # httpx takes a JSON body, raw text and form fields as three separate
    # arguments.
    body: Dict[str, Any] = {}

    if data is not None:
      serialized_data = self._serialize_data(data, content_type)

      if use_json:
        body['json'] = serialized_data

      elif isinstance(serialized_data, (str, bytes)):
        body['content'] = serialized_data

      else:
        body['data'] = serialized_data

    response = self._send(method, url, files=files, params=params, headers=headers, **body)

    if isinstance(response, httpx.InvalidURL):
      return handler.handle(ValidationError, f"Invalid URL: {response}", cause=response)

    if isinstance(response, httpx.RequestError):
      return handler.handle(ExternalServiceError, f"Request failed: {response}", cause=response)

    # Log response
    self.logger.debug(f"Response status: {response.status_code}")
    self.logger.debug(f"Response headers: {dict(response.headers)}")

    if response.status_code >= 400:
      return self._handle_error(response, handler)

    return response

  def _send(self: "ApiClient", method: str, url: str, **kwargs: Any) -> Union[httpx.Response, httpx.RequestError, httpx.InvalidURL]:
    """Send one request, returning a failure rather than raising it.

    Secrets in the body are revealed here and nowhere earlier, and the
    plaintext is gone by the time this returns, so a reporter that records
    every traceback frame's locals never sees the master password (#97).
    The response keeps its content but not its request's body. A
    transport failure, or a URL httpx cannot build, comes back as a copy
    of httpx's error without its request, and with no traceback left on
    its cause chain, whose frames held the body. Returning it, rather than
    handling it in the ``except`` block, keeps the original from becoming
    the ``__context__`` of whatever the error handler raises. A Unix
    socket path too long for an AF_UNIX address comes back as an
    ``httpx.InvalidURL`` before anything is sent.

    Args:
        method: HTTP method, upper case.
        url: Full request URL.
        kwargs: Further arguments for ``httpx.Client.request``.

    Returns:
        The response, or the failure.
    """
    if self._socket_problem is not None:
      return httpx.InvalidURL(self._socket_problem)

    try:
      response = self.session.request(
        method=method, url=url, **{
          name: _reveal(value) if name in ('json', 'data') else value
          for name, value in kwargs.items()
        }
      )

    except (httpx.RequestError, httpx.InvalidURL) as e:
      failure = type(e)(str(e))
      failure.__cause__ = e.__cause__

      link = e.__cause__

      while link is not None:
        link.__traceback__ = None
        link = link.__cause__ or link.__context__

      return failure

    # The response is read in full by now, and its stream, as httpx's own
    # transport builds it, still reaches the request.
    sent = response.request
    response.request = httpx.Request(sent.method, sent.url, headers=sent.headers)
    response.stream = httpx.ByteStream(response.content)

    return response

  def _serialize_data(self: "ApiClient", data: Any, content_type: str = "application/json") -> Any:
    """Serialize data for API requests.

    Args:
        data: Data to serialize
        content_type: Content type for serialization

    Returns:
        Serialized data
    """
    media_type = _media_type(content_type)

    if media_type == "application/json":
      if isinstance(data, str):
        try:
          return json.loads(data)

        except json.JSONDecodeError:
          return data

      return data

    elif media_type == "multipart/form-data":
      return data

    else:
      return str(data)

  def _deserialize_data(self: "ApiClient", response: httpx.Response) -> Any:
    """Deserialize API response data.

    Args:
        response: Response object to deserialize

    Returns:
        The parsed JSON for an ``application/json`` response, the raw
        ``bytes`` for an ``application/octet-stream`` one (a downloaded
        file), and the text for anything else.
    """
    media_type = _media_type(response.headers.get('content-type', ''))

    if media_type == 'application/json':
      try:
        return response.json()

      except json.JSONDecodeError as e:
        self.logger.warning(f"Failed to parse JSON response: {e}")
        return response.text

    elif media_type == 'application/octet-stream':
      return response.content

    else:
      return response.text

  def _handle_error(self: "ApiClient", response: httpx.Response, handler: ErrorHandler) -> Any:
    """Pass an error response to the error handler.

    Args:
        response: A response whose status is 400 or above.
        handler: The handler the failure goes to.

    Returns:
        Whatever the handler returns, when it does not raise.
    """
    error_message = f"API request failed with status {response.status_code}"

    try:
      error_data = response.json()

      if isinstance(error_data, dict) and isinstance(error_data.get('message'), str):
        error_message = error_data['message']

    except (json.JSONDecodeError, UnicodeDecodeError, KeyError):
      text = response.text

      if len(text) > _ERROR_BODY_LIMIT:
        text = f"{text[:_ERROR_BODY_LIMIT]}... ({len(text)} characters)"

      error_message = text or error_message

    # bw serve's only 403 is its Host/Origin guard, whose body says just
    # "Forbidden"; name the header so the caller can fix the client's URL.
    if response.status_code == 403:
      host = response.request.headers.get('Host')
      error_message = (
        f"{error_message}: bw serve accepts only Host localhost, 127.0.0.1 or [::1], or the --hostname it was"
        f" started with, at the port it listens on, and no Origin header; this request sent Host {host!r}"
      )

    category = category_for_status(response.status_code, error_message)

    return handler.handle(category, error_message, status_code=response.status_code)

  # ---------------------------------------------------------------------------
  # Public methods

  def _make_request_and_deserialize(self: "ApiClient", method: str, endpoint: str, **kwargs: Any) -> Any:
    r"""Make a request and deserialize the response.

    Args:
        method: HTTP method
        endpoint: API endpoint
        kwargs: Additional arguments for _make_request

    Returns:
        Deserialized response data, or the error handler's return value
    """
    response = self._make_request(method, endpoint, **kwargs)

    if not isinstance(response, httpx.Response):
      return response

    return self._deserialize_data(response)

  def get(self: "ApiClient", endpoint: str, params: Optional[Dict[str, Any]] = None) -> Any:
    """Make a GET request.

    Unvalidated: what is passed goes to ``bw serve`` as given, without the
    model checks a resource class makes first. ``bw serve`` can crash, or
    store the wrong thing, on a value it does not expect, so use a resource
    class where one covers the route.

    Results are not validated or masked either: they come back as parsed
    JSON, so a secret such as a login password is a plain ``str``, not a
    ``SecretStr``.

    Args:
        endpoint: API endpoint
        params: Query parameters

    Returns:
        Deserialized response data; ``bytes`` for an ``application/octet-stream`` body, which is how bw serve sends a file.
    """
    return self._make_request_and_deserialize('GET', endpoint, params=params)

  def post(self: "ApiClient", endpoint: str, data: RequestData = None, files: Optional[Dict[str, Any]] = None) -> Any:
    """Make a POST request.

    Unvalidated: what is passed goes to ``bw serve`` as given, without the
    model checks a resource class makes first. ``bw serve`` can crash, or
    store the wrong thing, on a value it does not expect, so use a resource
    class where one covers the route.

    Results are not validated or masked either: they come back as parsed
    JSON, so a secret such as a login password is a plain ``str``, not a
    ``SecretStr``.

    Args:
        endpoint: API endpoint
        data: Request body data
        files: Files to upload

    Returns:
        Deserialized response data
    """
    return self._make_request_and_deserialize('POST', endpoint, data=data, files=files)

  def put(self: "ApiClient", endpoint: str, data: RequestData = None) -> Any:
    """Make a PUT request.

    Unvalidated: what is passed goes to ``bw serve`` as given, without the
    model checks a resource class makes first. ``bw serve`` can crash, or
    store the wrong thing, on a value it does not expect, so use a resource
    class where one covers the route.

    Results are not validated or masked either: they come back as parsed
    JSON, so a secret such as a login password is a plain ``str``, not a
    ``SecretStr``.

    Args:
        endpoint: API endpoint
        data: Request body data

    Returns:
        Deserialized response data
    """
    return self._make_request_and_deserialize('PUT', endpoint, data=data)

  def delete(self: "ApiClient", endpoint: str) -> Any:
    """Make a DELETE request.

    Unvalidated: what is passed goes to ``bw serve`` as given, without the
    model checks a resource class makes first. ``bw serve`` can crash, or
    store the wrong thing, on a value it does not expect, so use a resource
    class where one covers the route.

    Results are not validated or masked either: they come back as parsed
    JSON, so a secret such as a login password is a plain ``str``, not a
    ``SecretStr``.

    Args:
        endpoint: API endpoint

    Returns:
        Deserialized response data
    """
    return self._make_request_and_deserialize('DELETE', endpoint)
