"""The Dex `sub` claim (dexidp/dex v2.41.1 server/oauth2.go genSubject, server/internal/codec.go Marshal)."""
import base64
import uuid

import pytest

from relayforge.application.provisioning.dex import LOCAL_CONNECTOR_ID, dex_subject


def _decode(sub: str) -> dict[int, bytes]:
    """Independent minimal protobuf reader: field number to bytes, length-delimited fields only."""
    data = base64.urlsafe_b64decode(sub + "=" * (-len(sub) % 4))
    fields: dict[int, bytes] = {}
    i = 0
    while i < len(data):
        tag = data[i]
        assert tag & 0x07 == 2
        length, shift, i = 0, 0, i + 1
        while True:
            b = data[i]
            i += 1
            length |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        fields[tag >> 3] = data[i : i + length]
        i += length
    return fields


def test_hand_computed_vector() -> None:
    # 0x0a 0x03 "foo" 0x12 0x05 "local"
    assert dex_subject("foo", "local") == "CgNmb28SBWxvY2Fs"


def test_uuid_user_id_round_trips_and_has_no_padding() -> None:
    user_id = str(uuid.uuid4())
    sub = dex_subject(user_id)
    assert "=" not in sub and "+" not in sub and "/" not in sub
    assert _decode(sub) == {1: user_id.encode(), 2: b"local"}
    assert sub != user_id


def test_default_connector_is_the_password_database() -> None:
    assert LOCAL_CONNECTOR_ID == "local"
    assert dex_subject("u-1") == dex_subject("u-1", "local")
    assert dex_subject("u-1", "ldap") != dex_subject("u-1")


def test_empty_connector_is_omitted_like_proto3() -> None:
    assert _decode(dex_subject("u-1", "")) == {1: b"u-1"}


def test_long_values_use_a_multi_byte_length() -> None:
    user_id = "x" * 200
    assert _decode(dex_subject(user_id))[1] == user_id.encode()


def test_empty_user_id_is_refused() -> None:
    with pytest.raises(ValueError):
        dex_subject("")
