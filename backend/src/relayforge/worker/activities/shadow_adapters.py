"""Adapters and descriptors of a bound capability, built from stored connector state (ADR-29).

Nothing here reads a request. The manifest and the secret reference are the stored connector revision. A file
root is a logical name that the operator maps to a directory in the worker's environment, so a manifest can
never name a filesystem path. Unsupported protocols and keys fail closed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from relayforge.application.ports.adapters import ReadAdapter
from relayforge.application.ports.secrets import SecretResolver
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import CapabilityId
from relayforge.domain.values import DataClassification
from relayforge.forge.compute import CAPABILITY_KEY as MATCH_KEY
from relayforge.forge.compute import MatchRecordsAdapter, match_records_descriptor
from relayforge.forge.descriptors import read_descriptor
from relayforge.forge.files import FileReadAdapter
from relayforge.forge.sql import NamedQuery, SqlReadAdapter, SqlSource

FILE_ROOTS_ENV = "RELAYFORGE_FILE_ROOTS"
_SQL_TYPES: Mapping[str, type] = {"str": str, "int": int, "bool": bool}
_DEFAULT_SUFFIXES = (".csv", ".psv", ".json")


class BindingUnsupported(Exception):
    """The stored capability cannot be bound. `code` is a stable reason code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class FileRoots:
    """Logical root name to directory, from the operator's environment (`name=/dir,name2=/dir2`)."""

    roots: Mapping[str, Path] = field(default_factory=dict)

    @classmethod
    def parse(cls, value: str) -> FileRoots:
        roots: dict[str, Path] = {}
        for part in filter(None, (p.strip() for p in value.split(","))):
            name, sep, path = part.partition("=")
            if not sep or not name.strip() or not path.strip():
                raise ValueError(f"{FILE_ROOTS_ENV} entries are name=/directory")
            roots[name.strip()] = Path(path.strip())
        return cls(roots)

    def root(self, name: str) -> Path:
        found = self.roots.get(name)
        if found is None:
            raise BindingUnsupported("FILE_ROOT_UNAVAILABLE", "no directory is configured for the file root")
        return found


@dataclass(frozen=True)
class BoundCapability:
    """One stored, current, authorized READ capability of a contract revision."""

    capability_id: UUID
    key: str
    version: int
    protocol: str
    manifest: Mapping[str, Any]
    read_secret_ref: Mapping[str, Any]
    connector_id: UUID
    connector_revision_id: UUID

    @property
    def destination(self) -> str:
        value = self.manifest.get("capability", {}).get("destination")
        if not isinstance(value, str) or not value:
            raise BindingUnsupported("CAPABILITY_DESTINATION_MISSING", "the capability has no destination")
        return value


def _declared(cap: BoundCapability) -> Mapping[str, Any]:
    declared = cap.manifest.get("capability")
    if not isinstance(declared, dict):
        raise BindingUnsupported("CAPABILITY_MANIFEST_INVALID", "the manifest declares no capability")
    return declared


def sql_source(manifest: Mapping[str, Any], read_ref: Mapping[str, Any]) -> SqlSource:
    try:
        endpoint = manifest["endpoint"]
        return SqlSource(
            host=str(endpoint["host"]),
            port=int(endpoint["port"]),
            dbname=str(endpoint["dbname"]),
            user=str(endpoint["user"]),
            password_ref=str(read_ref["ref"]),
            sslmode=str(endpoint.get("sslmode", "verify-full")),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise BindingUnsupported("CAPABILITY_MANIFEST_INVALID", "the SQL endpoint is not usable") from exc


def file_adapter(manifest: Mapping[str, Any], roots: FileRoots) -> FileReadAdapter:
    try:
        suffixes = tuple(str(s) for s in manifest.get("allowed_suffixes", _DEFAULT_SUFFIXES))
        return FileReadAdapter(
            roots.root(str(manifest["root"])),
            allowed_suffixes=suffixes,
            max_bytes=int(manifest.get("max_bytes", 1024 * 1024)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise BindingUnsupported("CAPABILITY_MANIFEST_INVALID", "the file root is not usable") from exc


def build_adapter(cap: BoundCapability, secrets: SecretResolver, roots: FileRoots) -> ReadAdapter:
    if cap.protocol == "SQL":
        try:
            queries = [
                NamedQuery(
                    str(q["name"]),
                    str(q["sql"]),
                    {k: _SQL_TYPES[v] for k, v in dict(q.get("params", {})).items()},
                    q.get("tenant_param"),
                )
                for q in cap.manifest["queries"]
            ]
            timeout_ms = int(cap.manifest.get("timeout_ms", 3000))
        except (KeyError, TypeError, ValueError) as exc:
            raise BindingUnsupported(
                "CAPABILITY_MANIFEST_INVALID", "the named queries are not usable"
            ) from exc
        return SqlReadAdapter(
            sql_source(cap.manifest, cap.read_secret_ref),
            secrets,
            queries,
            timeout_ms=timeout_ms,
            max_rows=int(cap.manifest.get("max_rows", 50_000)),
        )
    if cap.protocol == "FILE":
        return file_adapter(cap.manifest, roots)
    if cap.protocol == "BUILTIN" and cap.key == MATCH_KEY:
        return MatchRecordsAdapter()
    raise BindingUnsupported("PROTOCOL_UNSUPPORTED", f"no deterministic adapter exists for {cap.protocol}")


def build_descriptor(cap: BoundCapability) -> AdapterDescriptor:
    declared = _declared(cap)
    if cap.protocol == "BUILTIN" and cap.key == MATCH_KEY:
        return match_records_descriptor(CapabilityId(cap.capability_id))
    try:
        classification = DataClassification(str(declared["data_classification"]))
        adapter_id = str(declared["adapter_id"])
    except (KeyError, ValueError) as exc:
        raise BindingUnsupported(
            "CAPABILITY_MANIFEST_INVALID", "the capability declaration is incomplete"
        ) from exc
    egress: dict[str, Any] = {}
    if cap.protocol == "FILE":
        egress = {"network": "none", "file_root": str(cap.manifest.get("root", ""))}
    if cap.protocol == "SQL":
        source = sql_source(cap.manifest, cap.read_secret_ref)
        egress = {"host": source.host, "port": source.port}
    return read_descriptor(
        adapter_id=adapter_id,
        capability_id=CapabilityId(cap.capability_id),
        capability_key=cap.key,
        capability_version=cap.version,
        data_classification=classification,
        input_schema={},
        output_schema={},
        egress_requirements=egress,
        resource_resolver=str(declared.get("resource_resolver", "none")),
        timeout_ms=int(cap.manifest.get("timeout_ms", 3000)),
    )
