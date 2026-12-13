"""Generate the language-agnostic conformance scenarios.

The scenarios are produced by running the independent reference algorithm in
``tests/reference/authz_reference.py``, never the production service. An
implementation that agrees with the generated file therefore agrees with the
rules, not with the Python code it is compared against.

Run it with::

    python -m tests.generate_conformance

The output is ``contract/conformance.json``. Regenerate it whenever the
authorization rules change; the file is committed so that a C# or Rust test
runner needs no Python.
"""

from __future__ import annotations

import datetime
import json
import pathlib
import uuid

from tests.reference import authz_reference as ref

#: The instant every expectation is computed at. Fixed, so the file is stable.
REFERENCE_TIME = datetime.datetime(2026, 6, 1, 12, 0, 0)

#: A window that ended before the reference time.
PAST_START = datetime.datetime(2020, 1, 1, 0, 0, 0)
PAST_END = datetime.datetime(2020, 1, 2, 0, 0, 0)

#: A window that starts after the reference time.
FUTURE_START = datetime.datetime(2999, 1, 1, 0, 0, 0)

OUTPUT_PATH = pathlib.Path(__file__).resolve().parent.parent / "contract" / "conformance.json"


class World:
    """A scenario world under construction.

    Keys are readable names; the generator maps them to deterministic UUIDs so
    the output file is stable across runs.
    """

    def __init__(self, name: str):
        self.name = name
        self._ids: dict[str, uuid.UUID] = {}
        self.items: list[dict] = []
        self.links: list[dict] = []
        self.role_types: list[dict] = []
        self.roles: list[dict] = []

    def key(self, name: str) -> uuid.UUID:
        """Deterministic identifier for a readable key."""
        if name not in self._ids:
            self._ids[name] = uuid.uuid5(uuid.NAMESPACE_URL, f"auth_core/{self.name}/{name}")
        return self._ids[name]

    def item(self, name: str, parent: str | None = None, type: str | None = None) -> "World":
        self.items.append({"key": name, "parent": parent, "type": type})
        return self

    def link(
        self,
        item: str,
        container: str,
        valid: bool = True,
        startdate: datetime.datetime | None = None,
        enddate: datetime.datetime | None = None,
    ) -> "World":
        self.links.append(
            {
                "item": item,
                "container": container,
                "valid": valid,
                "startdate": startdate.isoformat() if startdate else None,
                "enddate": enddate.isoformat() if enddate else None,
            }
        )
        return self

    def role_type(self, name: str, operations: list[str]) -> "World":
        self.role_types.append({"key": name, "operations": list(operations)})
        return self

    def role(
        self,
        item: str,
        subject: str,
        role_type: str,
        valid: bool = True,
        startdate: datetime.datetime | None = None,
        enddate: datetime.datetime | None = None,
    ) -> "World":
        self.roles.append(
            {
                "item": item,
                "subject": subject,
                "role_type": role_type,
                "valid": valid,
                "startdate": startdate.isoformat() if startdate else None,
                "enddate": enddate.isoformat() if enddate else None,
            }
        )
        return self

    # ------------------------------------------------------------- reference

    def to_reference_state(self) -> ref.RefState:
        """Build the in-memory state the reference algorithm consumes."""
        items = {}
        for entry in self.items:
            items[self.key(entry["key"])] = ref.RefItem(
                id=self.key(entry["key"]),
                parent_id=self.key(entry["parent"]) if entry["parent"] else None,
                type_id=self.key(entry["type"]) if entry["type"] else None,
            )

        links = tuple(
            ref.RefLink(
                item_id=self.key(entry["item"]),
                container_id=self.key(entry["container"]),
                startdate=_parse(entry["startdate"]),
                enddate=_parse(entry["enddate"]),
            )
            for entry in self.links
        )

        roletype_operations = tuple(
            ref.RefRoleTypeOperation(
                roletype_id=self.key(entry["key"]),
                operation_name=operation,
            )
            for entry in self.role_types
            for operation in entry["operations"]
        )

        roles = tuple(
            ref.RefRole(
                item_id=self.key(entry["item"]),
                subject_id=self.key(entry["subject"]),
                roletype_id=self.key(entry["role_type"]),
                startdate=_parse(entry["startdate"]),
                enddate=_parse(entry["enddate"]),
            )
            for entry in self.roles
        )

        return ref.RefState(
            items=items,
            links=links,
            roles=roles,
            roletype_operations=roletype_operations,
        )

    def to_json(self) -> dict:
        return {
            "items": self.items,
            "links": self.links,
            "role_types": self.role_types,
            "roles": self.roles,
        }


