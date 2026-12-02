"""REC-07 branching and the idempotency key, with a fake store. The adapter is reached only from a fresh claim
(DSP-01, DSP-07); every recovery branch leaves it untouched."""
import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest

from relayforge.application.dispatch import (
    ActionRef,
    ClaimDecision,
    ClaimStatus,
    DispatchExecutor,
    DispatchStatus,
)
from relayforge.application.dispatch.model import (
    ActionState,
    ClaimGrant,
    IntentRecord,
    PreSendCheck,
    ResultRecord,
)
from relayforge.application.ports.types import (
    ClaimExpectations,
    DispatchOutcome,
    DispatchResult,
    PolicyDecision,
    PolicyOutcome,
    PolicyRequest,
    WriteCall,
)
from relayforge.domain.errors import StateConflict

pytestmark = pytest.mark.asyncio
REF = ActionRef(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
EXPECTED = ClaimExpectations(b"\x00" * 32, b"\x01" * 32, None, 1)


def state(status: str, **kw: Any) -> ActionState:
    base = dict(action_status=status, has_intent=True, dispatch_state=None, attempt_no=1, attempt_state=None,
                receipt_state=None, claim_expired=False)
    return ActionState(**(base | kw))  # type: ignore[arg-type]


class FakeStore:
    def __init__(self, st: ActionState, claim: ClaimDecision | None = None, presend: bool = True) -> None:
        self.st, self.claim_decision, self.presend, self.calls = st, claim, presend, []

    async def load_state(self, ref: ActionRef) -> ActionState:
        return self.st

    async def record_intent(self, ref: ActionRef) -> IntentRecord:
        self.calls.append("record_intent")
        return IntentRecord("k", True)

    async def policy_request(self, ref: ActionRef) -> PolicyRequest:
        self.calls.append("policy_request")
        return None  # type: ignore[return-value]

    async def claim(self, *a: Any) -> ClaimDecision:
        self.calls.append("claim")
        assert self.claim_decision is not None
        return self.claim_decision

    async def presend_check(self, *a: Any) -> PreSendCheck:
        self.calls.append("presend_check")
        return PreSendCheck(self.presend, None if self.presend else "CANCEL_REQUESTED")

    async def abort_pre_send(self, *a: Any) -> None:
        self.calls.append("abort_pre_send")

    async def record_result(self, *a: Any, **k: Any) -> ResultRecord:
        self.calls.append("record_result")
        return ResultRecord(1)

    async def record_unknown(self, *a: Any) -> ResultRecord:
        self.calls.append("record_unknown")
        return ResultRecord(1)

    async def mark_claim_lost(self, ref: ActionRef) -> None:
        self.calls.append("mark_claim_lost")

    async def verify_request(self, ref: ActionRef) -> None:
        return None


@dataclass
class CountingAdapter:
    result: DispatchResult | BaseException = field(default_factory=lambda: DispatchResult(DispatchOutcome.SUCCESS_REPORTED))
    calls: int = 0

    async def dispatch(self, ctx: Any, call: WriteCall) -> DispatchResult:
        self.calls += 1
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


class AllowAll:
    async def evaluate(self, ctx: Any, request: Any) -> PolicyDecision:
        return PolicyDecision(PolicyOutcome.ALLOW, [], 1)


GRANT = ClaimGrant(uuid.uuid4(), 1, 1, 1, "k", uuid.uuid4(), 1, "NONE", {}, None, 5.0)
CLAIMED = ClaimDecision(ClaimStatus.CLAIMED, None, GRANT, 1)


def make(store: FakeStore, adapter: CountingAdapter) -> DispatchExecutor:
    return DispatchExecutor(store, adapter, AllowAll(), worker_id="w")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("st", "expected"),
    [
        (state("VERIFIED_SUCCESS"), DispatchStatus.ALREADY_RESOLVED),
        (state("FAILED"), DispatchStatus.ALREADY_RESOLVED),
        (state("CANCELLED"), DispatchStatus.ALREADY_RESOLVED),
        (state("OUTCOME_UNKNOWN"), DispatchStatus.NEEDS_RECONCILIATION),
        (state("DISPATCHING", attempt_state="CLAIMED"), DispatchStatus.IN_FLIGHT),
        (state("DISPATCHING", attempt_state="CLAIMED", claim_expired=True), DispatchStatus.NEEDS_RECONCILIATION),
        (state("DISPATCHING", attempt_state="UNKNOWN"), DispatchStatus.NEEDS_RECONCILIATION),
        (state("DISPATCHING", attempt_state="SUCCESS_REPORTED", receipt_state="PENDING"), DispatchStatus.SUCCESS_REPORTED),
    ],
)
async def test_recovery_branches_never_reach_the_adapter(st: ActionState, expected: DispatchStatus) -> None:
    store, adapter = FakeStore(st), CountingAdapter()
    report = await make(store, adapter).dispatch(REF, EXPECTED)
    assert report.status is expected
    assert adapter.calls == 0 and "claim" not in store.calls and "record_intent" not in store.calls


