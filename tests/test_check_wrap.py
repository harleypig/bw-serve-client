"""Tests for the comment and docstring wrap check (check_wrap.py, #170).

Each case builds a line at a known length, so a test fails if the limit,
the character count or one of the exemptions moves.
"""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from _loader import load_tool
import pytest

if TYPE_CHECKING:
  from pathlib import Path

check_wrap = load_tool("check_wrap.py", "_bw_test_check_wrap")

WORDS = "word " * 30
Q = '"""'


def line(indent: str, prefix: str, length: int) -> str:
  """Build a line of several words that is exactly ``length`` characters.

  Args:
    indent: Leading whitespace.
    prefix: What follows the indent: a comment marker, or nothing.
    length: The length to cut the line to.

  Returns:
    The line, without a newline.
  """
  return (indent + prefix + WORDS)[: length - 1] + "x"


def findings(source: str) -> list[tuple[int, str]]:
  """Check a module's text and keep each finding's line and kind.

  Args:
    source: The module's text.

  Returns:
    ``(line, kind)`` per finding.
  """
  return [(finding.line, finding.kind) for finding in check_wrap.check_source("m.py", source)]


# -----------------------------------------------------------------------------
class TestComments:
  """A comment with a line to itself wraps at 78."""

  def test_limit(self: TestComments) -> None:
    """A 78-character comment passes and a 79-character one does not."""
    source = f"{line('  ', '# ', 78)}\n{line('  ', '# ', 79)}\n"

    assert findings(source) == [(2, "comment")]

  def test_inline_comment_is_not_checked(self: TestComments) -> None:
    """A comment after code takes the code line's limit, not 78."""
    source = f"x = 1  {line('', '# ', 100)}\n"

    assert findings(source) == []

  def test_characters_not_bytes(self: TestComments) -> None:
    """Characters are counted, so 78 em-dashes and spaces fit."""
    text = "# " + "\u2014 " * 37 + "\u2014x"

    assert len(text) == 78
    assert len(text.encode("utf-8")) > 78
    assert findings(text + "\n") == []

  def test_one_word_is_unbreakable(self: TestComments) -> None:
    """A URL alone after the marker cannot be wrapped, so it passes."""
    source = "# https://example.com/" + "a" * 80 + "\n"

    assert findings(source) == []

  def test_two_words_are_breakable(self: TestComments) -> None:
    """A URL after a word can move to its own line, so it is reported."""
    source = "# See https://example.com/" + "a" * 80 + "\n"

    assert findings(source) == [(1, "comment")]


# -----------------------------------------------------------------------------
class TestSeparators:
  """A separator runs to column 79."""

  @pytest.mark.parametrize("char", ["-", "#"])
  def test_separator_limit(self: TestSeparators, char: str) -> None:
    """A thin or thick separator passes at 79 and is reported at 80."""
    fill = "# " + "-" * 77 if char == "-" else "#" * 79
    source = f"{fill}\n{fill}{char}\n"

    assert findings(source) == [(2, "separator")]

  def test_indented_separator(self: TestSeparators) -> None:
    """The limit counts the indent, at every depth."""
    source = "  # " + "-" * 75 + "\n    # " + "-" * 75 + "\n"

    assert findings(source) == [(2, "separator")]


# -----------------------------------------------------------------------------
class TestDocstrings:
  """Every line of a docstring wraps at 78."""

  def test_module_class_and_function_docstrings(self: TestDocstrings) -> None:
    """Module, class, function and async function docstrings are checked."""
    long = line("", "", 77)
    source = textwrap.dedent(
      f"""\
      {Q}{long}{Q}


      class C:
        {Q}{long}{Q}


      def f():
        {Q}{long}{Q}


      async def g():
        {Q}Summary.

        {long}
        {Q}
      """
    )

    assert findings(source) == [(1, "docstring"), (5, "docstring"), (9, "docstring"), (15, "docstring")]

  def test_limit(self: TestDocstrings) -> None:
    """A docstring line passes at 78 characters and is reported at 79."""
    source = f'"""Summary.\n\n{line("", "", 78)}\n{line("", "", 79)}\n"""\n'

    assert findings(source) == [(4, "docstring")]

  def test_other_strings_are_not_checked(self: TestDocstrings) -> None:
    """A string that is not a docstring is code, so it is not checked."""
    long = line("", "", 100)
    source = f"x = 1\n{Q}{long}{Q}\nY = {Q}\n{long}\n{Q}\n"

    assert findings(source) == []

  def test_allowed_line(self: TestDocstrings) -> None:
    """A line in ``ALLOWED`` passes wherever it sits."""
    allowed = next(iter(check_wrap.ALLOWED))
    source = f"class C:\n  def f(self):\n    {allowed}\n    \"\"\"\n"

    assert len(source.splitlines()[2]) > check_wrap.LIMIT
    assert findings(source) == []


# -----------------------------------------------------------------------------
class TestMain:
  """The command reports each finding and exits 1 when there is any."""

  def test_clean_file(self: TestMain, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A file with nothing too long exits 0 and prints nothing."""
    path = tmp_path / "ok.py"
    path.write_text("# short\n", encoding="utf-8")

    assert check_wrap.main([str(path)]) == 0
    assert capsys.readouterr().out == ""

  def test_finding(self: TestMain, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A long comment exits 1 and names the file, line, length and limit."""
    path = tmp_path / "long.py"
    path.write_text("x = 1\n" + line("", "# ", 80) + "\n", encoding="utf-8")

    assert check_wrap.main([str(path)]) == 1
    assert capsys.readouterr().out == f"{path}:2: comment line is 80 characters (limit 78)\n"

  def test_unparseable_file(self: TestMain, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A file that does not parse exits 1 and says so, rather than passing."""
    path = tmp_path / "bad.py"
    path.write_text("def f(:\n", encoding="utf-8")

    assert check_wrap.main([str(path)]) == 1
    assert "cannot parse" in capsys.readouterr().out
