"""Artifact routes: metadata or download (API-100) and upload (API-101).

A download answers with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`, always as
`application/octet-stream`, with the checksum and no storage reference. An upload takes a multipart form or a
raw body whose `Content-Type` is on the allowlist. Anything else is refused, and the bytes must fit the type
they claim. The workspace quota decides the size, and a workspace without a configured quota cannot upload.
"""

import re
from typing import Annotated, Any
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Query, Request, Response
from starlette.datastructures import UploadFile

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import IdempotencyKey, caller_of, errors, reply
from relayforge.api.problem import ApiError, request_id_header
from relayforge.api.schemas_run_reads import Artifact
from relayforge.infrastructure.db.artifact_store import (
    CLASSES,
    CONTENT_TYPES,
    MAX_ARTIFACT_BYTES,
    UPLOAD_KINDS,
    ArtifactStore,
    Download,
)
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

BINARY = {"type": "string", "format": "binary"}
UPLOAD_BODY: dict[str, Any] = {
    "required": True,
    "content": {
        "multipart/form-data": {
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "file": BINARY,
                    "kind": {"type": "string", "enum": list(UPLOAD_KINDS)},
                    "sensitivity": {"type": "string", "enum": list(CLASSES)},
                    "original_name": {"type": "string", "minLength": 1, "maxLength": 255},
                },
                "required": ["file", "kind", "sensitivity"],
            }
        },
        "application/octet-stream": {"schema": BINARY},
    },
}
FORM_FIELDS = frozenset({"file", "kind", "sensitivity", "original_name"})
SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
UNSAFE_NAME = re.compile(r"[\x00-\x1f\x7f]")
RAW_KIND, RAW_SENSITIVITY = (
    "ATTACHMENT",
    "CONFIDENTIAL",
)  # a raw body names neither: the stricter class applies


def _field(name: str, code: str, message: str) -> ApiError:
    return ApiError(
        "VALIDATION_FAILED",
        "The upload is not valid.",
        field_errors=[{"field": name, "code": code, "message": message}],
    )


def _filename(download: Download, artifact_id: UUID) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", download.name or "")[:100].strip("._")
    return safe or f"artifact-{artifact_id}"


def _clean_name(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 255 or UNSAFE_NAME.search(value):
        raise _field("original_name", "INVALID", "The name is 1 to 255 printable characters.")
    base = re.split(r"[\\/]", value)[-1].strip()
    return base or None


async def _parse(request: Request) -> dict[str, Any]:
    mime = request.headers.get("content-type", "").split(";")[0].strip().lower()
    checksum = request.headers.get("x-checksum-sha256")
    if checksum is not None and not SHA256.match(checksum):
        raise _field("checksum", "INVALID", "X-Checksum-SHA256 is 64 hexadecimal characters.")
    if mime == "multipart/form-data":
        form = await request.form(max_files=1, max_fields=8)
        extra = sorted(set(form.keys()) - FORM_FIELDS)
        if extra:
            raise _field(extra[0], "UNKNOWN_FIELD", "The field is not part of the upload.")
        part = form.get("file")
        if not isinstance(part, UploadFile):
            raise _field("file", "REQUIRED", "A file part is required.")
        kind, sensitivity = form.get("kind"), form.get("sensitivity")
        if kind not in UPLOAD_KINDS:
            raise _field("kind", "INVALID", "The kind is INPUT_FILE or ATTACHMENT.")
        if sensitivity not in CLASSES:
            raise _field("sensitivity", "INVALID", "The sensitivity is not a known class.")
        declared = (part.content_type or "").split(";")[0].strip().lower()
        content = await part.read()
        name = _clean_name(form.get("original_name") or part.filename)
    elif mime in CONTENT_TYPES:
        declared, kind, sensitivity, name = mime, RAW_KIND, RAW_SENSITIVITY, None
        content = await request.body()
    else:
        raise ApiError("UNSUPPORTED_MEDIA_TYPE", "The content type is not accepted.")
    if declared not in CONTENT_TYPES:
        raise ApiError("UNSUPPORTED_MEDIA_TYPE", "The content type of the file is not accepted.")
    if len(content) > MAX_ARTIFACT_BYTES:
        raise ApiError("PAYLOAD_TOO_LARGE", "The artifact is larger than the upload limit.")
    return {
        "content": content,
        "content_type": declared,
        "kind": kind,
        "sensitivity": sensitivity,
        "original_name": name,
        "client_checksum": checksum,
    }


def build_artifacts_router(auth: Authenticator, store: ArtifactStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/artifacts/{id}",
        operation_id="api_100",
        summary="GET /v1/artifacts/{id}",
        response_model=Artifact,
        responses={
            200: {
                "description": "Metadata, or the bytes when download is true",
                "content": {"application/octet-stream": {"schema": BINARY}},
            },
            **errors(401, 403, 404, 413, 429, 500, 503),
        },
    )
    def get_artifact(
        request: Request,
        id: UUID,  # noqa: A002
        identity: Identity,
        download: Annotated[bool, Query()] = False,
    ) -> Any:
        found = store.get(caller_of(request, identity), id, download=download)
        if not isinstance(found, Download):
            return found
        return Response(
            found.content,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="{_filename(found, id)}"',
                "X-Content-Type-Options": "nosniff",
                "X-Checksum-SHA256": found.checksum,
                "Cache-Control": "no-store",
            },
        )

    @router.post(
        "/v1/artifacts",
        status_code=201,
        operation_id="api_101",
        summary="POST /v1/artifacts",
        response_model=Artifact,
        responses=errors(400, 401, 403, 404, 413, 415, 422, 429, 500, 503),
        openapi_extra={"requestBody": UPLOAD_BODY},
    )
    async def upload_artifact(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey
    ) -> dict[str, Any]:
        parsed = await _parse(request)
        outcome = await anyio.to_thread.run_sync(
            lambda: store.upload(caller_of(request, identity), key, **parsed)
        )
        return reply(outcome, response)

    return router
