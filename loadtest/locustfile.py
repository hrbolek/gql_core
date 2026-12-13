"""Locust benchmark for every auth_core implementation.

One container, one locustfile, three implementation user classes. The benchmark
either loads all three at the same time (``parallel``) or one after another with
identical parameters (``sequential``).

Run it through the stack compose file::

    docker compose --profile loadtest up -d locust
    open http://localhost:8089

or headless, which is what CI does::

    docker compose --profile loadtest run --rm locust --headless --only-summary

Environment
-----------
``AUTH_CORE_ADMIN_KEY``
    Key of the administrative API. Required: the benchmark builds its own data.
``AUTH_CORE_MODE``
    ``parallel`` (default) or ``sequential``. See "Modes" below.
``AUTH_CORE_SEED``
    Seed of the data generator. The same seed produces the same dataset on every
    implementation, which is what makes the numbers comparable.
``AUTH_CORE_ITEMS``, ``AUTH_CORE_SUBJECTS``, ``AUTH_CORE_CONTAINERS``
    Size of the dataset.
``AUTH_CORE_BATCH_SIZE``, ``AUTH_CORE_PAIR_COUNT``
    Size of one authorization batch and of one pairs request.
``AUTH_CORE_TIMEOUT``
    Timeout of one measured HTTP request, in seconds.
``AUTH_CORE_STAGES``
    Staircase, ``users:seconds`` pairs. Users are **per implementation**.
``AUTH_CORE_SHAPE``
    ``stages`` (default) or ``off``.

Modes
-----
``parallel``
    All three implementations are loaded at the same time. One Locust run, one
    table, three rows per request. This is the mode for comparing throughput on
    the same host under the same conditions.

``sequential``
    One implementation at a time, with identical parameters, each in its own
    Locust run. This is the mode for a host where three services competing for
    the same CPU would distort the result: each implementation gets the machine
    to itself.

Both modes use this file and this container. ``sequential`` is driven by
``run_benchmark.sh``, which starts one Locust run per implementation and writes
one CSV per run.

Data
----
The dataset is generated from a seed, not from ``random`` without one. Every
implementation therefore receives a structurally equivalent world: the same
tree shape, the same container membership, the same roles, the same subjects.
Without that, a difference in the table could be a difference in the data.

The dataset is built **before** the measured run and is not part of the latency.
It is also purged first, so running the benchmark twice does not accumulate
items, roles and links in the database.

What it measures
----------------
The shapes an integrating application actually uses:

* ``authorize`` - one item, one subject, one operation (the hot path),
* ``authorize_batch`` - a batch of items in one round trip,
* ``authorize_pairs`` - several subject/operation pairs on one item,
* ``lookup_items`` - the identifier set for a filter,
* ``lookup_subjects`` - the approvers of an item,
* ``explain`` - the paths behind a decision,
* ``items_of_subject`` - the reverse direction,
* ``health`` - liveness, which also proves the database is reachable.

Every measured request name carries the implementation, the operation, the scope
and the batch size, so the Locust table can be read without guessing which row
is which::

    Python authorize Read ancestors [1 item]
    CSharp authorize Update containers [50 items]
    Rust lookup_items Approve direct
"""

from __future__ import annotations

import json
import os
import random
import urllib.error
import urllib.request
import uuid

from locust import HttpUser, LoadTestShape, between, events, task

# ------------------------------------------------------------------ constants

#: Operations the dataset grants.
READ = "LoadTest.Read"
UPDATE = "LoadTest.Update"
APPROVE = "LoadTest.Approve"

OPERATIONS = [READ, UPDATE, APPROVE]

#: Scopes a request can ask for.
SCOPES = ["direct", "ancestors", "containers"]

#: Prefix of every entity the benchmark creates. The purge step deletes by this
#: prefix, so a repeated run starts from an empty dataset instead of growing it.
MARKER = "loadtest"

