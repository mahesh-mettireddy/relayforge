"""Worker composition (TASK-28, TASK-37, TASK-41): what the registry lists, what the relay can start, the grader
credential, the baseline and the ADR-22 gate. No database and no Temporal server are needed."""
import asyncio
import dataclasses
import signal
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from relayforge.entrypoints import worker as composition
from relayforge.forge.write_gate import REQUIRED_TESTS, GateResult, WriteGateClosed
from relayforge.infrastructure.activation.discovery import (
    SWEEP_TENANTS_ENV,
    configured_tenants,
    tenant_lister,
)
from relayforge.infrastructure.db.dsn import ConfigError, service_dsn
from relayforge.infrastructure.outbox.relay import START_KINDS
from relayforge.worker.activities.activation_sweep import ActivationSweepActivities
from relayforge.worker.activities.deterministic import DeterministicActivities
from relayforge.worker.activities.dispatch import DispatchActivities
from relayforge.worker.activities.eval_baseline import (
    BASELINE_FORMAT_ENV,
    BASELINE_SCRIPT_ENV,
    SubprocessBaseline,
    UnboundBaseline,
    load_baseline_format,
)
from relayforge.worker.activities.eval_run import EvalActivities
from relayforge.worker.activities.planner import PlannerActivities
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig
from relayforge.worker.activities.run_lifecycle import RunActivities
from relayforge.worker.activities.shadow import ShadowActivities
from relayforge.worker.activities.shadow_explain import ShadowExplainActivities
from relayforge.worker.activities.validation import ValidationActivities
from relayforge.worker.registry import build_registry

RUN = "https://github.com/o/r/actions/runs/1"


@pytest.mark.asyncio
async def test_sigterm_shuts_down_the_temporal_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()
    worker = MagicMock(spec=composition.Worker)
    stopped = asyncio.Event()
    worker.run.side_effect = stopped.wait
    worker.shutdown.side_effect = stopped.set
    add_handler = MagicMock(side_effect=lambda _signum, callback: loop.call_soon(callback))
    remove_handler = MagicMock()
    monkeypatch.setattr(loop, "add_signal_handler", add_handler)
    monkeypatch.setattr(loop, "remove_signal_handler", remove_handler)

    await asyncio.wait_for(composition._run_until_terminated(worker), timeout=1)  # noqa: SLF001

    assert add_handler.call_args.args[0] == signal.SIGTERM
    worker.shutdown.assert_awaited_once_with()
    remove_handler.assert_called_once_with(signal.SIGTERM)


@pytest.mark.asyncio
async def test_worker_failure_during_shutdown_still_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()
    worker = MagicMock(spec=composition.Worker)
    stopped = asyncio.Event()

    async def fail_after_shutdown() -> None:
        await stopped.wait()
        raise RuntimeError("worker failed")

    worker.run.side_effect = fail_after_shutdown
    worker.shutdown.side_effect = stopped.set
    monkeypatch.setattr(loop, "add_signal_handler", lambda _signum, callback: loop.call_soon(callback))
    remove_handler = MagicMock()
    monkeypatch.setattr(loop, "remove_signal_handler", remove_handler)

    with pytest.raises(RuntimeError, match="worker failed"):
        await asyncio.wait_for(composition._run_until_terminated(worker), timeout=1)  # noqa: SLF001

    worker.shutdown.assert_awaited_once_with()
    remove_handler.assert_called_once_with(signal.SIGTERM)