def _parse(value: str | None) -> datetime.datetime | None:
    return datetime.datetime.fromisoformat(value) if value else None


def _names(world: World, ids) -> list[str]:
    """Map identifiers back to readable keys, sorted for a stable file."""
    reverse = {world.key(name): name for name in world._ids}
    return sorted(reverse[item_id] for item_id in ids if item_id in reverse)


def _operations(world: World, mapping: dict) -> list[dict]:
    """``{id: set(operations)}`` to a sorted list of readable entries."""
    reverse = {world.key(name): name for name in world._ids}
    return [
        {"key": reverse[item_id], "operations": sorted(operations)}
        for item_id, operations in sorted(mapping.items(), key=lambda pair: str(pair[0]))
        if item_id in reverse
    ]


def build_scenario(world: World, description: str) -> dict:
    """Run the reference algorithm over ``world`` and record its answers."""
    state = world.to_reference_state()
    now = REFERENCE_TIME

    subjects = sorted({entry["subject"] for entry in world.roles})
    items = [entry["key"] for entry in world.items]
    operations = sorted(
        {operation for entry in world.role_types for operation in entry["operations"]}
    )
    scopes = ["direct", "ancestors", "containers"]

    # A scenario without roles still has to prove that every decision is a
    # denial, so the subjects are taken from the world even when no role uses
    # them. Items that are types are not subjects.
    if not subjects:
        type_keys = {entry["type"] for entry in world.items if entry["type"]}
        subjects = sorted(entry["key"] for entry in world.items if entry["key"] not in type_keys)
    if not operations:
        operations = ["Doc.Read"]

    authorize_cases = []
    for subject in subjects:
        for item in items:
            for operation in operations:
                for scope in scopes:
                    allowed = ref.authorize(
                        state, world.key(subject), world.key(item), operation, scope, now
                    )
                    authorize_cases.append(
                        {
                            "subject": subject,
                            "item": item,
                            "operation": operation,
                            "scope": scope,
                            "allowed": allowed,
                        }
                    )

    items_of_subject_cases = []
    subjects_on_item_cases = []
    lookup_items_cases = []
    lookup_subjects_cases = []
    operations_cases = []
    explain_cases = []

    for subject in subjects:
        for scope in scopes:
            mapping = ref.items_of_subject(state, world.key(subject), scope, now)
            items_of_subject_cases.append(
                {
                    "subject": subject,
                    "scope": scope,
                    "item_type": None,
                    "items": _operations(world, mapping),
                }
            )
            for operation in operations:
                found = ref.lookup_items(
                    state, world.key(subject), operation, scope, now
                )
                lookup_items_cases.append(
                    {
                        "subject": subject,
                        "operation": operation,
                        "scope": scope,
                        "item_type": None,
                        "items": _names(world, found),
                    }
                )

    for item in items:
        for scope in scopes:
            mapping = ref.subjects_on_item(state, world.key(item), scope, now)
            subjects_on_item_cases.append(
                {
                    "item": item,
                    "scope": scope,
                    "subject_type": None,
                    "subjects": _operations(world, mapping),
                }
            )
            for operation in operations:
                found = ref.lookup_subjects(
                    state, world.key(item), operation, scope, now
                )
                lookup_subjects_cases.append(
                    {
                        "item": item,
                        "operation": operation,
                        "scope": scope,
                        "subject_type": None,
                        "subjects": _names(world, found),
                    }
                )

    for subject in subjects:
        for item in items:
            for scope in scopes:
                mapping = ref.items_of_subject(state, world.key(subject), scope, now)
                granted = mapping.get(world.key(item), set())
                operations_cases.append(
                    {
                        "subject": subject,
                        "item": item,
                        "scope": scope,
                        "operations": sorted(granted),
                    }
                )
                for operation in operations:
                    allowed = ref.authorize(
                        state, world.key(subject), world.key(item), operation, scope, now
                    )
                    explain_cases.append(
                        {
                            "subject": subject,
                            "item": item,
                            "operation": operation,
                            "scope": scope,
                            "non_empty": allowed,
                        }
                    )

    return {
        "name": world.name,
        "description": description,
        "world": world.to_json(),
        "expect": {
            "authorize": authorize_cases,
            "items_of_subject": items_of_subject_cases,
            "subjects_on_item": subjects_on_item_cases,
            "lookup_items": lookup_items_cases,
            "lookup_subjects": lookup_subjects_cases,
            "operations_for_subject_on_item": operations_cases,
            "explain_non_empty": explain_cases,
        },
    }


