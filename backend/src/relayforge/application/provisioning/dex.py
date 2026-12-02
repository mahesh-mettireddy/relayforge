"""The `sub` claim Dex puts in an ID token.

Dex does not use the raw user ID as `sub`. It marshals `IDTokenSubject{user_id = 1, conn_id = 2}` as
protobuf and encodes the bytes with unpadded base64url (dexidp/dex v2.41.1: server/oauth2.go `genSubject`,
server/internal/types.proto, server/internal/codec.go `Marshal`). Static users of the password database use
the connector ID "local" (server/server.go `LocalConnector`). proto3 omits empty strings.
The API stores and matches this value in `principals.subject` (infrastructure/identity/sessions.py).
"""
import base64

LOCAL_CONNECTOR_ID = "local"
_USER_ID_TAG = 0x0A  # field 1, wire type 2 (length delimited)
_CONN_ID_TAG = 0x12  # field 2, wire type 2


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        low = value & 0x7F
        value >>= 7
        if value:
            out.append(low | 0x80)
        else:
            out.append(low)
            return bytes(out)


def dex_subject(user_id: str, connector_id: str = LOCAL_CONNECTOR_ID) -> str:
    if not user_id:
        raise ValueError("a Dex user ID is required")
    message = b""
    for tag, value in ((_USER_ID_TAG, user_id), (_CONN_ID_TAG, connector_id)):
        if value:
            raw = value.encode("utf-8")
            message += bytes([tag]) + _varint(len(raw)) + raw
    return base64.urlsafe_b64encode(message).decode("ascii").rstrip("=")
