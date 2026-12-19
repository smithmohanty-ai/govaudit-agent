"""Approved exceptions: a known gap accepted for a stated time by a named role.

An exception never hides a finding. It changes a matching gap to EXCEPTED until it
expires, and the finding keeps its original status and the exception in its evidence.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ControlException(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^EX-\d{3}$")
    control: str = Field(pattern=r"^[A-Z]{2,5}-\d{2}$")
    subject: str = Field(min_length=1, description='a run id, a system id, or "*"')
    reason: str = Field(min_length=10)
    approved_by: str = Field(min_length=1, description="the approving role, not a person")
    expires: datetime

    @field_validator("expires")
    @classmethod
    def _aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("expires needs a time zone, for example 2027-01-31T00:00:00Z")
        return v


def load_exceptions(path: Path | None) -> list[ControlException]:
    if path is None:
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    items = raw.get("exceptions", []) if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise ValueError(f"{path}: expected 'exceptions:' with a list")
    found = [ControlException.model_validate(i) for i in items]
    ids = [e.id for e in found]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: duplicate exception ids")
    return found