#: Name of the item type that marks benchmark items.
ITEM_TYPE_NAME = f"{MARKER}-item"
SUBJECT_TYPE_NAME = f"{MARKER}-user"
CONTAINER_TYPE_NAME = f"{MARKER}-container"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise RuntimeError(f"{name} must be an integer, got {raw!r}") from error
    if value < 0:
        raise RuntimeError(f"{name} must not be negative, got {value}")
    return value


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError as error:
        raise RuntimeError(f"{name} must be a number, got {raw!r}") from error
    if value <= 0:
        raise RuntimeError(f"{name} must be positive, got {value}")
    return value


class Settings:
    """Benchmark parameters, read once from the environment.

    A malformed value is a configuration error, not something to guess around: a
    benchmark that silently runs a different shape than the one asked for
    produces numbers nobody can compare.
    """

    def __init__(self) -> None:
        self.seed = _env_int("AUTH_CORE_SEED", 20261213)
        self.items = _env_int("AUTH_CORE_ITEMS", 200)
        self.subjects = _env_int("AUTH_CORE_SUBJECTS", 20)
        self.containers = _env_int("AUTH_CORE_CONTAINERS", 5)
        self.batch_size = _env_int("AUTH_CORE_BATCH_SIZE", 50)
        self.pair_count = _env_int("AUTH_CORE_PAIR_COUNT", 5)
        self.timeout = _env_float("AUTH_CORE_TIMEOUT", 10.0)
        self.mode = os.environ.get("AUTH_CORE_MODE", "parallel").lower()

        if self.mode not in ("parallel", "sequential"):
            raise RuntimeError(
                f"AUTH_CORE_MODE must be 'parallel' or 'sequential', got {self.mode!r}"
            )
        if self.items < 1:
            raise RuntimeError("AUTH_CORE_ITEMS must be at least 1")
        if self.subjects < 1:
            raise RuntimeError("AUTH_CORE_SUBJECTS must be at least 1")
        if self.containers < 1:
            raise RuntimeError("AUTH_CORE_CONTAINERS must be at least 1")
        if self.batch_size < 1:
            raise RuntimeError("AUTH_CORE_BATCH_SIZE must be at least 1")
        if self.pair_count < 1:
            raise RuntimeError("AUTH_CORE_PAIR_COUNT must be at least 1")

    def describe(self) -> str:
        return (
            f"mode={self.mode} seed={self.seed} items={self.items} "
            f"subjects={self.subjects} containers={self.containers} "
            f"batch={self.batch_size} pairs={self.pair_count} "
            f"timeout={self.timeout}s"
        )


SETTINGS = Settings()


def admin_key() -> str:
    key = os.environ.get("AUTH_CORE_ADMIN_KEY")
    if not key:
        raise RuntimeError("AUTH_CORE_ADMIN_KEY must be set: the benchmark builds its own data")
    return key


# ---------------------------------------------------------------------- world


