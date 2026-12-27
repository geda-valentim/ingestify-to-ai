"""Request and response bodies of /api-keys."""

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from shared.schemas import ProjectRef, _tier_as_sent

API_KEY_SCOPE_DESCRIPTION = (
    "What the key may do. Omitted or null: everything its owner can. `transcription`: create "
    "transcriptions and read the account's transcription jobs, nothing else; audio sent through "
    "`POST /upload` or `POST /convert` before 1.25.0 may answer 404. It cannot be changed later."
)

API_KEY_SERVICE_TIER_DESCRIPTION = (
    "Nível de serviço dos pedidos feitos com esta key que mandam `service_tier=auto` (ou nada): "
    "`standard`, `priority` ou `flex`; null = `standard`. Gravar `priority` exige a permissão "
    "`engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`), conferida de novo a cada uso. "
    "Valor fora da lista: 422 `SERVICE_TIER_INVALID`."
)


API_KEY_SCOPE_ANSWER = (
    "null: the key can do everything its owner can. `unknown`: its scope could not be read, and the key is refused."
)


class APIKeyCreate(BaseModel):
    """Schema for creating API key"""
    name: str = Field(..., min_length=1, max_length=100, example="Production Server")
    expires_in_days: Optional[int] = Field(None, ge=1, le=365, example=30)
    project: Optional[str] = Field(
        None, description="Projeto vinculado, por nome (criado se não existir). Exclusivo com project_id."
    )
    project_id: Optional[str] = Field(None, description="Projeto vinculado, por ID. Exclusivo com project.")
    default_service_tier: Optional[str] = Field(None, description=API_KEY_SERVICE_TIER_DESCRIPTION)
    scope: Optional[Literal["transcription"]] = Field(None, description=API_KEY_SCOPE_DESCRIPTION)

    @model_validator(mode="before")
    @classmethod
    def _scope_is_not_misspelt(cls, data):
        """Any other unknown field is ignored, but this one would answer with a full key"""
        if isinstance(data, dict) and any(str(k).lower() in ("scope", "scopes") and k != "scope" for k in data):
            raise ValueError("the field is called `scope`")
        return data

    _default_service_tier_as_sent = field_validator("default_service_tier", mode="before")(_tier_as_sent)


class APIKeyProjectUpdate(BaseModel):
    """
    PATCH /api-keys/{key_id}: bind the key to a project (or unbind it with null),
    and/or set its default service tier (null clears it). A field left out is not
    changed; at least one of them must be sent.
    """
    project_id: Optional[str] = Field(
        None, description="Projeto para onde vão os uploads desta key que não dizem o projeto; null desvincula. "
                          "Omitido: o vínculo não muda."
    )
    default_service_tier: Optional[str] = Field(
        None, description=API_KEY_SERVICE_TIER_DESCRIPTION + " Omitido: o padrão não muda."
    )

    _default_service_tier_as_sent = field_validator("default_service_tier", mode="before")(_tier_as_sent)

    @model_validator(mode="before")
    @classmethod
    def _scope_is_fixed(cls, data):
        if isinstance(data, dict) and "scope" in data:
            raise ValueError("scope cannot be changed: create another key")
        return data

    @model_validator(mode="after")
    def _something_to_change(self):
        if not self.model_fields_set & {"project_id", "default_service_tier"}:
            raise ValueError("envie project_id e/ou default_service_tier")
        return self


class APIKeyResponse(BaseModel):
    """Schema for API key response (after creation)"""
    id: UUID
    name: str
    api_key: str  # Only returned once during creation
    expires_at: Optional[datetime] = None
    created_at: datetime
    project: Optional[ProjectRef] = None
    default_service_tier: Optional[str] = None
    scope: Optional[str] = Field(None, description="null: the key can do everything its owner can")

    class Config:
        from_attributes = True


class APIKeyInfo(BaseModel):
    """Schema for listing API keys (without the actual key)"""
    id: UUID
    name: str
    last_used_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    is_active: bool
    created_at: datetime
    project: Optional[ProjectRef] = None
    default_service_tier: Optional[str] = None
    scope: Optional[str] = Field(None, description=API_KEY_SCOPE_ANSWER)

    class Config:
        from_attributes = True


class CurrentAPIKey(BaseModel):
    """GET /api-keys/current: the key that made the request, without its secret"""
    id: UUID
    name: Optional[str] = None
    scope: Optional[str] = Field(None, description="null: the key can do everything its owner can")
    project: Optional[ProjectRef] = None
    expires_at: Optional[datetime] = None