def registry(gate: GateResult | None = None):  # type: ignore[no-untyped-def]
    return build_registry(
        reconcile=ReconcileActivities("dsn", None, ReconcileConfig("q")),  # type: ignore[arg-type]
        run=RunActivities("dsn"),
        planner=PlannerActivities(object(), object(), object(), budget=object()),  # type: ignore[arg-type]
        shadow=ShadowActivities(object(), object(), object()),  # type: ignore[arg-type]
        shadow_explain=ShadowExplainActivities("dsn", object(), object()),  # type: ignore[arg-type]
        deterministic=DeterministicActivities("dsn"),
        validation=ValidationActivities("dsn", object()),  # type: ignore[arg-type]
        eval_run=EvalActivities(object(), object(), object()),  # type: ignore[arg-type]
        activation=ActivationSweepActivities(object(), list),
        actions=DispatchActivities(object()),  # type: ignore[arg-type]
        write_gate=gate,
    )


def names(reg):  # type: ignore[no-untyped-def]
    wf = {w.__temporal_workflow_definition.name for w in reg.workflows}
    acts = {a.__temporal_activity_definition.name for a in reg.activities}
    return wf, acts


def test_every_relay_start_kind_names_a_registered_workflow() -> None:
    wf, _ = names(registry())
    assert set(START_KINDS.values()) <= wf
    assert START_KINDS["START_EVAL_RUN"] == "EvalRunWorkflow"
    assert START_KINDS["START_RECONCILIATION"] == "ActionReconciliationWorkflow"


def test_the_default_registry_has_reconcile_but_no_dispatch_action() -> None:
    _, acts = names(registry())
    assert {"dispatch.reconcile", "dispatch.reconcile_request", "eval.run_cases"} <= acts
    assert "dispatch.action" not in acts


@pytest.mark.parametrize(
    "gate",
    [
        GateResult(False, (), ("T09: no evidence row",)),
        GateResult(True, REQUIRED_TESTS[:-1], ()),  # an "open" result that does not cover the whole list
    ],
)
def test_only_a_gate_open_for_the_whole_list_registers_dispatch_action(gate: GateResult) -> None:
    _, acts = names(registry(gate))
    assert "dispatch.action" not in acts


def test_an_open_gate_registers_dispatch_action() -> None:
    _, acts = names(registry(GateResult(True, REQUIRED_TESTS, ())))
    assert "dispatch.action" in acts


def test_the_registry_has_no_duplicate_activity_names() -> None:
    reg = registry()
    assert len(names(reg)[1]) == len(reg.activities)


def test_the_write_capability_is_not_enabled_by_default() -> None:
    assert composition.resolve_write_gate({}) is None
    assert composition.resolve_write_gate({composition.WRITE_ENABLE_ENV: "0"}) is None


def test_enabling_the_write_capability_with_a_closed_gate_stops_the_worker(tmp_path: Path) -> None:
    evidence = tmp_path / "status_overrides.csv"
    evidence.write_text("ID,status,evidence\nT09,IN_PROGRESS,\n", encoding="utf-8")
    env = {composition.WRITE_ENABLE_ENV: "1", composition.WRITE_EVIDENCE_ENV: str(evidence)}
    with pytest.raises(WriteGateClosed):
        composition.resolve_write_gate(env)
    with pytest.raises(WriteGateClosed):
        composition.resolve_write_gate({composition.WRITE_ENABLE_ENV: "true"})  # no evidence file at all


def test_an_open_gate_still_needs_a_bound_policy_and_write_adapter(tmp_path: Path) -> None:
    evidence = tmp_path / "status_overrides.csv"
    evidence.write_text("\n".join(["ID,status,evidence", *(f"{t},VERIFIED,{RUN}|{'c' * 40}|ci-security|{t}" for t in REQUIRED_TESTS)]) + "\n")
    env = {composition.WRITE_ENABLE_ENV: "1", composition.WRITE_EVIDENCE_ENV: str(evidence)}
    with pytest.raises(ConfigError, match="binds no production policy evaluator"):
        composition.resolve_write_gate(env)


