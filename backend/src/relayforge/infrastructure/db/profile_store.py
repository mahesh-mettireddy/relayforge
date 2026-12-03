"""Model profiles and prompt versions: list and create (API-030..033, DATA-T16, DATA-T17).

Both are immutable versions (DATA-IMM-01, rf_api has no UPDATE on either table). A change is a new row with
the next `version_no` of the same name, and the caller names the version it edited (`base_version_no`), as for
policies. A version is created APPROVED, like policies: no contract route approves a profile, and nothing
runs on one until a contract revision pins it, an evaluation covers it and an independent approver
activates it.
A profile holds a `SecretRef` (a provider and a name), never a value. Each new version registers its CURRENT
dependency row so the activation vector and approvals see it.
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pgerr
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.infrastructure.db.mutations import Caller, Done, Mutator, Outcome, StoreError
from relayforge.infrastructure.db.policy_store import (
    _invalid,
    _iso,
    _next_version,
    _page,
    _register,
    fingerprint,
)
from relayforge.infrastructure.db.pool import ConnectionProvider

MODEL_SELECT = (
    "SELECT id, name, version_no, fingerprint, author, lifecycle, created_at, provider, model_id,"
    " capabilities,"
    " region, context_limit_tokens, max_output_tokens, temperature, tokenizer_strategy,"
    " input_cost_per_mtok_amount, output_cost_per_mtok_amount, cost_currency, cost_state,"
    " allowed_destination_class, fallback_profile_id, secret_ref FROM model_profiles WHERE tenant_id = %s"
)
PROMPT_SELECT = (
    "SELECT id, name, version_no, fingerprint, author, lifecycle, created_at, template_ref, variables_schema"
    " FROM prompt_versions WHERE tenant_id = %s"
)
TEMPLATE_KINDS = ("PROMPT_TEMPLATE", "ATTACHMENT")
MAX_TEMPERATURE = Decimal("2")


def _next(conn: Any, table: str, tenant: UUID, name: str, base: int | None) -> int:
    """The next version number. A name that exists needs the caller to name the version it edited."""
    exists = conn.execute(
        f"SELECT 1 FROM {table} WHERE tenant_id = %s AND name = %s LIMIT 1",  # noqa: S608 (constant table name)
        (tenant, name),
    ).fetchone()
    if exists is not None and base is None:
        raise StoreError(
            "DUPLICATE_NAME", "A version of this name exists. Name the version you edit as base_version_no."
        )
    return _next_version(conn, table, tenant, name, base)


def _decimal(value: Any) -> str | None:
    """A persisted decimal as the contract's decimal string, without a trailing exponent or padding zeros."""
    if value is None:
        return None
    text = format(Decimal(value), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _model(raw: tuple[Any, ...]) -> dict[str, Any]:
    secret = raw[21] if isinstance(raw[21], dict) else {}
    return {
        "id": str(raw[0]),
        "name": raw[1],
        "version_no": int(raw[2]),
        "fingerprint": bytes(raw[3]).hex(),
        "author": str(raw[4]),
        "lifecycle": raw[5],
        "provider": raw[7],
        "model_id": raw[8],
        "capabilities": raw[9],
        "region": raw[10],
        "context_limit_tokens": int(raw[11]),
        "max_output_tokens": int(raw[12]),
        "temperature": _decimal(raw[13]),
        "tokenizer_strategy": raw[14],
        "cost": {
            "input_per_mtok": _decimal(raw[15]),
            "output_per_mtok": _decimal(raw[16]),
            "currency": raw[17],
            "state": raw[18],
        },
        "allowed_destination_class": raw[19],
        "fallback_profile_id": str(raw[20]) if raw[20] else None,
        "secret_ref": {k: secret[k] for k in ("provider", "ref", "version") if k in secret},
        "created_at": _iso(raw[6]),
    }


def _prompt(raw: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(raw[0]),
        "name": raw[1],
        "version_no": int(raw[2]),
        "fingerprint": bytes(raw[3]).hex(),
        "author": str(raw[4]),
        "lifecycle": raw[5],
        "template_ref": str(raw[7]),
        "variables_schema": raw[8] if isinstance(raw[8], dict) else {},
        "created_at": _iso(raw[6]),
    }


def _cost(body: dict[str, Any]) -> tuple[Decimal | None, Decimal | None, str | None, str]:
    """The price columns of the request. An absent cost is UNKNOWN, never zero (CTX-24)."""
    cost = body.get("cost")
    if cost is None or cost["state"] == "UNKNOWN":
        if cost is not None and any(
            cost.get(k) is not None for k in ("input_per_mtok", "output_per_mtok", "currency")
        ):
            raise _invalid("cost", "UNKNOWN_HAS_PRICE", "An UNKNOWN cost carries no price or currency.")
        return None, None, None, "UNKNOWN"
    if (
        cost.get("input_per_mtok") is None
        or cost.get("output_per_mtok") is None
        or cost.get("currency") is None
    ):
        raise _invalid("cost", "KNOWN_NEEDS_PRICE", "A KNOWN cost needs both prices and a currency.")
    try:
        inp, out = Decimal(cost["input_per_mtok"]), Decimal(cost["output_per_mtok"])
    except InvalidOperation:
        raise _invalid("cost", "INVALID_DECIMAL", "A price is not a decimal.") from None
    if inp < 0 or out < 0:
        raise _invalid("cost", "NEGATIVE_PRICE", "A price cannot be negative.")
    return inp, out, cost["currency"], "KNOWN"


class ModelProfileStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    def list_profiles(
        self, caller: Caller, limit: int, after: tuple[datetime, UUID] | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        rows, nxt = _page(self._connect, caller, "profile:read", MODEL_SELECT, limit, after)
        return [_model(r) for r in rows], nxt

    def create_profile(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        name, base = body["name"], body.get("base_version_no")

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            if not body["capabilities"]["structured_output"]:
                raise StoreError(
                    "MODEL_UNSUPPORTED",
                    "The profile cannot return structured output. There is no looser parsing.",
                )
            if body["max_output_tokens"] > body["context_limit_tokens"]:
                raise _invalid(
                    "max_output_tokens",
                    "ABOVE_CONTEXT_LIMIT",
                    "The output limit cannot exceed the context limit.",
                )
            temperature = body.get("temperature")
            if temperature is not None and not Decimal(0) <= Decimal(temperature) <= MAX_TEMPERATURE:
                raise _invalid("temperature", "OUT_OF_RANGE", "The temperature is between 0 and 2.")
            inp, out, currency, cost_state = _cost(body)
            fallback = body.get("fallback_profile_id")
            if fallback is not None:
                found = conn.execute(
                    "SELECT lifecycle FROM model_profiles WHERE tenant_id = %s AND id = %s",
                    (tenant, fallback),
                ).fetchone()
                if found is None or found[0] == "RETIRED":
                    raise _invalid(
                        "fallback_profile_id", "NOT_FOUND", "No usable profile with this ID in the workspace."
                    )
            version_no = _next(conn, "model_profiles", tenant, name, base)
            content = {
                k: body.get(k)
                for k in (
                    "provider",
                    "model_id",
                    "capabilities",
                    "region",
                    "context_limit_tokens",
                    "max_output_tokens",
                    "temperature",
                    "tokenizer_strategy",
                    "cost",
                    "allowed_destination_class",
                    "fallback_profile_id",
                    "secret_ref",
                )
            }
            profile_id, digest = uuid4(), fingerprint(content)
            try:
                with conn.transaction():  # a concurrent creator of the same version loses on the unique key
                    conn.execute(
                        "INSERT INTO model_profiles (tenant_id, id, name, version_no, fingerprint, author,"
                        " lifecycle, provider, model_id, capabilities, region, context_limit_tokens,"
                        " max_output_tokens, temperature, tokenizer_strategy, input_cost_per_mtok_amount,"
                        " output_cost_per_mtok_amount, cost_currency, cost_state, allowed_destination_class,"
                        " fallback_profile_id, secret_ref)"
                        " VALUES (%s,%s,%s,%s,%s,%s,'APPROVED',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (
                            tenant,
                            profile_id,
                            name,
                            version_no,
                            digest,
                            caller.principal_id,
                            body["provider"],
                            body["model_id"],
                            Jsonb(body["capabilities"]),
                            body.get("region"),
                            body["context_limit_tokens"],
                            body["max_output_tokens"],
                            temperature,
                            body["tokenizer_strategy"],
                            inp,
                            out,
                            currency,
                            cost_state,
                            body["allowed_destination_class"],
                            fallback,
                            Jsonb(body["secret_ref"]),
                        ),
                    )
            except pgerr.UniqueViolation as exc:
                raise StoreError("REVISION_CONFLICT", "The latest version changed. Read it again.") from exc
            _register(conn, tenant, "MODEL_PROFILE", profile_id, version_no)
            raw = conn.execute(MODEL_SELECT + " AND id = %s", (tenant, profile_id)).fetchone()
            assert raw is not None  # noqa: S101
            return Done(
                201,
                _model(raw),
                "model_profile",
                profile_id,
                {
                    "name": name,
                    "version_no": version_no,
                    "fingerprint": digest.hex(),
                    "provider": body["provider"],
                    "model_id": body["model_id"],
                    "secret_provider": body["secret_ref"]["provider"],
                },
            )

        return self._mutations.run(
            caller,
            permission="profile:write",
            event="model_profile.created",
            operation="POST /v1/model-profiles",
            key=key,
            request=body,
            work=work,
        )


class PromptVersionStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    def list_prompts(
        self, caller: Caller, limit: int, after: tuple[datetime, UUID] | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        rows, nxt = _page(self._connect, caller, "profile:read", PROMPT_SELECT, limit, after)
        return [_prompt(r) for r in rows], nxt

    def create_prompt(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        name, base = body["name"], body.get("base_version_no")

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            template = conn.execute(
                "SELECT kind, content_type, state, checksum_sha256 FROM artifacts"
                " WHERE tenant_id = %s AND id = %s",
                (tenant, body["template_ref"]),
            ).fetchone()
            if template is None or template[2] != "ACTIVE":
                raise _invalid(
                    "template_ref", "NOT_FOUND", "No active artifact with this ID in the workspace."
                )
            if template[0] not in TEMPLATE_KINDS or template[1] != "text/plain":
                raise _invalid(
                    "template_ref", "NOT_A_TEMPLATE", "The template is a plain text prompt template artifact."
                )
            version_no = _next(conn, "prompt_versions", tenant, name, base)
            # The template's content hash is part of the identity: a version names exact template bytes.
            digest = fingerprint(
                {"template_sha256": bytes(template[3]).hex(), "variables_schema": body["variables_schema"]}
            )
            version_id = uuid4()
            try:
                with conn.transaction():
                    conn.execute(
                        "INSERT INTO prompt_versions (tenant_id, id, name, version_no, fingerprint, author,"
                        " lifecycle, template_ref, variables_schema)"
                        " VALUES (%s,%s,%s,%s,%s,%s,'APPROVED',%s,%s)",
                        (
                            tenant,
                            version_id,
                            name,
                            version_no,
                            digest,
                            caller.principal_id,
                            body["template_ref"],
                            Jsonb(body["variables_schema"]),
                        ),
                    )
            except pgerr.UniqueViolation as exc:
                raise StoreError("REVISION_CONFLICT", "The latest version changed. Read it again.") from exc
            _register(conn, tenant, "PROMPT", version_id, version_no)
            raw = conn.execute(PROMPT_SELECT + " AND id = %s", (tenant, version_id)).fetchone()
            assert raw is not None  # noqa: S101
            return Done(
                201,
                _prompt(raw),
                "prompt_version",
                version_id,
                {
                    "name": name,
                    "version_no": version_no,
                    "fingerprint": digest.hex(),
                    "template_ref": str(body["template_ref"]),
                },
            )

        return self._mutations.run(
            caller,
            permission="profile:write",
            event="prompt_version.created",
            operation="POST /v1/prompt-versions",
            key=key,
            request=body,
            work=work,
        )
