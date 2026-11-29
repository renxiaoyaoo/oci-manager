from __future__ import annotations

from pydantic import BaseModel, Field


class AccountImport(BaseModel):
    profile_name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str | None = Field(default=None, min_length=1, max_length=128)


class AccountUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    enabled: bool | None = None
    is_default: bool | None = None


class ScanRequest(BaseModel):
    account_ids: list[str] | None = None


class PreviewRequest(BaseModel):
    difference_ids: list[str] = Field(min_length=1, max_length=100)


class SyncRequest(BaseModel):
    preview_id: str

