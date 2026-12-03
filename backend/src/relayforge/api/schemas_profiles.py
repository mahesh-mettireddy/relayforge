"""DTOs of model profiles and prompt versions (API-030..033, DATA-T16, DATA-T17).

A profile names its secret (`SecretRef`), never a value. Both resources are immutable versions: a change is
a new row with the next `version_no` of the same name.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import Classification, Decimal_, Hex64, JsonDocument, SecretRef, Strict
from relayforge.api.schemas_governance import Lifecycle, Name


class ModelCapabilities(Strict):
    structured_output: bool
    reasoning_tokens: bool | SkipJsonSchema[None] = None
    cached_tokens: bool | SkipJsonSchema[None] = None


class ModelCost(Strict):
    input_per_mtok: Decimal_ | None
    output_per_mtok: Decimal_ | None
    currency: Annotated[str, Field(min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")] | None
    state: Literal["KNOWN", "UNKNOWN"]


class ModelProfile(Strict):
    id: UUID
    name: Name
    version_no: Annotated[int, Field(ge=1)]
    fingerprint: Hex64
    author: UUID
    lifecycle: Lifecycle
    provider: Annotated[str, Field(min_length=1, max_length=64)]
    model_id: Annotated[str, Field(min_length=1, max_length=200)]
    capabilities: ModelCapabilities
    region: Annotated[str, Field(max_length=64)] | None
    context_limit_tokens: Annotated[int, Field(ge=1)]
    max_output_tokens: Annotated[int, Field(ge=1)]
    temperature: Decimal_ | None
    tokenizer_strategy: Annotated[str, Field(min_length=1, max_length=64)]
    cost: ModelCost
    allowed_destination_class: Classification
    fallback_profile_id: UUID | None
    secret_ref: SecretRef
    created_at: datetime


class ModelProfileCreate(Strict):
    name: Name
    provider: Annotated[str, Field(min_length=1, max_length=64)]
    model_id: Annotated[str, Field(min_length=1, max_length=200)]
    capabilities: ModelCapabilities
    region: Annotated[str, Field(max_length=64)] | SkipJsonSchema[None] = None
    context_limit_tokens: Annotated[int, Field(ge=1)]
    max_output_tokens: Annotated[int, Field(ge=1)]
    temperature: Decimal_ | SkipJsonSchema[None] = None
    tokenizer_strategy: Annotated[str, Field(min_length=1, max_length=64)]
    cost: ModelCost | SkipJsonSchema[None] = None
    allowed_destination_class: Classification
    fallback_profile_id: UUID | SkipJsonSchema[None] = None
    secret_ref: SecretRef
    base_version_no: Annotated[int, Field(ge=1)] | SkipJsonSchema[None] = None


class PromptVersion(Strict):
    id: UUID
    name: Name
    version_no: Annotated[int, Field(ge=1)]
    fingerprint: Hex64
    author: UUID
    lifecycle: Lifecycle
    template_ref: UUID
    variables_schema: JsonDocument
    created_at: datetime


class PromptVersionCreate(Strict):
    name: Name
    template_ref: UUID
    variables_schema: JsonDocument
    base_version_no: Annotated[int, Field(ge=1)] | SkipJsonSchema[None] = None
