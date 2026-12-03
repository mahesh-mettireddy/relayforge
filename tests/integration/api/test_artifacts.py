"""API-100, API-101: artifact upload, metadata and download (DATA-ART-01..04, DATA-T40).

Allowlisted content only, quotas that deny when unset, integrity on read, `attachment` and `nosniff` on every
download, no storage reference anywhere, default deny, idempotency and tenant isolation.
"""

import hashlib
import uuid

import psycopg
from api_helpers import ORIGIN, admin, err, example, idem, make_world, schema_check, session_cookie

from relayforge.api.auth.router import CSRF_HEADER

PERMS = ("artifact:read", "artifact:write")
CSV = b"id,amount\n1,10.50\n2,3.25\n"


def world(env, keys, perms=PERMS, each=1_000_000, total=5_000_000):  # type: ignore[no-untyped-def]
    w = make_world(env, keys, perms=perms, label="a")
    admin(env, "UPDATE workspace_settings SET max_artifact_bytes_each = %s, max_artifact_bytes_total = %s,"
          " retention_days = '{\"artifact\": 30}' WHERE tenant_id = %s", (each, total, w.tenant))
    return w


def upload(http, w, content=CSV, ctype="text/csv", name="ledger.csv", kind="INPUT_FILE", sensitivity="INTERNAL",
           extra=None, key=None):  # type: ignore[no-untyped-def]
    return http.post("/v1/artifacts", files={"file": (name, content, ctype)},
                     data={"kind": kind, "sensitivity": sensitivity}, headers={**w.headers, **(key or idem()), **(extra or {})})