# --------------------------------------------------------------------- worlds


def world_direct() -> tuple[World, str]:
    """A role on the item itself, and a subject that has nothing."""
    world = World("direct")
    world.item("doc")
    world.item("alice")
    world.item("bob")
    world.role_type("reader", ["Doc.Read"])
    world.role("doc", "alice", "reader")
    return world, "a direct role grants on the item and on nothing else"


def world_ancestors() -> tuple[World, str]:
    """A role on a parent reaches its descendants at scope ancestors."""
    world = World("ancestors")
    world.item("root")
    world.item("child", parent="root")
    world.item("grandchild", parent="child")
    world.item("alice")
    world.role_type("reader", ["Doc.Read"])
    world.role("root", "alice", "reader")
    return world, "a role on an ancestor reaches every descendant, and only at scope ancestors"


def world_containers() -> tuple[World, str]:
    """A role on a container reaches a linked member at scope containers."""
    world = World("containers")
    world.item("box")
    world.item("member")
    world.item("alice")
    world.link(item="member", container="box")
    world.role_type("reader", ["Doc.Read"])
    world.role("box", "alice", "reader")
    return world, "a role on a container reaches a linked member, and only at scope containers"


def world_link_single_hop() -> tuple[World, str]:
    """A permission obtained through a link must not travel through another."""
    world = World("link_single_hop")
    world.item("outer")
    world.item("middle")
    world.item("inner")
    world.item("alice")
    world.link(item="middle", container="outer")
    world.link(item="inner", container="middle")
    world.role_type("reader", ["Doc.Read"])
    world.role("outer", "alice", "reader")
    return world, "a link is crossed at most once: the inner member gets nothing"


def world_link_not_to_descendants() -> tuple[World, str]:
    """A link-derived permission must not reach descendants of the member."""
    world = World("link_not_to_descendants")
    world.item("box")
    world.item("member")
    world.item("member_child", parent="member")
    world.item("alice")
    world.link(item="member", container="box")
    world.role_type("reader", ["Doc.Read"])
    world.role("box", "alice", "reader")
    return world, "a link-derived permission is not propagated to descendants of the member"


def world_container_ancestors() -> tuple[World, str]:
    """A role on an ancestor of a container reaches the member."""
    world = World("container_ancestors")
    world.item("box_root")
    world.item("box", parent="box_root")
    world.item("member")
    world.item("alice")
    world.link(item="member", container="box")
    world.role_type("reader", ["Doc.Read"])
    world.role("box_root", "alice", "reader")
    return world, "a role on an ancestor of a container reaches the linked member"


def world_expired_role() -> tuple[World, str]:
    """An expired role grants nothing; a future role grants nothing either."""
    world = World("expired_role")
    world.item("past_doc")
    world.item("future_doc")
    world.item("alice")
    world.role_type("reader", ["Doc.Read"])
    world.role("past_doc", "alice", "reader", startdate=PAST_START, enddate=PAST_END)
    world.role("future_doc", "alice", "reader", startdate=FUTURE_START)
    return world, "a role outside its validity window grants nothing"


def world_expired_link() -> tuple[World, str]:
    """An expired link removes the path but leaves the role intact."""
    world = World("expired_link")
    world.item("box")
    world.item("member")
    world.item("alice")
    world.link(item="member", container="box", startdate=PAST_START, enddate=PAST_END)
    world.role_type("reader", ["Doc.Read"])
    world.role("box", "alice", "reader")
    return world, "an expired link removes the path; the role on the container still grants directly"


def world_no_type_inheritance() -> tuple[World, str]:
    """A role on a type must not reach its instances."""
    world = World("no_type_inheritance")
    world.item("doc_type")
    world.item("doc", type="doc_type")
    world.item("alice")
    world.role_type("reader", ["Doc.Read"])
    world.role("doc_type", "alice", "reader")
    return world, "a role on an item type is not inherited by its instances"


