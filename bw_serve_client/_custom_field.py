"""The base class of the generated custom-field models.

``codegen`` makes ``FieldSchema`` and ``FieldResponseSchema`` subclasses of
:class:`CustomField` (``base-class-map`` in ``pyproject.toml``), so it must
not import the generated models.
"""

from __future__ import annotations

from typing import Any, Mapping, TypeVar

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import model_validator
from pydantic import SecretStr

#: The custom-field type Bitwarden masks.
HIDDEN = 1

_Field = TypeVar("_Field", bound="CustomField")


class CustomField(BaseModel):
  """A custom field whose value is a ``SecretStr`` when the field is hidden.

  A hidden field (``type`` 1) holds a secret, so its ``value`` is wrapped in
  ``SecretStr`` and shows in no repr, str or log record; read it with
  ``get_secret_value()``. Text, boolean and linked fields keep a plain
  ``str``. A request sends the real value: ``ApiClient`` reveals it as it
  sends.

  The wrapping runs on validation, on assignment to a field, and on
  ``model_copy``. A field built with ``model_construct`` is not wrapped,
  since pydantic validates nothing there.

  Attributes:
      model_config: Turns on ``validate_assignment``, so an assignment
          validates the assigned field and re-runs the wrapping.
  """

  model_config = ConfigDict(validate_assignment=True)

  # ---------------------------------------------------------------------------
  @model_validator(mode="after")
  def _hide_hidden_value(self: CustomField) -> CustomField:
    """Wrap a hidden field's value in ``SecretStr``.

    Returns:
        The model, its value wrapped when the field is hidden.
    """
    self._wrap_hidden_value()

    return self

  # ---------------------------------------------------------------------------
  def _wrap_hidden_value(self: CustomField) -> None:
    """Wrap the value in ``SecretStr`` when the field is hidden."""
    # Through __dict__: the fields are the subclass's, so this base cannot
    # name them to a type checker.
    fields = self.__dict__

    if fields.get("type") == HIDDEN and isinstance(fields.get("value"), str):
      fields["value"] = SecretStr(fields["value"])

  # ---------------------------------------------------------------------------
  def model_copy(self: _Field, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> _Field:
    """Copy the field, wrapping a hidden value that ``update`` set.

    pydantic does not validate ``update``, so the wrapping is applied here.

    Args:
        update: Values to change in the copy, unvalidated.
        deep: Copy deeply.

    Returns:
        The copy, its value wrapped when the field is hidden.
    """
    copy = super().model_copy(update=update, deep=deep)

    copy._wrap_hidden_value()

    return copy