class World:
    """The dataset one implementation is measured against.

    Built from a seed, so every implementation receives a structurally
    equivalent world. The identifiers are generated locally and sent to the
    service, so the same key means the same entity on every implementation and
    the equivalence check can compare answers by key.
    """

    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")
        self.key = admin_key()
        self.subjects: list[str] = []
        self.items: list[str] = []
        self.containers: list[str] = []
        self.operations = list(OPERATIONS)

    # ------------------------------------------------------------- transport

    def _request(self, method: str, path: str, payload=None, admin: bool = False):
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if admin:
            headers["X-Admin-Key"] = self.key

        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers=headers
        )
        with urllib.request.urlopen(request, timeout=SETTINGS.timeout) as response:
            body = response.read().decode()
            return json.loads(body) if body else None

    def post(self, path: str, payload, admin: bool = False):
        return self._request("POST", path, payload, admin=admin)

    def get(self, path: str, params: dict | None = None):
        if params:
            query = "&".join(
                f"{key}={value}" for key, value in params.items() if value is not None
            )
            path = f"{path}?{query}"
        return self._request("GET", path)

    def delete(self, path: str, admin: bool = True):
        return self._request("DELETE", path, admin=admin)

    # ---------------------------------------------------------------- purge

    def purge(self) -> None:
        """Delete everything a previous benchmark run created.

        A repeated run must not accumulate items, roles and links: the dataset
        would grow, the queries would get slower, and two runs would not be
        comparable. The purge is driven by the marker in the type names, so it
        never touches data that was not created by the benchmark.

        The order is fixed and matters: roles and links reference items, so they
        go first, then the items, then the types. The service refuses to delete
        an item that still has dependents, which is exactly the guarantee this
        relies on — the purge never forces a delete through a path the service
        would reject.

        Everything is collected up front and deleted in flat passes. A recursive
        walk would issue one request per item and one per child, which on a few
        hundred items is slow enough to look like a hang.
        """
        item_type_ids = []
        for type_name in (ITEM_TYPE_NAME, SUBJECT_TYPE_NAME, CONTAINER_TYPE_NAME):
            item_type_ids.extend(
                entry["id"] for entry in self._find_item_types(type_name)
            )

        # Every item the benchmark created. The type listing is the primary
        # source, but a previous run may have left items whose type row is gone,
        # so the deterministic identifiers are probed as well. Without that a
        # repeated run would collide on the identifier and fail with a 404.
        item_ids: list[str] = []
        for type_id in item_type_ids:
            item_ids.extend(self._items_of_type(type_id))
        item_ids.extend(self._known_item_ids())
        item_ids = list(dict.fromkeys(item_ids))

        if not item_ids and not item_type_ids:
            return

        # 1) roles on any of those items, and roles held by them as subjects.
        for item_id in item_ids:
            for role in self._roles_on_item(item_id):
                self._ignore(self.delete, f"/admin/roles/{role['id']}")

        # 2) links in both directions. A container is an item too, so its
        #    members are found through the container side.
        for item_id in item_ids:
            for link in self._links_of_item(item_id):
                self._ignore(self.delete, f"/admin/links/{link['id']}")
            for link in self._members_of(item_id):
                self._ignore(self.delete, f"/admin/links/{link['id']}")

        # 3) items, children before parents. The tree is walked once from the
        #    roots, so a parent is never deleted while a child still exists.
        for item_id in self._deletion_order(item_ids):
            self._ignore(self.delete, f"/admin/items/{item_id}")

        # 4) the types themselves. A type is an item too, so it is deleted the
        #    same way; it only succeeds once no item uses it as `type_id`, which
        #    is why this pass comes after the items.
        for type_id in item_type_ids:
            self._ignore(self.delete, f"/admin/items/{type_id}")

        # 5) role types and their operation assignments.
        for role_type in self._find_role_types():
            for name in self._operations_of_role_type(role_type["id"]):
                self._ignore(
                    self.delete, f"/admin/roletypes/{role_type['id']}/operations/{name}"
                )

    def _deletion_order(self, item_ids: list[str]) -> list[str]:
        """Order items so a child is deleted before its parent.

        The service refuses to delete an item that still has children, so the
        order is not cosmetic: a wrong order leaves the whole subtree behind.
        Depth is computed from the parent chain, deepest first.
        """
        wanted = set(item_ids)
        depth: dict[str, int] = {}

        def depth_of(item_id: str, seen: set[str]) -> int:
            if item_id in depth:
                return depth[item_id]
            if item_id in seen:
                # A cycle should be impossible; treat it as a root so the purge
                # still makes progress instead of recursing forever.
                return 0
            seen.add(item_id)
            parent = self._parent_of(item_id)
            value = 0 if parent is None or parent not in wanted else depth_of(parent, seen) + 1
            depth[item_id] = value
            return value

        for item_id in item_ids:
            depth_of(item_id, set())

        return sorted(item_ids, key=lambda item_id: depth.get(item_id, 0), reverse=True)

    def _parent_of(self, item_id: str) -> str | None:
        try:
            return self.get(f"/items/{item_id}").get("parent_id")
        except urllib.error.HTTPError:
            return None

    def _known_item_ids(self) -> list[str]:
        """Identifiers the generator would produce, whether or not they exist.

        A previous run may have left an item whose type row is already gone, so
        the type listing cannot find it. The identifiers are deterministic, so
        they can be probed directly. A missing one is simply skipped.
        """
        candidates: list[str] = []
        for index in range(SETTINGS.items):
            candidates.append(self._identifier("item", index))
        for index in range(SETTINGS.subjects):
            candidates.append(self._identifier("subject", index))
        for index in range(SETTINGS.containers):
            candidates.append(self._identifier("container", index))

        existing: list[str] = []
        for item_id in candidates:
            try:
                self.get(f"/items/{item_id}")
            except urllib.error.HTTPError:
                continue
            existing.append(item_id)
        return existing

    def _find_item_types(self, name: str) -> list[dict]:
        try:
            types = self.get("/itemtypes")
        except urllib.error.HTTPError:
            return []
        return [entry for entry in types if entry.get("name") == name]

    def _items_of_type(self, type_id: str) -> list[str]:
        try:
            items = self.get(f"/itemtypes/{type_id}/items")
        except urllib.error.HTTPError:
            return []
        return [entry["id"] for entry in items]

    def _find_role_types(self) -> list[dict]:
        try:
            role_types = self.get("/roletypes")
        except urllib.error.HTTPError:
            return []
        return [
            entry
            for entry in role_types
            if (entry.get("name") or "").startswith(MARKER)
        ]

    def _roles_on_item(self, item_id: str) -> list[dict]:
        try:
            return self.get(f"/items/{item_id}/roles")
        except urllib.error.HTTPError:
            return []

    def _links_of_item(self, item_id: str) -> list[dict]:
        """Links where the item is the content."""
        try:
            return self.get(f"/items/{item_id}/containers")
        except urllib.error.HTTPError:
            return []

    def _members_of(self, container_id: str) -> list[dict]:
        """Links where the item is the container."""
        try:
            return self.get(f"/containers/{container_id}/members")
        except urllib.error.HTTPError:
            return []

    def _operations_of_role_type(self, role_type_id: str) -> list[str]:
        try:
            return self.get(f"/roletypes/{role_type_id}/operations")
        except urllib.error.HTTPError:
            return []

    @staticmethod
    def _ignore(call, *args, **kwargs) -> None:
        """Run a cleanup call, ignoring a failure.

        A purge is best effort: a row that is already gone is not an error, and
        a failure to delete one row must not stop the rest of the cleanup.
        """
        try:
            call(*args, **kwargs)
        except (urllib.error.HTTPError, urllib.error.URLError):
            pass

    # ---------------------------------------------------------------- build

    def build(self) -> None:
        """Create the dataset from the seed.

        The generator is seeded, so every implementation receives the same tree
        shape, the same container membership and the same roles. The identifiers
        are derived from the seed as well, so the equivalence check can compare
        answers by key across implementations.
        """
        generator = random.Random(SETTINGS.seed)

        # A rebuild must start from an empty in-memory state as well as an empty
        # database. Without this the second build would pick a parent from the
        # previous run, whose row the purge has just deleted.
        self.subjects = []
        self.items = []
        self.containers = []

        self.purge()

        item_type = self.post(
            "/admin/itemtypes", {"name": ITEM_TYPE_NAME}, admin=True
        )
        subject_type = self.post(
            "/admin/itemtypes", {"name": SUBJECT_TYPE_NAME}, admin=True
        )
        container_type = self.post(
            "/admin/itemtypes", {"name": CONTAINER_TYPE_NAME}, admin=True
        )

        for operation in self.operations:
            self._ignore(
                self.post, "/admin/operations", {"name": operation}, admin=True
            )

        reader = self._role_type(f"{MARKER}-reader", READ)
        editor = self._role_type(f"{MARKER}-editor", UPDATE)
        approver = self._role_type(f"{MARKER}-approver", APPROVE)
        role_types = [reader, editor, approver]

        # Subjects: the actors of every decision.
        for index in range(SETTINGS.subjects):
            subject = self.post(
                "/admin/items",
                {
                    "id": self._identifier("subject", index),
                    "type_id": subject_type["id"],
                },
                admin=True,
            )
            self.subjects.append(subject["id"])

        # A tree: one root, then children under a seeded parent, so `ancestors`
        # has depth and the shape is identical on every implementation.
        root = self.post(
            "/admin/items",
            {"id": self._identifier("item", 0), "type_id": item_type["id"]},
            admin=True,
        )
        self.items.append(root["id"])

        for index in range(1, SETTINGS.items):
            parent = generator.choice(self.items)
            item = self.post(
                "/admin/items",
                {
                    "id": self._identifier("item", index),
                    "type_id": item_type["id"],
                    "parent_id": parent,
                },
                admin=True,
            )
            self.items.append(item["id"])

        # Containers, each linked to a seeded slice of the items.
        for index in range(SETTINGS.containers):
            container = self.post(
                "/admin/items",
                {
                    "id": self._identifier("container", index),
                    "type_id": container_type["id"],
                },
                admin=True,
            )
            self.containers.append(container["id"])

        for index, item_id in enumerate(self.items):
            container_id = self.containers[index % len(self.containers)]
            self.post(
                "/admin/links",
                {"item_id": item_id, "container_id": container_id},
                admin=True,
            )

        # Roles on the root: every subject gets one, so `ancestors` returns a
        # non-trivial set for every subject.
        for index, subject_id in enumerate(self.subjects):
            self.post(
                "/admin/roles",
                {
                    "item_id": root["id"],
                    "roletype_id": role_types[index % len(role_types)]["id"],
                    "subject_id": subject_id,
                },
                admin=True,
            )

        # Roles on the containers: this is what makes scope `containers` grant
        # through a Link. Without them the scope would be measured but never
        # exercised, and a defect in the Link traversal would not show up.
        for index, container_id in enumerate(self.containers):
            for offset in range(2):
                subject_id = self.subjects[(index * 2 + offset) % len(self.subjects)]
                self.post(
                    "/admin/roles",
                    {
                        "item_id": container_id,
                        "roletype_id": role_types[(index + offset) % len(role_types)]["id"],
                        "subject_id": subject_id,
                    },
                    admin=True,
                )

        # Direct roles on a seeded slice, so `direct` is not always a denial.
        for index in range(0, len(self.items), 10):
            self.post(
                "/admin/roles",
                {
                    "item_id": self.items[index],
                    "roletype_id": reader["id"],
                    "subject_id": self.subjects[index % len(self.subjects)],
                },
                admin=True,
            )

    def _role_type(self, name: str, operation: str) -> dict:
        role_type = self.post("/admin/roletypes", {"name": name}, admin=True)
        self._ignore(
            self.post,
            f"/admin/roletypes/{role_type['id']}/operations",
            {"operation_name": operation},
            admin=True,
        )
        return role_type

    @staticmethod
    def _identifier(kind: str, index: int) -> str:
        """Deterministic identifier of one entity.

        Derived from the seed, so the same key means the same entity on every
        implementation. That is what lets the equivalence check compare answers
        by key instead of by position.
        """
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"auth_core/{SETTINGS.seed}/{kind}/{index}"))


