"""Worker concurrency and demo run-limit settings are parsed strictly (bounded capacity)."""

import pytest

from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.entrypoints.worker import concurrency_options
from relayforge.infrastructure.db.dsn import ConfigError
from relayforge.infrastructure.provisioning.workspace_steps import DEMO_LIMITS, demo_limits

ACT = "RELAYFORGE_WORKER_MAX_CONCURRENT_ACTIVITIES"
WFT = "RELAYFORGE_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS"
RUNS = "RELAYFORGE_DEMO_MAX_CONCURRENT_RUNS"


def test_unset_or_empty_keeps_sdk_defaults() -> None:
    assert concurrency_options({}) == {}
    assert concurrency_options({ACT: "", WFT: " "}) == {}


def test_values_are_passed_through() -> None:
    assert concurrency_options({ACT: "2", WFT: "3"}) == {"max_concurrent_activities": 2, "max_concurrent_workflow_tasks": 3}


@pytest.mark.parametrize("bad", ["0", "-1", "abc", "1.5", "2 3", "٣"])
@pytest.mark.parametrize("name", [ACT, WFT])
def test_invalid_concurrency_is_refused(name: str, bad: str) -> None:
    with pytest.raises(ConfigError, match=name):
        concurrency_options({name: bad})


def test_demo_runs_default_is_unchanged() -> None:
    assert demo_limits({}) == DEMO_LIMITS
    assert DEMO_LIMITS["max_concurrent_runs"] == 5


@pytest.mark.parametrize("value", ["1", "50"])
def test_demo_runs_in_range(value: str) -> None:
    assert demo_limits({RUNS: value})["max_concurrent_runs"] == int(value)


@pytest.mark.parametrize("bad", ["0", "51", "-1", "x", "1e1"])
def test_demo_runs_out_of_range_is_refused(bad: str) -> None:
    with pytest.raises(ProvisioningRefused):
        demo_limits({RUNS: bad})
