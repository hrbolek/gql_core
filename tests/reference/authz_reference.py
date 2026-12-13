"""Reference implementation of the authorization algorithm.

This module is a test oracle. It is deliberately naive: it loads the whole
relevant state into memory and walks it step by step, so it can be read against
the specification line by line. It must never be used in production.

The rules it implements:

``DIRECT``
    roles on the item itself.

``ANCESTORS``
    roles on the item and on its ancestors. ``Link`` is not followed.

``CONTAINERS``
    roles on the item, on its ancestors, on the containers the item is directly
    linked into, and on the ancestors of those containers.

Transitivity limits:

* ``Link`` is crossed at most once per authorization path,
* ``Link`` is evaluated only for the original item, never for its ancestors,
* a container is never followed into another container,
* a permission obtained through ``Link`` is not propagated to descendants of
  the member,
* permissions are not inherited from an item type to its instances,
* roles granted to a group are not inherited by the group's members.

Roles and links are independent: an expired link removes the path, it does not
touch the role.
"""

from __future__ import annotations

import dataclasses
import datetime
import uuid


@dataclasses.dataclass(frozen=True)
class RefItem:
    id: uuid.UUID
    parent_id: uuid.UUID | None = None
    type_id: uuid.UUID | None = None


@dataclasses.dataclass(frozen=True)
class RefLink:
    item_id: uuid.UUID
    container_id: uuid.UUID
    startdate: datetime.datetime | None = None
    enddate: datetime.datetime | None = None

    def valid_at(self, now: datetime.datetime) -> bool:
        """Same rule as ``LinkModel.valid``: a missing bound is no bound."""
        if self.startdate is not None and self.enddate is not None:
            return self.startdate <= now <= self.enddate
        if self.startdate is not None:
            return self.startdate <= now
        if self.enddate is not None:
            return now <= self.enddate
        return True


@dataclasses.dataclass(frozen=True)
class RefRole:
    item_id: uuid.UUID
    subject_id: uuid.UUID
    roletype_id: uuid.UUID
    startdate: datetime.datetime | None = None
    enddate: datetime.datetime | None = None

    def valid_at(self, now: datetime.datetime) -> bool:
        """Same rule as ``RoleModel.valid``."""
        if self.startdate is not None and self.enddate is not None:
            return self.startdate <= now <= self.enddate
        if self.startdate is not None:
            return self.startdate <= now
        if self.enddate is not None:
            return now <= self.enddate
        return True


@dataclasses.dataclass(frozen=True)
class RefRoleTypeOperation:
    roletype_id: uuid.UUID
    operation_name: str


@dataclasses.dataclass(frozen=True)
class RefState:
    """Everything the algorithm needs, loaded into memory."""

    items: dict
    links: tuple
    roles: tuple
    roletype_operations: tuple

    def item(self, item_id) -> RefItem | None:
        return self.items.get(item_id)

    def ancestors(self, item_id) -> list:
        """``item_id`` and its ancestors, nearest first, cycle safe."""
        result = []
        seen = set()
        current = item_id
        while current is not None and current not in seen:
            seen.add(current)
            result.append(current)
            item = self.items.get(current)
            current = item.parent_id if item is not None else None
        return result

    def descendants(self, item_id) -> list:
        """``item_id`` and everything below it, cycle safe."""
        result = []
        seen = set()
        stack = [item_id]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            result.append(current)
            for item in self.items.values():
                if item.parent_id == current:
                    stack.append(item.id)
        return result

    def valid_links_from(self, item_id, now) -> list:
        """Links whose content is ``item_id`` and that are valid at ``now``."""
        return [
            link
            for link in self.links
            if link.item_id == item_id and link.valid_at(now)
        ]

    def valid_links_into(self, container_ids, now) -> list:
        """Links whose container is in ``container_ids`` and valid at ``now``."""
        containers = set(container_ids)
        return [
            link
            for link in self.links
            if link.container_id in containers and link.valid_at(now)
        ]

    def operations_of_roletype(self, roletype_id) -> set:
        return {
            row.operation_name
            for row in self.roletype_operations
            if row.roletype_id == roletype_id
        }


