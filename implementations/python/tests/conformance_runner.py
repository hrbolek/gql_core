"""Run the language-agnostic conformance scenarios against an implementation.

The same file, ``contract/conformance.json``, is used by the C# and Rust test
runners. This module is the Python runner; it talks to the service over HTTP so
that it checks the whole chain (transport, service, database) and not just the
service layer.

Usage::

    # against a running stack
    AUTH_CORE_BASE_URL=http://localhost:8000 \\
    AUTH_CORE_ADMIN_KEY=... \\
        python -m tests.conformance_runner

    # as a pytest test
    AUTH_CORE_CONFORMANCE_URL=http://localhost:8000 \\
    AUTH_CORE_CONFORMANCE_KEY=... \\
        python -m pytest tests/test_conformance_contract.py

The runner creates a fresh world for every scenario, so scenarios never
influence each other. It needs a database it may write to; never point it at a
deployment that holds data you care about.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import typing
import urllib.error
import urllib.request
import uuid

def _find_contract() -> pathlib.Path:
    """Locate ``contract/conformance.json`` by walking up from this file.

    Walking up instead of hard coding a depth keeps the runner working when the
    implementation is moved or when it runs from a mounted directory.
    """
    for parent in pathlib.Path(__file__).resolve().parents:
        candidate = parent / "contract" / "conformance.json"
        if candidate.is_file():
            return candidate
    # Fall back to the repository layout so the error message names a path.
    return pathlib.Path(__file__).resolve().parents[3] / "contract" / "conformance.json"


CONTRACT_PATH = _find_contract()


def contract_path() -> pathlib.Path:
    """Location of the shared contract.

    ``AUTH_CORE_CONTRACT`` overrides it, which is how the containerised test
    runner finds the file mounted at ``/contract``.
    """
    override = os.environ.get("AUTH_CORE_CONTRACT")
    return pathlib.Path(override) if override else CONTRACT_PATH


class ConformanceError(AssertionError):
    """An implementation disagreed with the contract."""


@dataclasses.dataclass
class Failure:
    """One disagreement between an implementation and the contract."""

    scenario: str
    check: str
    expected: typing.Any
    actual: typing.Any

    def __str__(self) -> str:
        return (
            f"[{self.scenario}] {self.check}\n"
            f"  expected: {self.expected}\n"
            f"  actual:   {self.actual}"
        )


class Http:
    """Minimal HTTP client, so the runner has no dependency beyond the stdlib."""

    def __init__(self, base_url: str, admin_key: str | None = None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.admin_key = admin_key
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        payload: typing.Any = None,
        *,
        admin: bool = False,
    ) -> typing.Any:
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if admin:
            if not self.admin_key:
                raise ConformanceError("an admin key is required to build a world")
            headers["X-Admin-Key"] = self.admin_key

        request = urllib.request.Request(
            self.base_url + path, data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as error:
            body = error.read().decode()
            raise ConformanceError(
                f"{method} {path} -> {error.code}: {body}"
            ) from error

    def get(self, path: str, params: dict | None = None) -> typing.Any:
        if params:
            query = "&".join(
                f"{key}={value}" for key, value in params.items() if value is not None
            )
            path = f"{path}?{query}"
        return self.request("GET", path)

    def post(
        self,
        path: str,
        payload: typing.Any,
        *,
        admin: bool = False,
        allow_conflict: bool = False,
    ) -> typing.Any:
        """POST a payload.

        ``allow_conflict`` makes a ``409`` a success. It is used for the global
        operation names, which are a primary key: a runner that is executed
        twice against the same database must not fail on the second run.
        """
        try:
            return self.request("POST", path, payload, admin=admin)
        except ConformanceError as error:
            if allow_conflict and "-> 409" in str(error):
                return None
            raise

    def patch(self, path: str, payload: typing.Any, *, admin: bool = False) -> typing.Any:
        return self.request("PATCH", path, payload, admin=admin)

    def delete(self, path: str, *, admin: bool = False) -> typing.Any:
        return self.request("DELETE", path, admin=admin)


def load_contract(path: pathlib.Path | None = None) -> dict:
    with open(path or contract_path(), "r", encoding="utf-8") as handle:
        return json.load(handle)


def build_world(http: Http, scenario: dict, known_operations: set | None = None) -> dict[str, uuid.UUID]:
    """Create the scenario world and return the key -> identifier mapping.

    Keys are mapped to fresh UUIDs, so a scenario never collides with another
    one even when both run against the same database.

    Operations are global: the operation name is the primary key, so the same
    operation cannot be created twice. ``known_operations`` carries the names
    already created by earlier scenarios.
    """
    world = scenario["world"]
    ids: dict[str, uuid.UUID] = {}
    known_operations = known_operations if known_operations is not None else set()

    def key(name: str) -> uuid.UUID:
        if name not in ids:
            ids[name] = uuid.uuid4()
        return ids[name]

    # Items first: a parent and a type must exist before a child refers to them.
    for entry in world["items"]:
        key(entry["key"])

    for entry in world["items"]:
        payload = {"id": str(key(entry["key"]))}
        if entry["parent"]:
            payload["parent_id"] = str(key(entry["parent"]))
        if entry["type"]:
            payload["type_id"] = str(key(entry["type"]))
        http.post("/admin/items", payload, admin=True)

    for entry in world["role_types"]:
        http.post(
            "/admin/roletypes",
            {"id": str(key(entry["key"])), "name": entry["key"]},
            admin=True,
        )
        for operation in entry["operations"]:
            if operation not in known_operations:
                http.post(
                    "/admin/operations",
                    {"name": operation},
                    admin=True,
                    allow_conflict=True,
                )
                known_operations.add(operation)
            http.post(
                f"/admin/roletypes/{key(entry['key'])}/operations",
                {"operation_name": operation},
                admin=True,
            )

    for entry in world["links"]:
        payload = {
            "item_id": str(key(entry["item"])),
            "container_id": str(key(entry["container"])),
        }
        if entry.get("startdate"):
            payload["startdate"] = entry["startdate"]
        if entry.get("enddate"):
            payload["enddate"] = entry["enddate"]
        http.post("/admin/links", payload, admin=True)

    for entry in world["roles"]:
        payload = {
            "item_id": str(key(entry["item"])),
            "subject_id": str(key(entry["subject"])),
            "roletype_id": str(key(entry["role_type"])),
        }
        if entry.get("startdate"):
            payload["startdate"] = entry["startdate"]
        if entry.get("enddate"):
            payload["enddate"] = entry["enddate"]
        http.post("/admin/roles", payload, admin=True)

    return ids


def _as_set(values) -> set:
    return {str(value) for value in values}


def check_scenario(http: Http, scenario: dict, known_operations: set | None = None) -> list[Failure]:
    """Build the world and compare every expectation with the implementation."""
    ids = build_world(http, scenario, known_operations)
    expect = scenario["expect"]
    failures: list[Failure] = []

    def key(name: str) -> str:
        return str(ids[name])

    for case in expect["authorize"]:
        result = http.post(
            "/authorize",
            {
                "operation": case["operation"],
                "item_ids": [key(case["item"])],
                "subject_id": key(case["subject"]),
                "scope": case["scope"],
            },
        )
        actual = key(case["item"]) in _as_set(result["allowed"])
        if actual != case["allowed"]:
            failures.append(
                Failure(
                    scenario["name"],
                    f"authorize {case['subject']} {case['operation']} "
                    f"{case['item']} scope={case['scope']}",
                    case["allowed"],
                    actual,
                )
            )

    for case in expect["items_of_subject"]:
        result = http.get(
            f"/subjects/{key(case['subject'])}/items",
            {"scope": case["scope"], "item_type_id": case["item_type"]},
        )
        actual = {entry["item_id"]: set(entry["operations"]) for entry in result["items"]}
        expected = {key(entry["key"]): set(entry["operations"]) for entry in case["items"]}
        if actual != expected:
            failures.append(
                Failure(
                    scenario["name"],
                    f"items_of_subject {case['subject']} scope={case['scope']}",
                    _readable(expected, ids),
                    _readable(actual, ids),
                )
            )

    for case in expect["subjects_on_item"]:
        result = http.get(
            f"/items/{key(case['item'])}/subjects",
            {"scope": case["scope"], "subject_type_id": case["subject_type"]},
        )
        actual = {
            entry["subject_id"]: set(entry["operations"]) for entry in result["subjects"]
        }
        expected = {key(entry["key"]): set(entry["operations"]) for entry in case["subjects"]}
        if actual != expected:
            failures.append(
                Failure(
                    scenario["name"],
                    f"subjects_on_item {case['item']} scope={case['scope']}",
                    _readable(expected, ids),
                    _readable(actual, ids),
                )
            )

    for case in expect["lookup_items"]:
        result = http.get(
            "/lookup/items",
            {
                "subject_id": key(case["subject"]),
                "operation": case["operation"],
                "scope": case["scope"],
                "item_type_id": case["item_type"],
            },
        )
        actual = _as_set(result["item_ids"])
        expected = {key(name) for name in case["items"]}
        if actual != expected:
            failures.append(
                Failure(
                    scenario["name"],
                    f"lookup_items {case['subject']} {case['operation']} "
                    f"scope={case['scope']}",
                    _readable(expected, ids),
                    _readable(actual, ids),
                )
            )

    for case in expect["lookup_subjects"]:
        result = http.get(
            "/lookup/subjects",
            {
                "item_id": key(case["item"]),
                "operation": case["operation"],
                "scope": case["scope"],
                "subject_type_id": case["subject_type"],
            },
        )
        actual = _as_set(result["subject_ids"])
        expected = {key(name) for name in case["subjects"]}
        if actual != expected:
            failures.append(
                Failure(
                    scenario["name"],
                    f"lookup_subjects {case['item']} {case['operation']} "
                    f"scope={case['scope']}",
                    _readable(expected, ids),
                    _readable(actual, ids),
                )
            )

    for case in expect["operations_for_subject_on_item"]:
        result = http.get(
            f"/items/{key(case['item'])}/subjects/{key(case['subject'])}/operations",
            {"scope": case["scope"]},
        )
        actual = set(result["operations"])
        expected = set(case["operations"])
        if actual != expected:
            failures.append(
                Failure(
                    scenario["name"],
                    f"operations_for_subject_on_item {case['subject']} "
                    f"{case['item']} scope={case['scope']}",
                    sorted(expected),
                    sorted(actual),
                )
            )

    for case in expect["explain_non_empty"]:
        result = http.get(
            f"/items/{key(case['item'])}/subjects/{key(case['subject'])}/explain",
            {"operation": case["operation"], "scope": case["scope"]},
        )
        actual = len(result["paths"]) > 0
        if actual != case["non_empty"]:
            failures.append(
                Failure(
                    scenario["name"],
                    f"explain {case['subject']} {case['operation']} "
                    f"{case['item']} scope={case['scope']}",
                    case["non_empty"],
                    actual,
                )
            )

    return failures


def _readable(mapping: dict, ids: dict) -> dict:
    """Turn identifiers back into readable keys for a failure message."""
    reverse = {str(value): name for name, value in ids.items()}
    return {
        reverse.get(str(item_id), str(item_id)): sorted(operations)
        for item_id, operations in mapping.items()
    }


def run(
    base_url: str,
    admin_key: str | None,
    *,
    only: str | None = None,
    contract: dict | None = None,
) -> list[Failure]:
    """Run every scenario, or only the one named ``only``."""
    document = contract or load_contract()
    http = Http(base_url, admin_key)

    failures: list[Failure] = []
    known_operations: set = set()
    for scenario in document["scenarios"]:
        if only is not None and scenario["name"] != only:
            continue
        failures.extend(check_scenario(http, scenario, known_operations))
    return failures


def main() -> int:
    base_url = os.environ.get("AUTH_CORE_BASE_URL", "http://localhost:8000")
    admin_key = os.environ.get("AUTH_CORE_ADMIN_KEY")
    only = os.environ.get("AUTH_CORE_CONFORMANCE_ONLY")

    failures = run(base_url, admin_key, only=only)
    if failures:
        print(f"{len(failures)} disagreement(s) with the contract:")
        for failure in failures[:40]:
            print()
            print(failure)
        if len(failures) > 40:
            print(f"\n... and {len(failures) - 40} more")
        return 1

    print(f"conformance OK against {base_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