def test_a_multipart_upload_is_stored_and_described(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    key = idem()
    r = upload(http, w, key=key)
    assert r.status_code == 201, r.text
    art = r.json()
    schema_check("Artifact", art)
    example("api_101_artifact", art)
    assert art["kind"] == "INPUT_FILE" and art["content_type"] == "text/csv" and art["sensitivity"] == "INTERNAL"
    assert art["byte_size"] == len(CSV) and art["checksum_sha256"] == hashlib.sha256(CSV).hexdigest()
    assert art["created_by"] == str(w.principal) and art["state"] == "ACTIVE" and art["original_name"] == "ledger.csv"
    assert art["retention_class"] == "ret:artifact" and art["expires_at"] and art["legal_hold"] is False
    assert "storage_ref" not in art and "pg:" not in r.text
    assert bytes(admin(env, "SELECT content FROM artifact_blobs WHERE artifact_id = %s", (art["id"],))[0][0]) == CSV
    assert admin(env, "SELECT bytes_used, artifact_count FROM tenant_storage_usage WHERE tenant_id = %s", (w.tenant,)) == [
        (len(CSV), 1)]
    audit = admin(env, "SELECT decision, data ->> 'byte_size', data::text FROM audit_events WHERE tenant_id = %s"
                  " AND event_type = 'artifact.uploaded'", (w.tenant,))
    assert audit[0][:2] == ("ALLOW", str(len(CSV))) and "1,10.50" not in audit[0][2]  # content never reaches the audit
    replay = upload(http, w, key=key)
    assert replay.status_code == 201 and replay.headers["idempotent-replayed"] == "true" and replay.json() == art
    assert admin(env, "SELECT count(*) FROM artifacts WHERE tenant_id = %s AND kind = 'INPUT_FILE'", (w.tenant,))[0][0] >= 1
    err(upload(http, w, content=b"id\n9\n", key=key), 409, "IDEMPOTENCY_KEY_REUSED")
    assert admin(env, "SELECT artifact_count FROM tenant_storage_usage WHERE tenant_id = %s", (w.tenant,)) == [(1,)]


def test_a_raw_upload_takes_the_stricter_defaults(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    sha = hashlib.sha256(CSV).hexdigest()
    r = http.post("/v1/artifacts", content=CSV, headers={**w.headers, **idem(), "Content-Type": "text/csv",
                                                         "X-Checksum-SHA256": sha})
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "ATTACHMENT" and r.json()["sensitivity"] == "CONFIDENTIAL" and r.json()["original_name"] is None
    err(http.post("/v1/artifacts", content=CSV, headers={**w.headers, **idem(), "Content-Type": "text/csv",
                                                         "X-Checksum-SHA256": "0" * 64}), 422, "VALIDATION_FAILED")
    err(http.post("/v1/artifacts", content=CSV, headers={**w.headers, **idem(), "Content-Type": "text/csv",
                                                         "X-Checksum-SHA256": "xyz"}), 422, "VALIDATION_FAILED")


def test_only_allowlisted_and_honest_content_is_accepted(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    err(http.post("/v1/artifacts", content=b"\x7fELF", headers={**w.headers, **idem(),
                                                              "Content-Type": "application/octet-stream"}), 415,
        "UNSUPPORTED_MEDIA_TYPE")
    err(upload(http, w, content=b"\x89PNG", ctype="image/png", name="x.png"), 415, "UNSUPPORTED_MEDIA_TYPE")
    err(upload(http, w, content=b"{not json", ctype="application/json", name="x.json"), 422, "VALIDATION_FAILED")
    err(upload(http, w, content=b"plain\x00binary", ctype="text/plain", name="x.txt"), 422, "VALIDATION_FAILED")
    err(upload(http, w, content=b"\xff\xfe\x00", ctype="text/csv"), 422, "VALIDATION_FAILED")
    err(upload(http, w, content=b"not a pdf", ctype="application/pdf", name="x.pdf"), 422, "VALIDATION_FAILED")
    assert upload(http, w, content=b"%PDF-1.7\n%...", ctype="application/pdf", name="x.pdf").status_code == 201
    assert upload(http, w, content=b'{"a": 1}', ctype="application/json", name="x.json").status_code == 201
    err(upload(http, w, kind="REPORT"), 422, "VALIDATION_FAILED")  # only INPUT_FILE and ATTACHMENT are uploadable
    err(upload(http, w, sensitivity="SECRET"), 422, "VALIDATION_FAILED")
    err(http.post("/v1/artifacts", files={"file": ("a.csv", CSV, "text/csv")}, data={"kind": "INPUT_FILE"},
                  headers={**w.headers, **idem()}), 422, "VALIDATION_FAILED")  # no sensitivity
    err(http.post("/v1/artifacts", files={"file": ("a.csv", CSV, "text/csv")},
                  data={"kind": "INPUT_FILE", "sensitivity": "PUBLIC", "tenant_id": str(w.tenant)},
                  headers={**w.headers, **idem()}), 422, "VALIDATION_FAILED")
    err(http.post("/v1/artifacts", data={"kind": "INPUT_FILE", "sensitivity": "PUBLIC"}, headers={**w.headers, **idem()}),
        415, "UNSUPPORTED_MEDIA_TYPE")  # a urlencoded form is not an upload
    err(http.post("/v1/artifacts", files={"kind": (None, "INPUT_FILE"), "sensitivity": (None, "PUBLIC")},
                  headers={**w.headers, **idem()}), 422, "VALIDATION_FAILED")  # a multipart form without a file part
    err(http.post("/v1/artifacts", content=b"{}", headers={**w.headers, **idem(), "Content-Type": "application/xml"}),
        415, "UNSUPPORTED_MEDIA_TYPE")
    err(http.post("/v1/artifacts", headers={**w.headers}), 400, "IDEMPOTENCY_KEY_REQUIRED")


def test_quotas_deny_when_unset_and_limit_when_set(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    unset = make_world(env, keys, perms=PERMS, label="q")  # the synthetic workspace has no artifact quota
    body = err(upload(http, unset), 429, "QUOTA_EXCEEDED")
    assert body["details"] == {"configured": False}
    small = world(env, keys, each=10, total=1_000)
    err(upload(http, small), 413, "PAYLOAD_TOO_LARGE")
    tight = world(env, keys, each=1000, total=len(CSV) + 5)
    assert upload(http, tight).status_code == 201
    err(upload(http, tight, content=CSV + b"3,1\n"), 429, "QUOTA_EXCEEDED")
    assert admin(env, "SELECT bytes_used, artifact_count FROM tenant_storage_usage WHERE tenant_id = %s", (tight.tenant,)) == [
        (len(CSV), 1)]  # the refused upload left no usage and no row behind
    assert admin(env, "SELECT count(*) FROM artifacts WHERE tenant_id = %s AND created_by = %s", (tight.tenant, tight.principal)) == [(1,)]
    big = world(env, keys, each=50_000_000, total=100_000_000)
    err(http.post("/v1/artifacts", content=b"a" * (9 * 1024 * 1024), headers={**big.headers, **idem(),
                                                                              "Content-Type": "text/plain"}), 413, "PAYLOAD_TOO_LARGE")


def test_a_download_is_an_attachment_with_integrity_and_audit(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    art = upload(http, w, name="../../etc/led ger.csv").json()
    assert art["original_name"] == "led ger.csv"  # a path is cut to its file name
    meta = http.get(f"/v1/artifacts/{art['id']}", headers=w.headers)
    assert meta.status_code == 200 and meta.json() == art and meta.headers["content-type"].startswith("application/json")
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'artifact.downloaded'",
                 (w.tenant,)) == [(0,)]  # metadata is not a download
    dl = http.get(f"/v1/artifacts/{art['id']}", params={"download": "true"}, headers=w.headers)
    assert dl.status_code == 200 and dl.content == CSV
    assert dl.headers["content-type"] == "application/octet-stream"
    assert dl.headers["content-disposition"] == 'attachment; filename="led_ger.csv"'
    assert dl.headers["x-content-type-options"] == "nosniff" and dl.headers["x-checksum-sha256"] == art["checksum_sha256"]
    assert dl.headers["cache-control"] == "no-store" and "pg:" not in str(dl.headers)
    assert admin(env, "SELECT decision, data ->> 'checksum_sha256' FROM audit_events WHERE tenant_id = %s"
                 " AND event_type = 'artifact.downloaded'", (w.tenant,)) == [("ALLOW", art["checksum_sha256"])]
    err(http.get(f"/v1/artifacts/{art['id']}", params={"download": "maybe"}, headers=w.headers), 422, "VALIDATION_FAILED")
    err(http.get(f"/v1/artifacts/{uuid.uuid4()}", headers=w.headers), 404, "NOT_FOUND")
    # a deleted artifact keeps its metadata and has no content
    admin(env, "UPDATE artifacts SET state = 'DELETED', deleted_at = now() WHERE id = %s", (art["id"],))
    assert http.get(f"/v1/artifacts/{art['id']}", headers=w.headers).json()["state"] == "DELETED"
    err(http.get(f"/v1/artifacts/{art['id']}", params={"download": "true"}, headers=w.headers), 404, "NOT_FOUND")


def test_a_tampered_blob_fails_the_integrity_check(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    art = upload(http, w).json()
    with psycopg.connect(env.dsn["rf_admin"]) as conn:  # the owner switches the immutability trigger off to tamper
        conn.execute("ALTER TABLE artifact_blobs DISABLE TRIGGER USER")
        conn.execute("UPDATE artifact_blobs SET content = %s WHERE artifact_id = %s", (b"tampered", art["id"]))
        conn.execute("ALTER TABLE artifact_blobs ENABLE TRIGGER USER")
    err(http.get(f"/v1/artifacts/{art['id']}", params={"download": "true"}, headers=w.headers), 500, "INTERNAL_ERROR")
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'artifact.downloaded'",
                 (w.tenant,)) == [(0,)]  # nothing was served, so nothing is recorded as downloaded


def test_artifact_access_is_default_deny_isolated_and_csrf_protected(http, env, keys) -> None:  # type: ignore[no-untyped-def]
    w = world(env, keys)
    art = upload(http, w).json()
    reader = world(env, keys, perms=("artifact:read",))
    err(upload(http, reader), 403, "FORBIDDEN")
    assert admin(env, "SELECT decision FROM audit_events WHERE tenant_id = %s AND event_type = 'artifact.uploaded.denied'",
                 (reader.tenant,)) == [("DENY",)]
    nobody = world(env, keys, perms=("run:read",))
    err(http.get(f"/v1/artifacts/{art['id']}", headers=nobody.headers), 403, "FORBIDDEN")
    other = world(env, keys)
    err(http.get(f"/v1/artifacts/{art['id']}", headers=other.headers), 404, "NOT_FOUND")  # another workspace's artifact
    err(http.get(f"/v1/artifacts/{art['id']}", params={"download": "true"}, headers=other.headers), 404, "NOT_FOUND")
    err(http.get(f"/v1/artifacts/{art['id']}"), 401, "AUTH_REQUIRED")
    cookie, csrf = session_cookie(env, w.tenant, w.principal)
    files = {"file": ("a.csv", CSV, "text/csv")}
    data = {"kind": "INPUT_FILE", "sensitivity": "INTERNAL"}
    err(http.post("/v1/artifacts", files=files, data=data, headers={**cookie, **idem()}), 403, "CSRF_FAILED")
    ok = http.post("/v1/artifacts", files=files, data=data, headers={**cookie, **idem(), CSRF_HEADER: csrf, "Origin": ORIGIN})
    assert ok.status_code == 201, ok.text
    with psycopg.connect(env.dsn["rf_api"]) as conn:  # content never changes: the API role cannot rewrite a blob
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(w.tenant),))
        try:
            conn.execute("UPDATE artifact_blobs SET content = %s WHERE artifact_id = %s", (b"x", art["id"]))
            raise AssertionError("the API role rewrote an artifact")
        except psycopg.errors.InsufficientPrivilege:
            pass
