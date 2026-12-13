"""Filter builder for the DB CLI.

``uoishelpers.dataloaders.prepareSelect`` builds joins from foreign keys without
an explicit ON clause. That breaks as soon as two tables are connected by more
than one foreign key, which is exactly the case for ``roles``: it points at
``items`` twice (``item_id`` and ``subject_id``).

This module implements the same filter language but resolves every join through
the relationship's own ``primaryjoin``, so an ambiguous pair of foreign keys is
not a problem. The supported operators and the shape of ``where`` are the same as
in ``prepareSelect``, so existing CLI payloads keep working.
"""

from __future__ import annotations

import typing

import sqlalchemy
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import RelationshipProperty

JsonDict = dict[str, typing.Any]

# Operator name in the payload -> method on the SQLAlchemy column.
OPERATORS = {
    "_eq": "__eq__",
    "_lt": "__lt__",
    "_le": "__le__",
    "_gt": "__gt__",
    "_ge": "__ge__",
    "_in": "in_",
    "_like": "like",
    "_ilike": "ilike",
    "_startswith": "startswith",
    "_endswith": "endswith",
}


def _dropNone(value: typing.Any) -> typing.Any:
    """Remove ``None`` entries, so an unset filter does not narrow the result."""
    if isinstance(value, list):
        return [_dropNone(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {
        key: _dropNone(item)
        for key, item in value.items()
        if item is not None
    }


def _relationshipOf(model, name: str) -> RelationshipProperty | None:
    """Relationship property of ``model.name``, or ``None`` for a plain column."""
    attribute = getattr(model, name, None)
    if attribute is None:
        return None
    prop = getattr(attribute, "property", None)
    if isinstance(prop, RelationshipProperty):
        return prop
    return None


def _targetOf(relationship: RelationshipProperty):
    """Mapped class a relationship points at.

    SQLAlchemy 2.0 exposes the target as ``relationship.mapper``; older code
    paths may hand over ``entity`` or the class itself, so all are accepted.
    """
    mapper = getattr(relationship, "mapper", None)
    if mapper is not None:
        return mapper.class_
    entity = getattr(relationship, "entity", None)
    if entity is not None:
        return entity.class_ if hasattr(entity, "class_") else entity
    raise ValueError(f"cannot resolve the target of relationship {relationship}")


def _joinFor(statement, model, relationship: RelationshipProperty):
    """Join ``statement`` to the relationship target using its own ON clause.

    ``relationship.primaryjoin`` already names both sides, so the join is
    unambiguous even when the two tables are connected by several foreign keys.
    """
    target = _targetOf(relationship)
    return statement.join(target, relationship.primaryjoin)


def _applyAttribute(model, name: str, condition: JsonDict):
    """Build a comparison for one column."""
    keys = list(condition.keys())
    if len(keys) != 1:
        raise ValueError(
            f"filter on '{name}' must have exactly one operator, got {keys}"
        )
    operator_name = keys[0]
    value = condition[operator_name]

    method_name = OPERATORS.get(operator_name)
    if method_name is None:
        raise ValueError(
            f"unknown operator '{operator_name}' on '{name}', "
            f"use one of {sorted(OPERATORS)}"
        )

    column = getattr(model, name, None)
    if column is None:
        raise ValueError(f"'{name}' is not an attribute of {model.__name__}")

    method = getattr(column, method_name, None)
    if method is None:
        raise ValueError(
            f"operator '{operator_name}' cannot be applied to '{name}'"
        )
    return method(value)


def _apply(model, where: JsonDict, statement):
    """Translate one ``where`` node into a SQL condition and joins."""
    where = _dropNone(where)
    keys = list(where.keys())
    if len(keys) != 1:
        raise ValueError(
            f"a filter node must have exactly one key, got {keys}"
        )
    key = keys[0]
    value = where[key]

    if key == "_and":
        conditions = []
        for item in value:
            condition, statement = _apply(model, item, statement)
            conditions.append(condition)
        return and_(*conditions), statement

    if key == "_or":
        conditions = []
        for item in value:
            condition, statement = _apply(model, item, statement)
            conditions.append(condition)
        return or_(*conditions), statement

    relationship = _relationshipOf(model, key)
    if relationship is not None:
        target = _targetOf(relationship)
        statement = _joinFor(statement, model, relationship)
        condition, statement = _apply(target, value, statement)
        return condition, statement

    return _applyAttribute(model, key, value), statement


def buildFilterStatement(model, where: JsonDict):
    """Return a ``select(model)`` narrowed by ``where``.

    The shape of ``where`` is the same as in ``uoishelpers`` ``prepareSelect``:
    a nested dict of attribute names, relationship names and the operators
    ``_and``, ``_or`` and the comparison operators listed in :data:`OPERATORS`.
    """
    statement = select(model)
    condition, statement = _apply(model, where, statement)
    return statement.where(condition)