def test_the_grader_credential_must_exist_as_its_own_secret_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELAYFORGE_SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("RELAYFORGE_PG_HOST", "h")
    monkeypatch.setenv("RELAYFORGE_PG_DATABASE", "d")
    (tmp_path / "pg_worker").write_text("worker-secret")
    with pytest.raises(ConfigError, match="pg_grader"):
        service_dsn("rf_grader", "pg_grader")
    (tmp_path / "pg_grader").write_text("grader-secret")
    assert "grader-secret" in service_dsn("rf_grader", "pg_grader")
    assert "grader-secret" not in service_dsn("rf_worker", "pg_worker")


def test_the_eval_activity_holds_the_grader_dsn_only_in_its_grading_store() -> None:
    act = composition.build_eval_activities("worker-dsn", "grader-dsn", {})
    service = act._service  # noqa: SLF001
    assert service._life._connect is not service._grading._connect  # noqa: SLF001


def test_no_baseline_is_an_explicit_failure_not_a_default() -> None:
    provider, fmt = composition.build_baseline({})
    assert isinstance(provider, UnboundBaseline) and dict(fmt.category_map) == {}
    with pytest.raises(ConfigError, match=BASELINE_SCRIPT_ENV):
        import asyncio  # noqa: PLC0415

        asyncio.run(provider("s", "l"))


def test_a_baseline_script_needs_its_category_map(tmp_path: Path) -> None:
    script = tmp_path / "baseline.py"
    script.write_text("")
    with pytest.raises(ConfigError, match=BASELINE_FORMAT_ENV):
        composition.build_baseline({BASELINE_SCRIPT_ENV: str(script)})
    fmt = tmp_path / "format.json"
    fmt.write_text('{"category_map": {"a": "b"}, "key_field": "ref"}')
    provider, parsed = composition.build_baseline({BASELINE_SCRIPT_ENV: str(script), BASELINE_FORMAT_ENV: str(fmt)})
    assert isinstance(provider, SubprocessBaseline) and parsed.key_field == "ref"
    with pytest.raises(ConfigError):
        SubprocessBaseline(tmp_path / "missing.py")


@pytest.mark.parametrize("body", ["not json", "[]", '{"category_map": {}}', '{"category_map": {"a": 1}}',
                                  '{"category_map": {"a": "b"}, "bogus_field": "x"}'])
def test_a_malformed_baseline_format_is_refused(tmp_path: Path, body: str) -> None:
    path = tmp_path / "format.json"
    path.write_text(body)
    with pytest.raises(ConfigError):
        load_baseline_format(path)


def test_the_sweep_tenants_are_explicit_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = "5c1f0e0a-0000-4000-8000-000000000001", "5c1f0e0a-0000-4000-8000-000000000002"
    assert [str(t) for t in configured_tenants(f"{b}, {a},{a}") or []] == [a, b]
    assert configured_tenants(None) is None and configured_tenants(" ") is None
    with pytest.raises(ConfigError):
        configured_tenants("not-a-uuid")
    monkeypatch.setenv(SWEEP_TENANTS_ENV, a)
    assert [str(t) for t in tenant_lister(lambda: (_ for _ in ()).throw(AssertionError("no database")))()] == [a]


def test_dispatch_dtos_match_the_workflow_dtos() -> None:
    from relayforge.worker.activities.dispatch import DispatchOutput, ReconcileRequestInput  # noqa: PLC0415
    from relayforge.worker.activities.eval_run import EvalRunInput  # noqa: PLC0415
    from relayforge.worker.workflows.action_reconciliation import (  # noqa: PLC0415
        ActivityOutcome,
        ReconcileRequestActivityInput,
    )
    from relayforge.worker.workflows.eval_run import EvalRunActivityInput  # noqa: PLC0415

    def fields(cls):  # type: ignore[no-untyped-def]
        return [(f.name, f.default is dataclasses.MISSING) for f in dataclasses.fields(cls)]

    assert fields(ReconcileRequestInput) == fields(ReconcileRequestActivityInput)
    assert fields(DispatchOutput) == fields(ActivityOutcome)
    assert fields(EvalRunInput) == fields(EvalRunActivityInput)