@pytest.mark.parametrize("status", ["PROPOSED", "VALIDATED", "AWAITING_APPROVAL"])
async def test_actions_that_are_not_authorized_are_a_state_conflict(status: str) -> None:
    adapter = CountingAdapter()
    with pytest.raises(StateConflict):
        await make(FakeStore(state(status)), adapter).dispatch(REF, EXPECTED)
    assert adapter.calls == 0


@pytest.mark.parametrize("claim_status", [s for s in ClaimStatus if s is not ClaimStatus.CLAIMED])
async def test_a_refused_claim_never_reaches_the_adapter(claim_status: ClaimStatus) -> None:
    store, adapter = FakeStore(state("AUTHORIZED"), ClaimDecision(claim_status, "R")), CountingAdapter()
    report = await make(store, adapter).dispatch(REF, EXPECTED)
    assert report.reason_code == "R" and adapter.calls == 0


async def test_failed_presend_check_sends_nothing_and_aborts() -> None:
    store, adapter = FakeStore(state("AUTHORIZED"), CLAIMED, presend=False), CountingAdapter()
    report = await make(store, adapter).dispatch(REF, EXPECTED)
    assert report.status is DispatchStatus.ABORTED_PRE_SEND and adapter.calls == 0
    assert store.calls[-1] == "abort_pre_send"


@pytest.mark.parametrize("raised", [TimeoutError(), ConnectionResetError(), RuntimeError("boom"), ValueError("x")])
async def test_any_adapter_exception_is_unknown_and_not_retried(raised: BaseException) -> None:
    store, adapter = FakeStore(state("AUTHORIZED"), CLAIMED), CountingAdapter(raised)
    report = await make(store, adapter).dispatch(REF, EXPECTED)
    assert report.status is DispatchStatus.NEEDS_RECONCILIATION
    assert adapter.calls == 1 and store.calls[-1] == "record_unknown"


async def test_an_unclassified_adapter_result_is_unknown() -> None:
    store, adapter = FakeStore(state("AUTHORIZED"), CLAIMED), CountingAdapter()
    adapter.result = "ok"  # type: ignore[assignment]
    report = await make(store, adapter).dispatch(REF, EXPECTED)
    assert report.status is DispatchStatus.NEEDS_RECONCILIATION and report.reason_code == "ADAPTER_UNCLASSIFIED"


async def test_unknown_result_from_the_adapter_is_not_retried() -> None:
    store = FakeStore(state("AUTHORIZED"), CLAIMED)
    adapter = CountingAdapter(DispatchResult(DispatchOutcome.UNKNOWN))
    report = await make(store, adapter).dispatch(REF, EXPECTED)
    assert report.status is DispatchStatus.NEEDS_RECONCILIATION and adapter.calls == 1
