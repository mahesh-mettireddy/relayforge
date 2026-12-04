"""Read the facts of an activation manifest from authoritative tables, on the caller's connection (TASK-37).

Used at publication, by the effective-status check at admission and before each write, and by the sweep, so
all
three build the manifest from the same code. It opens no transaction and never writes. Nothing is read from a
cache or a projection.

Dependency keys (`dependency_versions`): CONTRACT is the contract id, CONNECTOR the connector instance id,
CAPABILITY the capability id, and MODEL_PROFILE, PROMPT, POLICY and PRIVACY the id of the bound version row.
The revision number is the contract revision number, the connector revision number, the capability version, or
the version number of the bound row. A newer revision or a state other than CURRENT makes the entry differ.
"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from relayforge.application.activation.errors import IncompleteDependencyVector
from relayforge.application.activation.evidence import RunEvidence
from relayforge.application.activation.model import (
    ActivationInputs,
    Bound,
    ContractFacts,
    DepRow,
    EvidenceFacts,
)
from relayforge.application.evaluation.grading import GRADER_VERSION
from relayforge.domain.errors import NotFound
from relayforge.domain.hashing import canonical_json

Conn = Any
_USABLE_CONNECTOR = ("VALIDATED", "SHADOW_READY", "ACTIVE")


def _hex(value: bytes | memoryview) -> str:
    return bytes(value).hex()


def load_run_evidence(
    conn: Conn, tenant_id: UUID, eval_run_id: UUID
) -> tuple[RunEvidence, EvidenceFacts, bytes]:
    """Returns the run, the evidence facts of the manifest and the current dataset content hash."""
    run = conn.execute(
        "SELECT r.contract_revision_id, r.state, r.kind, r.write_count, r.environment, r.dataset_hash, "
        "r.grader_hash, r.config_hash, r.requested_by, r.dataset_id, d.name, d.version_no, d.content_hash, "
        "d.provenance, d.created_by "
        "FROM eval_runs r JOIN eval_datasets d ON d.tenant_id = r.tenant_id AND d.id = r.dataset_id "
        "WHERE r.tenant_id = %s AND r.id = %s",
        (tenant_id, eval_run_id),
    ).fetchone()
    if run is None:
        raise NotFound("eval run not found")
    rows = conn.execute(
        "SELECT case_id, outcome, reason_code, metrics FROM eval_results WHERE tenant_id = %s AND "
        "eval_run_id = %s "
        "ORDER BY case_id",
        (tenant_id, eval_run_id),
    ).fetchall()
    earliest = conn.execute(
        # The case rows of the holdout split are hidden from this role, so the split is read from the result.
        "SELECT min(x.created_at) FROM eval_results x "
        "JOIN eval_runs er ON er.tenant_id = x.tenant_id AND er.id = x.eval_run_id "
        "WHERE x.tenant_id = %s AND er.dataset_id = %s AND x.metrics->>'split' = 'HOLDOUT'",
        (tenant_id, run[9]),
    ).fetchone()
    results = [(r[1], r[3]) for r in rows]
    report_hash = hashlib.sha256(canonical_json([[str(r[0]), r[1], r[2], r[3]] for r in rows])).hexdigest()
    env = run[4]
    ev = RunEvidence(
        eval_run_id,
        run[0],
        run[1],
        run[2],
        int(run[3]),
        env,
        bytes(run[5]),
        bytes(run[6]),
        bytes(run[7]),
        run[8],
        results,
        dataset_provenance=run[13],
        dataset_created_by=run[14],
        earliest_holdout_at=earliest[0] if earliest else None,
    )
    facts = EvidenceFacts(
        eval_run_id=eval_run_id,
        dataset_id=run[9],
        dataset_name=run[10],
        dataset_version_no=int(run[11]),
        dataset_hash=_hex(run[5]),
        grader_version=str(env.get("grader_version", GRADER_VERSION)),
        grader_hash=_hex(run[6]),
        threshold_hash=str(env["threshold_hash"]),
        report_hash=report_hash,
        runtime_version=str(env["runtime_version"]),
    )
    return ev, facts, bytes(run[12])


def load_inputs(
    conn: Conn,
    tenant_id: UUID,
    contract_revision_id: UUID,
    eval_run_id: UUID,
    approver: UUID,
    expires_at: Any,
    *,
    lock: bool = False,
) -> tuple[ActivationInputs, RunEvidence, bytes]:
    cr = conn.execute(
        "SELECT id, contract_id, revision_no, state, content_hash, business_assertions, prompt_version_id, "
        "model_profile_id, policy_version_id, privacy_version_id FROM contract_revisions "
        "WHERE tenant_id = %s AND id = %s",
        (tenant_id, contract_revision_id),
    ).fetchone()
    if cr is None:
        raise NotFound("contract revision not found")
    contract = ContractFacts(
        cr[0],
        cr[1],
        int(cr[2]),
        cr[3],
        _hex(cr[4]) if cr[4] is not None else "",
        hashlib.sha256(canonical_json(cr[5])).hexdigest(),
    )
    bound: list[Bound] = [Bound("CONTRACT", cr[1], int(cr[2]), cr[0], {"id": str(cr[1])})]
    problems: list[str] = []

    caps = conn.execute(
        "SELECT c.id, c.capability_key, c.capability_version, c.descriptor_hash, c.connector_revision_id "
        "FROM contract_revision_capabilities x JOIN capabilities c ON c.tenant_id = x.tenant_id AND c.id "
        "= x.capability_id "
        "WHERE x.tenant_id = %s AND x.contract_revision_id = %s ORDER BY c.id",
        (tenant_id, contract_revision_id),
    ).fetchall()
    for c in caps:
        bound.append(
            Bound(
                "CAPABILITY",
                c[0],
                int(c[2]),
                None,
                {"id": str(c[0]), "key": c[1], "version": int(c[2]), "descriptor_hash": _hex(c[3])},
            )
        )
    conn_ids = sorted({c[4] for c in caps}, key=str)
    for rev_id in conn_ids:
        r = conn.execute(
            "SELECT id, connector_id, revision_no, config_hash, adapter_fingerprint, lifecycle_state "
            "FROM connector_revisions WHERE tenant_id = %s AND id = %s",
            (tenant_id, rev_id),
        ).fetchone()
        if r is None:
            raise NotFound("connector revision not found")
        if r[5] not in _USABLE_CONNECTOR:
            problems.append(f"CONNECTOR:{r[1]}:{str(r[5]).lower()}")
        bound.append(
            Bound(
                "CONNECTOR",
                r[1],
                int(r[2]),
                r[0],
                {
                    "connector_id": str(r[1]),
                    "id": str(r[0]),
                    "revision_no": int(r[2]),
                    "config_hash": _hex(r[3]),
                    "adapter_fingerprint": r[4],
                },
            )
        )

    m = conn.execute(
        "SELECT id, version_no, fingerprint, lifecycle, provider, model_id, region, context_limit_tokens, "
        "max_output_tokens, temperature, tokenizer_strategy FROM model_profiles WHERE tenant_id = %s AND "
        "id = %s",
        (tenant_id, cr[7]),
    ).fetchone()
    if m is None:
        raise NotFound("model profile not found")
    bound.append(
        Bound(
            "MODEL_PROFILE",
            m[0],
            int(m[1]),
            None,
            {
                "id": str(m[0]),
                "version_no": int(m[1]),
                "fingerprint": _hex(m[2]),
                "provider": m[4],
                "model_id": m[5],
                "region": m[6],
                "context_limit_tokens": int(m[7]),
                "max_output_tokens": int(m[8]),
                "temperature": None if m[9] is None else format(m[9], "f"),
                "tokenizer_strategy": m[10],
            },
        )
    )
    if m[3] != "APPROVED":
        problems.append(f"MODEL_PROFILE:{m[0]}:{str(m[3]).lower()}")
    for kind, table, row_id in (
        ("PROMPT", "prompt_versions", cr[6]),
        ("POLICY", "policy_versions", cr[8]),
        ("PRIVACY", "privacy_versions", cr[9]),
    ):
        v = conn.execute(
            f"SELECT id, version_no, fingerprint, lifecycle FROM {table} WHERE tenant_id = %s AND id = %s",  # noqa: S608
            (tenant_id, row_id),
        ).fetchone()
        if v is None:
            raise NotFound(f"{table} row not found")
        bound.append(
            Bound(
                kind,
                v[0],
                int(v[1]),
                None,
                {"id": str(v[0]), "version_no": int(v[1]), "fingerprint": _hex(v[2])},
            )
        )
        if v[3] != "APPROVED":
            problems.append(f"{kind}:{v[0]}:{str(v[3]).lower()}")
    if problems:
        raise IncompleteDependencyVector(sorted(problems))

    lock_sql = " FOR SHARE" if lock else ""  # a concurrent dependency change waits for this transaction
    dep_rows: list[DepRow] = []
    for b in bound:
        d = conn.execute(
            "SELECT dep_type, dep_id, current_revision_no, current_revision_id, revocation_epoch, state "
            "FROM dependency_versions WHERE tenant_id = %s AND dep_type = %s AND dep_id = %s" + lock_sql,
            (tenant_id, b.dep_type, b.dep_id),
        ).fetchone()
        if d is not None:
            dep_rows.append(DepRow(d[0], d[1], int(d[2]), d[3], int(d[4]), d[5]))
    ev, facts, current_hash = load_run_evidence(conn, tenant_id, eval_run_id)
    inputs = ActivationInputs(tenant_id, contract, tuple(bound), tuple(dep_rows), facts, approver, expires_at)
    return inputs, ev, current_hash
