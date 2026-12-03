"""DTOs of the feedback routes (API-080..082, DATA-T51)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import Strict

FeedbackKind = Literal["PLAN", "INCORRECT_RESULT", "FAILURE", "OTHER"]
Text = Annotated[str, Field(min_length=1, max_length=4000)]


class FeedbackCreate(Strict):
    run_id: UUID | SkipJsonSchema[None] = None
    action_id: UUID | SkipJsonSchema[None] = None
    kind: FeedbackKind
    annotation: Text


class FeedbackReview(Strict):
    decision: Literal["ACCEPT", "REJECT"]
    sanitized_annotation: Text | SkipJsonSchema[None] = None
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


class Feedback(Strict):
    id: UUID
    run_id: UUID | None
    action_id: UUID | None
    kind: FeedbackKind
    annotation: Text
    sanitized: bool
    review_state: Literal["PENDING", "ACCEPTED", "REJECTED"]
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    submitted_by: UUID
    created_at: datetime
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]
