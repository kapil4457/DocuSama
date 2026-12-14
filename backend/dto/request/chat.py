"""Chat request DTOs."""

import uuid
from pydantic import BaseModel, Field

# A turn may restrict retrieval to an explicit document list; the cap keeps
# the scope-validation IN query and the request body bounded (audit §5A:
# request collections must be capped at the DTO boundary).
MAX_DOCUMENT_IDS = 50


class CreateConversationRequest(BaseModel):
    workspaceId: uuid.UUID | None = Field(
        None, description="Workspace scope for retrieval; null = organization-global chat"
    )
    title: str = Field("New conversation", max_length=300)


class SendMessageRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000, description="The user's question")
    documentIds: list[uuid.UUID] | None = Field(
        None,
        max_length=MAX_DOCUMENT_IDS,
        description=(
            "Optional restriction to specific documents (must be within scope; "
            f"at most {MAX_DOCUMENT_IDS})"
        ),
    )
