"""Rules about the item tree that every write path must respect.

``parent_id`` is authoritative and ``path`` is derived from it. Both are written
only by the operations that enforce the cycle and path rules
(``ItemService.Create`` and ``ItemService.Move``). Everything else - a generic
service update, ``extraValues``, a CLI payload - must be refused, otherwise the
forward and reverse hierarchy lookups would disagree and a permission could be
derived from a stale path.

The rule lives here, next to the models, so the service layer and the CLI share
one definition instead of each re-implementing it.
"""

from __future__ import annotations

import typing

#: Columns that describe the position of an item in the tree.
TREE_ATTRIBUTES: tuple[str, ...] = ("parent_id", "path")

#: Error code reported for each of them.
TREE_ATTRIBUTE_CODES: dict[str, str] = {
    "parent_id": "tree_use_move",
    "path": "tree_path_readonly",
}


class TreeAttributeError(ValueError):
    """A write tried to set a tree attribute directly."""

    def __init__(self, attribute: str, location: str):
        super().__init__(
            f"{attribute} must be changed through ItemService.Move"
            if attribute == "parent_id"
            else "path is derived and cannot be set directly"
        )
        self.attribute = attribute
        self.code = TREE_ATTRIBUTE_CODES[attribute]
        self.location = location


def rejectTreeAttributes(values: typing.Mapping | None, location: str) -> None:
    """Raise :class:`TreeAttributeError` when ``values`` writes a tree attribute.

    ``values`` may be a mapping of attributes to write, or ``None``.
    """
    if not values:
        return
    for attribute in TREE_ATTRIBUTES:
        if attribute in values:
            raise TreeAttributeError(attribute, location)
