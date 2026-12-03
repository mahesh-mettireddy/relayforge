"""Shadow comparison activity (TASK-27).

All I/O happens here, through the Forge registry: registration, default-deny policy, input validation and the
output privacy filter apply to every read, including `compute.match_records`. The run mode is fixed to SHADOW
in this module. It is never read from the input, so a request cannot ask for another mode. The registry
accepts READ descriptors only, so no write capability can be reached from here. The activity makes no
model call.

The workflow passes ids only. The spec and the run's capability grants come from stored state through the
injected providers (never from a proposal). In the production composition the registry, the spec and the
grants come from stored state (`shadow_binding.PersistedShadowState`) and `spec_ref` is a run id. This
activity returns the report. The deterministic run workflow stores its results through `deterministic.py`
(ADR-29).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from temporalio import activity

from relayforge.application.ports.types import ReadCall, ReadResult
from relayforge.application.shadow import ShadowSpec, run_shadow
from relayforge.domain.ids import CapabilityId, PrincipalId, TenantContext, TenantId
from relayforge.domain.values import EffectClass, RunMode
from relayforge.forge.errors import ForgeError
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization

log = logging.getLogger(__name__)

SHADOW_ACTIVITY = "shadow.run_comparison"
# Activity names. The callables are built from an instance with shadow_activity_functions().
ACTIVITIES: tuple[str, ...] = (SHADOW_ACTIVITY,)

SpecProvider = Callable[[TenantContext, str], Awaitable[ShadowSpec]]
GrantProvider = Callable[[TenantContext, str], Awaitable[frozenset[CapabilityId]]]
# One call that returns the registry, the spec and the grants of a spec reference from the same stored state.
BindingLoader = Callable[
    [TenantContext, str], Awaitable[tuple[ForgeRegistry, ShadowSpec, frozenset[CapabilityId]]]
]


@dataclass(frozen=True)
class ShadowInput:
    tenant_id: str
    spec_ref: str
    request_id: str
    principal_id: str | None = None
    trace_id: str | None = None


class ShadowActivities:
    def __init__(
        self,
        registry: ForgeRegistry | None,
        specs: SpecProvider | None,
        grants: GrantProvider | None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        *,
        loader: BindingLoader | None = None,
    ) -> None:
        """Either `loader` (stored state, the production composition) or the three parts (tests)."""
        self._registry = registry
        self._specs = specs
        self._grants = grants
        self._loader = loader
        self._clock = clock

    @activity.defn(name=SHADOW_ACTIVITY)
    async def run_comparison(self, inp: ShadowInput) -> dict[str, Any]:
        return await self.run(inp)

    async def run(self, inp: ShadowInput) -> dict[str, Any]:
        ctx = TenantContext(
            TenantId(UUID(inp.tenant_id)),
            PrincipalId(UUID(inp.principal_id)) if inp.principal_id else None,
            inp.request_id,
            inp.trace_id,
        )
        if self._loader is not None:
            registry, spec, granted = await self._loader(ctx, inp.spec_ref)
        else:
            if self._registry is None or self._specs is None or self._grants is None:
                raise RuntimeError("no shadow providers are bound")  # fails closed, nothing defaults
            registry = self._registry
            spec = await self._specs(ctx, inp.spec_ref)
            granted = await self._grants(ctx, inp.spec_ref)
        auth = ReadAuthorization(RunMode.SHADOW, granted)

        async def read(call: ReadCall) -> ReadResult:
            return await registry.read(ctx, call, auth)

        writes = sum(1 for d in registry.descriptors(ctx) if d.effect_class is not EffectClass.READ)
        report = await run_shadow(
            spec, read, self._clock, write_capabilities_registered=writes, read_errors=(ForgeError,)
        )
        log.info("shadow comparison finished outcome=%s", report.outcome.value)  # no record data in logs
        return report.to_dict()


def shadow_activity_functions(a: ShadowActivities) -> list[Callable[..., object]]:
    return [a.run_comparison]