def _role_operations(state: RefState, role: RefRole) -> set:
    return state.operations_of_roletype(role.roletype_id)


def _roles_on(state: RefState, item_ids, now) -> list:
    wanted = set(item_ids)
    return [
        role
        for role in state.roles
        if role.item_id in wanted and role.valid_at(now)
    ]


def authorization_item_ids(state: RefState, item_id, scope, now) -> list:
    """Items whose roles count for ``item_id`` at ``scope``.

    This is the forward direction: which items do I look at when deciding about
    ``item_id``.
    """
    if scope == "direct":
        return [item_id]

    if scope == "ancestors":
        return state.ancestors(item_id)

    if scope == "containers":
        result = list(state.ancestors(item_id))
        # Link is crossed only for the original item, never for its ancestors.
        for link in state.valid_links_from(item_id, now):
            for ancestor_id in state.ancestors(link.container_id):
                if ancestor_id not in result:
                    result.append(ancestor_id)
        return result

    raise ValueError(f"unknown scope {scope!r}")


def effective_permissions(state: RefState, scope, now) -> set:
    """The whole logical set of ``(subject_id, item_id, operation_name)``.

    Built by asking, for every item, which roles count for it at ``scope``.
    This is the definition every other function must agree with.
    """
    result = set()
    for item_id in state.items:
        for role in _roles_on(state, authorization_item_ids(state, item_id, scope, now), now):
            for operation_name in _role_operations(state, role):
                result.add((role.subject_id, item_id, operation_name))
    return result


def authorize(state: RefState, subject_id, item_id, operation_name, scope, now) -> bool:
    """Whether ``subject_id`` may do ``operation_name`` on ``item_id``."""
    if subject_id is None or item_id is None or operation_name is None:
        return False
    if item_id not in state.items:
        return False
    item_ids = authorization_item_ids(state, item_id, scope, now)
    for role in _roles_on(state, item_ids, now):
        if role.subject_id != subject_id:
            continue
        if operation_name in _role_operations(state, role):
            return True
    return False


def items_of_subject(state: RefState, subject_id, scope, now, item_type_id=None) -> dict:
    """``item_id -> set(operation_name)`` for one subject.

    The type filter is applied to the resulting items, never to the items that
    carry the source role.
    """
    if subject_id is None:
        return {}

    result: dict = {}
    for item_id in state.items:
        item_ids = authorization_item_ids(state, item_id, scope, now)
        for role in _roles_on(state, item_ids, now):
            if role.subject_id != subject_id:
                continue
            result.setdefault(item_id, set()).update(_role_operations(state, role))

    if item_type_id is not None:
        result = {
            item_id: operations
            for item_id, operations in result.items()
            if state.items[item_id].type_id == item_type_id
        }
    return result


def subjects_on_item(state: RefState, item_id, scope, now, subject_type_id=None) -> dict:
    """``subject_id -> set(operation_name)`` for one item."""
    if item_id is None or item_id not in state.items:
        return {}

    item_ids = authorization_item_ids(state, item_id, scope, now)
    result: dict = {}
    for role in _roles_on(state, item_ids, now):
        result.setdefault(role.subject_id, set()).update(_role_operations(state, role))

    if subject_type_id is not None:
        result = {
            subject_id: operations
            for subject_id, operations in result.items()
            if subject_id in state.items
            and state.items[subject_id].type_id == subject_type_id
        }
    return result


def lookup_items(state: RefState, subject_id, operation_name, scope, now, item_type_id=None) -> set:
    """Items on which ``subject_id`` may do ``operation_name``."""
    result = set()
    for item_id, operations in items_of_subject(
        state, subject_id, scope, now, item_type_id=item_type_id
    ).items():
        if operation_name in operations:
            result.add(item_id)
    return result


def lookup_subjects(state: RefState, item_id, operation_name, scope, now, subject_type_id=None) -> set:
    """Subjects that may do ``operation_name`` on ``item_id``."""
    result = set()
    for subject_id, operations in subjects_on_item(
        state, item_id, scope, now, subject_type_id=subject_type_id
    ).items():
        if operation_name in operations:
            result.add(subject_id)
    return result