def world_no_group_inheritance() -> tuple[World, str]:
    """A role held by a group must not reach the group's members.

    The group is the *subject* of the role. Membership is expressed by the
    member being a child of the group in the item tree, which is exactly the
    relation that must not carry the role: the subject of a decision is never
    substituted by another subject.
    """
    world = World("no_group_inheritance")
    world.item("doc")
    world.item("group")
    world.item("member", parent="group")
    world.role_type("reader", ["Doc.Read"])
    world.role("doc", "group", "reader")
    return world, "a role held by a group is not inherited by the group's members"


def world_multiple_paths() -> tuple[World, str]:
    """One permission reachable through several independent paths."""
    world = World("multiple_paths")
    world.item("root")
    world.item("doc", parent="root")
    world.item("box")
    world.item("alice")
    world.link(item="doc", container="box")
    world.role_type("reader", ["Doc.Read"])
    world.role("root", "alice", "reader")
    world.role("box", "alice", "reader")
    world.role("doc", "alice", "reader")
    return world, "the same permission can come from a direct role, an ancestor and a container"


def world_two_operations() -> tuple[World, str]:
    """Two role types with different operations, held by different subjects."""
    world = World("two_operations")
    world.item("doc")
    world.item("alice")
    world.item("bob")
    world.role_type("reader", ["Doc.Read"])
    world.role_type("editor", ["Doc.Read", "Doc.Update"])
    world.role("doc", "alice", "reader")
    world.role("doc", "bob", "editor")
    return world, "operations are per role type: a reader cannot update"


def world_subject_type_filter() -> tuple[World, str]:
    """Subjects of one item type only."""
    world = World("subject_type_filter")
    world.item("user_type")
    world.item("doc")
    world.item("alice", type="user_type")
    world.item("service", type=None)
    world.role_type("reader", ["Doc.Read"])
    world.role("doc", "alice", "reader")
    world.role("doc", "service", "reader")
    return world, "a subject type filter narrows the subjects of an item"


def world_item_type_filter() -> tuple[World, str]:
    """Items of one type only, filtered after derivation."""
    world = World("item_type_filter")
    world.item("doc_type")
    world.item("folder_type")
    world.item("root")
    world.item("doc", parent="root", type="doc_type")
    world.item("folder", parent="root", type="folder_type")
    world.item("alice")
    world.role_type("reader", ["Doc.Read"])
    world.role("root", "alice", "reader")
    return world, "an item type filter is applied to the derived items, not to the role items"


def world_deep_tree() -> tuple[World, str]:
    """A deeper tree with a role in the middle."""
    world = World("deep_tree")
    world.item("l0")
    world.item("l1", parent="l0")
    world.item("l2", parent="l1")
    world.item("l3", parent="l2")
    world.item("l4", parent="l3")
    world.item("alice")
    world.item("bob")
    world.role_type("reader", ["Doc.Read"])
    world.role("l2", "alice", "reader")
    return world, "a role in the middle of a deep tree reaches only its own subtree"


def world_empty() -> tuple[World, str]:
    """No roles at all: every answer must be negative."""
    world = World("empty")
    world.item("doc")
    world.item("alice")
    world.role_type("reader", ["Doc.Read"])
    return world, "without a role every decision is a denial"


WORLDS = [
    world_direct,
    world_ancestors,
    world_containers,
    world_link_single_hop,
    world_link_not_to_descendants,
    world_container_ancestors,
    world_expired_role,
    world_expired_link,
    world_no_type_inheritance,
    world_no_group_inheritance,
    world_multiple_paths,
    world_two_operations,
    world_subject_type_filter,
    world_item_type_filter,
    world_deep_tree,
    world_empty,
]


def generate() -> dict:
    scenarios = []
    for factory in WORLDS:
        world, description = factory()
        scenarios.append(build_scenario(world, description))
    return {
        "version": 1,
        "reference_time": REFERENCE_TIME.isoformat(),
        "generated_by": "tests/generate_conformance.py",
        "note": (
            "Expectations are produced by the independent reference algorithm in "
            "tests/reference/authz_reference.py, not by the production service."
        ),
        "scenarios": scenarios,
    }


def main() -> int:
    document = generate()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    total = sum(
        len(cases)
        for scenario in document["scenarios"]
        for cases in scenario["expect"].values()
    )
    print(f"wrote {OUTPUT_PATH}")
    print(f"scenarios: {len(document['scenarios'])}, expectations: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
