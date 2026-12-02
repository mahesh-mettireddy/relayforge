"""INV-13: the idempotency key is derived from the stable logical action ID."""
import hashlib
import uuid

from relayforge.application.dispatch import derive_idempotency_key


def test_idempotency_key_is_a_pure_function_of_tenant_and_logical_action() -> None:
    t, a = uuid.uuid4(), uuid.uuid4()
    assert derive_idempotency_key(t, a) == derive_idempotency_key(t, a)
    assert derive_idempotency_key(t, a) != derive_idempotency_key(t, uuid.uuid4())
    assert derive_idempotency_key(t, a) != derive_idempotency_key(uuid.uuid4(), a)


def test_idempotency_key_fits_the_target_contract() -> None:
    key = derive_idempotency_key(uuid.uuid4(), uuid.uuid4())
    assert 8 <= len(key) <= 200 and key.isascii() and key.isprintable() and " " not in key


def test_idempotency_key_is_stable_across_releases() -> None:
    t, a = uuid.UUID(int=1), uuid.UUID(int=2)
    expected = "rf1-" + hashlib.sha256(f"relayforge.idempotency.v1:{t}:{a}".encode()).hexdigest()[:48]
    assert derive_idempotency_key(t, a) == expected  # the derivation is part of the contract with targets
