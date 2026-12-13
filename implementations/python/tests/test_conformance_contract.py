"""The Python implementation must satisfy the shared conformance contract.

The contract in ``contract/conformance.json`` is generated from the independent
reference algorithm, not from this service. The C# and Rust implementations are
checked against the same file, so this test is what makes the three
implementations comparable.

The test needs a running stack, because it goes through HTTP. It is skipped
unless ``AUTH_CORE_CONFORMANCE_URL`` is set::

    AUTH_CORE_CONFORMANCE_URL=http://localhost:8000 \\
    AUTH_CORE_CONFORMANCE_KEY=... \\
        python -m pytest tests/test_conformance_contract.py -v
"""

from __future__ import annotations

import os

import pytest

from tests import conformance_runner

BASE_URL = os.environ.get("AUTH_CORE_CONFORMANCE_URL")
ADMIN_KEY = os.environ.get("AUTH_CORE_CONFORMANCE_KEY")

pytestmark = pytest.mark.skipif(
    not BASE_URL,
    reason="set AUTH_CORE_CONFORMANCE_URL to run the conformance contract",
)


def test_contract_file_is_present_and_well_formed():
    """The contract must exist and describe at least one scenario."""
    document = conformance_runner.load_contract()

    assert document["version"] == 1
    assert document["scenarios"], "the contract has no scenarios"
    for scenario in document["scenarios"]:
        assert scenario["name"]
        assert scenario["world"]["items"], scenario["name"]
        assert scenario["expect"]["authorize"], scenario["name"]


def test_implementation_satisfies_the_contract():
    """Every expectation of every scenario must hold."""
    failures = conformance_runner.run(BASE_URL, ADMIN_KEY)

    assert not failures, "\n\n".join(str(failure) for failure in failures[:20])


@pytest.mark.parametrize(
    "scenario_name",
    [scenario["name"] for scenario in conformance_runner.load_contract()["scenarios"]],
)
def test_scenario_individually(scenario_name):
    """Each scenario on its own, so a failure names the rule it breaks."""
    failures = conformance_runner.run(BASE_URL, ADMIN_KEY, only=scenario_name)

    assert not failures, "\n\n".join(str(failure) for failure in failures[:20])
