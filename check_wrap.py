#!/usr/bin/env python3

"""Check that Python comments and docstrings wrap at 78 columns.

Code lines may run to 132 columns, but comments and docstrings wrap
at 78 (CONVENTIONS.md). This reports every full-line comment and every
docstring line longer than that, counting characters rather than bytes,
and exits 1 if it found any.

Two kinds of line are held to a different bar:

* A separator comment (``# ---`` or ``####``) runs to column 79.
* A line that is a single word after its indent and comment marker, such
  as a long URL, cannot be broken, so it is not checked.

* A line in ``ALLOWED`` must stay whole for another check's sake.

A comment that shares its line with code is not checked: the code sets
that line's length.

Usage: ``check_wrap.py FILE...``
"""

from __future__ import annotations

import ast
import io
from pathlib import Path
import re
import sys
import tokenize
from typing import Iterator, List, NamedTuple, Sequence, Set

LIMIT = 78
SEPARATOR_LIMIT = 79

# A thin (# ---) or thick (####) separator, nothing else on the line.
SEPARATOR = re.compile(r"^\s*#(?:\s*-{3,}|#{3,})\s*$")

# Lines matched by their text, stripped of indent, so they hold wherever
# the line moves. A resource method's summary line is its route's spec
# summary, verbatim on one line (tests/test_docstrings.py), so a summary
# too long to fit cannot be wrapped or reworded.
ALLOWED = frozenset(
  {
    '"""Retrieve the number of times a password has been exposed for a login item.',
  }
)


# -----------------------------------------------------------------------------
class Finding(NamedTuple):
  """One line over its limit.

  Attributes:
    path: The file the line is in.
    line: The 1-based line number.
    length: The line's length in characters.
    limit: The limit it is over.
    kind: ``comment``, ``separator`` or ``docstring``.
  """

  path: str
  line: int
  length: int
  limit: int
  kind: str

  def __str__(self: Finding) -> str:
    """Format the finding for the terminal.

    Returns:
      ``path:line: message``.
    """
    return f"{self.path}:{self.line}: {self.kind} line is {self.length} characters (limit {self.limit})"


# -----------------------------------------------------------------------------
def docstring_lines(tree: ast.AST) -> Iterator[int]:
  """Yield the line number of every physical line inside a docstring.

  Args:
    tree: A parsed module.

  Yields:
    1-based line numbers, from each docstring's opening quotes to its
    closing ones.
  """
  for node in ast.walk(tree):
    if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
      continue

    body = node.body

    if not body or not isinstance(body[0], ast.Expr):
      continue

    value = body[0].value

    if isinstance(value, ast.Constant) and isinstance(value.value, str):
      yield from range(value.lineno, (value.end_lineno or value.lineno) + 1)


# -----------------------------------------------------------------------------
def comment_lines(source: str) -> Iterator[int]:
  """Yield the line number of every comment that has a line to itself.

  Args:
    source: The module's text.

  Yields:
    1-based line numbers of comments with only whitespace before them.
  """
  for token in tokenize.generate_tokens(io.StringIO(source).readline):
    if token.type == tokenize.COMMENT and not token.line[: token.start[1]].strip():
      yield token.start[0]


# -----------------------------------------------------------------------------
def unbreakable(text: str) -> bool:
  """Say whether a line is one word after its indent and comment marker.

  Args:
    text: The physical line, without its newline.

  Returns:
    True when wrapping cannot shorten the line.
  """
  return len(text.strip().lstrip("#").split()) <= 1


# -----------------------------------------------------------------------------
def check_source(path: str, source: str) -> List[Finding]:
  """Find the comment and docstring lines in one module that are too long.

  A source that does not parse raises ``SyntaxError`` from ``ast.parse``.

  Args:
    path: The name to report findings under.
    source: The module's text.

  Returns:
    The findings, in line order.
  """
  lines = source.splitlines()

  # Parsed first: tokenize fails on a broken file with a less useful error.
  docstrings: Set[int] = set(docstring_lines(ast.parse(source, filename=path)))
  comments: Set[int] = set(comment_lines(source))
  findings = []

  for number in sorted(comments | docstrings):
    text = lines[number - 1]

    if number in comments and SEPARATOR.match(text):
      kind, limit = "separator", SEPARATOR_LIMIT

    elif number in comments:
      kind, limit = "comment", LIMIT

    else:
      kind, limit = "docstring", LIMIT

    if len(text) <= limit or text.strip() in ALLOWED:
      continue

    if kind == "separator" or not unbreakable(text):
      findings.append(Finding(path, number, len(text), limit, kind))

  return findings


# -----------------------------------------------------------------------------
def main(argv: Sequence[str]) -> int:
  """Check each named file and report what is too long.

  Args:
    argv: The paths to check.

  Returns:
    0 when every line fits, 1 when any does not or a file does not parse.
  """
  status = 0

  for path in argv:
    try:
      findings = check_source(path, Path(path).read_text(encoding="utf-8"))

    except SyntaxError as error:
      print(f"{path}:{error.lineno}: cannot parse: {error.msg}")
      status = 1
      continue

    for finding in findings:
      print(finding)
      status = 1

  return status


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