#: One world per implementation, keyed by the user class host.
WORLDS: dict[str, World] = {}


def world_for(host: str) -> World:
    """The world of one implementation, built on first use."""
    if host not in WORLDS:
        world = World(host)
        world.build()
        WORLDS[host] = world
        print(
            f"dataset ready for {host}: {len(world.items)} items, "
            f"{len(world.subjects)} subjects, {len(world.containers)} containers"
        )
    return WORLDS[host]


# ---------------------------------------------------------------- equivalence


def _probe_answers(world: World) -> dict:
    """A fixed set of authorization answers, keyed by a readable label.

    The probe is deliberately small and deterministic: it covers every scope,
    every operation and both a positive and a negative case. It is not a
    conformance suite — that lives in ``contract/conformance.json`` — it is a
    cheap guard that the three implementations are answering the same question
    the same way before the benchmark spends minutes measuring them.
    """
    answers: dict[str, object] = {}

    # Every subject against a fixed item, every operation, every scope.
    item = world.items[len(world.items) // 2]
    for subject_index, subject_id in enumerate(world.subjects[:3]):
        for operation in world.operations:
            for scope in SCOPES:
                label = f"authorize/{subject_index}/{operation}/{scope}"
                result = world.post(
                    "/authorize",
                    {
                        "operation": operation,
                        "item_ids": [item],
                        "subject_id": subject_id,
                        "scope": scope,
                    },
                )
                answers[label] = sorted(result["allowed"])

    # The reverse direction, which must agree with the forward one.
    for subject_index, subject_id in enumerate(world.subjects[:3]):
        for scope in SCOPES:
            label = f"lookup_items/{subject_index}/{scope}"
            result = world.get(
                "/lookup/items",
                {
                    "subject_id": subject_id,
                    "operation": READ,
                    "scope": scope,
                },
            )
            answers[label] = sorted(result["item_ids"])

    # A container member, which is the case the container roles exist for.
    if world.containers:
        container = world.containers[0]
        label = "lookup_subjects/container"
        result = world.get(
            "/lookup/subjects",
            {"item_id": container, "operation": READ, "scope": "containers"},
        )
        answers[label] = sorted(result["subject_ids"])

    return answers


def verify_equivalence(worlds: dict[str, World]) -> None:
    """Refuse to benchmark when the implementations disagree.

    A benchmark compares speed. If the three services answer differently, the
    comparison is meaningless: one of them is doing less work. The check runs
    before the measured run and aborts on the first disagreement.
    """
    if len(worlds) < 2:
        return

    reference_host = None
    reference: dict = {}
    for host, world in worlds.items():
        answers = _probe_answers(world)
        if reference_host is None:
            reference_host = host
            reference = answers
            continue

        for label, expected in reference.items():
            actual = answers.get(label)
            if actual != expected:
                raise RuntimeError(
                    "implementations disagree before the benchmark:\n"
                    f"  {label}\n"
                    f"  {reference_host}: {expected}\n"
                    f"  {host}: {actual}\n"
                    "The benchmark was not started."
                )

    print(f"equivalence verified across {len(worlds)} implementations")


@events.init.add_listener
def _prepare(environment, **_kwargs) -> None:
    """Build the dataset and verify equivalence before the run starts.

    This runs on ``init``, not on ``test_start``: ``test_start`` fires after the
    shape has already begun, so a dataset build that takes fifteen seconds would
    consume the whole warm-up stage and no user would ever start. Building on
    ``init`` keeps the setup entirely outside the measured run.

    Verifying here means a disagreement aborts the run instead of producing a
    table nobody should trust.
    """
    print(f"benchmark settings: {SETTINGS.describe()}")

    hosts = [
        getattr(user_class, "host", None)
        for user_class in environment.user_classes
        if getattr(user_class, "host", None)
    ]
    for host in hosts:
        world_for(host)

    verify_equivalence({host: WORLDS[host] for host in hosts})


# ----------------------------------------------------------------------- user


class AuthCoreUser(HttpUser):
    """One integrating application: mostly decisions, some lookups.

    Abstract: it has no host of its own, so Locust never instantiates it. The
    three subclasses below are the implementations under test.
    """

    abstract = True

    implementation = "unknown"

    # A small think time keeps the request rate realistic; a zero wait measures
    # the queue, not the service.
    wait_time = between(0.1, 0.5)

    def on_start(self) -> None:
        self.world = world_for(self.host)

    # ------------------------------------------------------------ decisions

    @task(40)
    def authorize(self) -> None:
        """The hot path: one item, one subject, one operation."""
        operation = random.choice(self.world.operations)
        scope = random.choice(SCOPES)
        self.client.post(
            "/authorize",
            json={
                "operation": operation,
                "item_ids": [random.choice(self.world.items)],
                "subject_id": random.choice(self.world.subjects),
                "scope": scope,
            },
            name=f"{self.implementation} authorize {operation} {scope} [1 item]",
        )

    @task(15)
    def authorize_batch(self) -> None:
        """A batch of items in one round trip."""
        operation = random.choice(self.world.operations)
        scope = random.choice(SCOPES)
        size = min(SETTINGS.batch_size, len(self.world.items))
        self.client.post(
            "/authorize",
            json={
                "operation": operation,
                "item_ids": random.sample(self.world.items, size),
                "subject_id": random.choice(self.world.subjects),
                "scope": scope,
            },
            name=f"{self.implementation} authorize {operation} {scope} [{size} items]",
        )

    @task(10)
    def authorize_pairs(self) -> None:
        """Several subject/operation questions about one item."""
        scope = random.choice(SCOPES)
        self.client.post(
            f"/items/{random.choice(self.world.items)}/authorize",
            json={
                "queries": [
                    {
                        "subject_id": random.choice(self.world.subjects),
                        "operation": random.choice(self.world.operations),
                    }
                    for _ in range(SETTINGS.pair_count)
                ],
                "scope": scope,
            },
            name=(
                f"{self.implementation} authorize_pairs {scope} "
                f"[{SETTINGS.pair_count} pairs]"
            ),
        )

    # -------------------------------------------------------------- lookups

    @task(15)
    def lookup_items(self) -> None:
        """The identifier set an application puts into a WHERE clause."""
        operation = random.choice(self.world.operations)
        scope = random.choice(SCOPES)
        self.client.get(
            "/lookup/items",
            params={
                "subject_id": random.choice(self.world.subjects),
                "operation": operation,
                "scope": scope,
            },
            name=f"{self.implementation} lookup_items {operation} {scope}",
        )

    @task(10)
    def lookup_subjects(self) -> None:
        """The approvers of an item."""
        operation = random.choice(self.world.operations)
        scope = random.choice(SCOPES)
        self.client.get(
            "/lookup/subjects",
            params={
                "item_id": random.choice(self.world.items),
                "operation": operation,
                "scope": scope,
            },
            name=f"{self.implementation} lookup_subjects {operation} {scope}",
        )

    @task(5)
    def explain(self) -> None:
        """The paths behind a decision."""
        operation = random.choice(self.world.operations)
        scope = random.choice(SCOPES)
        self.client.get(
            f"/items/{random.choice(self.world.items)}"
            f"/subjects/{random.choice(self.world.subjects)}/explain",
            params={"operation": operation, "scope": scope},
            name=f"{self.implementation} explain {operation} {scope}",
        )

    @task(5)
    def items_of_subject(self) -> None:
        """The reverse direction: what may this subject do, and where."""
        scope = random.choice(SCOPES)
        self.client.get(
            f"/subjects/{random.choice(self.world.subjects)}/items",
            params={"scope": scope},
            name=f"{self.implementation} items_of_subject {scope}",
        )

    @task(1)
    def health(self) -> None:
        """Liveness, which also proves the database is reachable."""
        self.client.get("/health", name=f"{self.implementation} health")


class PythonUser(AuthCoreUser):
    """The Python implementation."""

    host = "http://auth-python:8000"
    implementation = "Python"
    weight = 1


class DotnetUser(AuthCoreUser):
    """The C# implementation."""

    host = "http://auth-dotnet:8000"
    implementation = "CSharp"
    weight = 1


class RustUser(AuthCoreUser):
    """The Rust implementation."""

    host = "http://auth-rust:8000"
    implementation = "Rust"
    weight = 1


# ---------------------------------------------------------------------- shape


def _stages_from_environment() -> list[tuple[int, int]]:
    """Read the staircase from ``AUTH_CORE_STAGES``.

    The format is ``users:seconds`` pairs separated by commas, for example
    ``10:30,25:30,50:60,0:5``. The user count is **per implementation**: the
    shape multiplies it by the number of implementations under test, so the same
    staircase means the same load per service whether one or three are running.
    """
    raw = os.environ.get("AUTH_CORE_STAGES")
    if not raw:
        return DEFAULT_STAGES

    stages: list[tuple[int, int]] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            users, seconds = part.split(":")
            stages.append((int(users), int(seconds)))
        except ValueError as error:
            raise RuntimeError(
                f"AUTH_CORE_STAGES: '{part}' is not a 'users:seconds' pair"
            ) from error

    if not stages:
        raise RuntimeError("AUTH_CORE_STAGES is set but contains no stage")
    return stages


#: Default staircase. Each stage holds a user count for a fixed time, then steps
#: up. A staircase shows where an implementation starts to bend, which a single
#: flat run cannot.
#:
#: The first stage is the warm-up: it is long enough for JIT, connection pools
#: and first-query plans to settle, and it is excluded from the comparison by
#: ``run_benchmark.sh``, which reads the per-stage CSV instead of the aggregate.
#:
#: The last stage is zero users: it ramps the run down so Locust stops cleanly
#: instead of being killed mid-request.
DEFAULT_STAGES: list[tuple[int, int]] = [
    (10, 30),   # warm up: excluded from the comparison
    (25, 30),
    (50, 30),
    (50, 30),   # hold, so the tail of the previous stage is not the whole sample
    (0, 5),     # ramp down
]

#: How many seconds of the first stage are warm-up. The comparison ignores them.
WARMUP_SECONDS = 30


class AuthCoreShape(LoadTestShape):
    """Staircase load shape shared by every implementation under test.

    A ``LoadTestShape`` replaces the ``-u``/``-r``/``-t`` flags: Locust asks the
    shape for ``(user_count, spawn_rate)`` every tick and stops when the shape
    returns ``None``.

    The user count in the staircase is **per implementation**. The shape
    multiplies it by the number of implementations that are actually running, so
    the same staircase means the same load per service in ``parallel`` mode
    (three implementations, three times the users) and in ``sequential`` mode
    (one implementation, one times the users). Without that, a parallel run
    would give each service a third of the intended load and the two modes would
    not be comparable.

    The spawn rate is high enough to reach the target inside the stage: a step
    that is still ramping when the stage ends never measures the intended load.
    """

    #: How often Locust asks for a new target, in seconds.
    time_step = 1

    def __init__(self) -> None:
        super().__init__()
        self.stages = _stages_from_environment()
        self.implementations = max(1, _implementation_count())

    def tick(self) -> tuple[int, int] | None:
        """Return ``(users, spawn_rate)`` for the current second, or ``None``.

        ``None`` ends the run.
        """
        run_time = self.get_run_time()

        elapsed = 0
        for users_per_implementation, seconds in self.stages:
            elapsed += seconds
            if run_time < elapsed:
                total = users_per_implementation * self.implementations
                if total == 0:
                    return 0, 1

                # Reach the target in the first third of the stage, so the
                # remaining two thirds measure the intended load instead of the
                # ramp. Never slower than one user per second.
                ramp_seconds = max(1, seconds // 3)
                spawn_rate = max(1, total // ramp_seconds)
                return total, spawn_rate

        return None


def _implementation_count() -> int:
    """How many implementations this run loads.

    In ``parallel`` mode all three user classes are active. In ``sequential``
    mode ``run_benchmark.sh`` starts one Locust run per implementation and
    restricts the user classes, so the count is one.
    """
    explicit = os.environ.get("AUTH_CORE_IMPLEMENTATIONS")
    if explicit:
        try:
            return max(1, int(explicit))
        except ValueError as error:
            raise RuntimeError(
                f"AUTH_CORE_IMPLEMENTATIONS must be an integer, got {explicit!r}"
            ) from error
    return 3


def _shape_enabled() -> bool:
    return os.environ.get("AUTH_CORE_SHAPE", "stages").lower() not in ("off", "0", "false")


# Locust discovers a LoadTestShape by name in the locustfile. When the shape is
# disabled the name is removed from the module, so Locust falls back to the
# command line flags instead of running the staircase anyway.
if not _shape_enabled():
    del AuthCoreShape
