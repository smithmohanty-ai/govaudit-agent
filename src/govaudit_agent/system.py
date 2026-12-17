"""The system record: what an agent is, who owns it, and which versions run."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .hashing import file_digest

RiskTier = Literal["low", "medium", "high"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Owner(_Strict):
    name: str = Field(min_length=1)
    role: str = Field(min_length=1)


class ModelVersion(_Strict):
    provider: str = Field(min_length=1)
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)


class PromptVersion(_Strict):
    id: str = Field(min_length=1)
    version: str = Field(min_length=1)


class ToolVersion(_Strict):
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    side_effect: bool = False


class EvalVersion(_Strict):
    suite: str = Field(min_length=1)
    version: str = Field(min_length=1)


class Versions(_Strict):
    model: ModelVersion
    prompt: PromptVersion
    tools: list[ToolVersion] = Field(min_length=1)
    eval: EvalVersion


class ApprovalPolicy(_Strict):
    gated_tools: list[str] = Field(min_length=1)
    approver_roles: list[str] = Field(min_length=1)
    max_age_minutes: int = Field(gt=0)


class SystemRecord(_Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str = Field(min_length=1)
    purpose: str = Field(min_length=10)
    owner: Owner
    risk_tier: RiskTier
    versions: Versions
    tool_allowlist: list[str]
    approval_policy: ApprovalPolicy | None = None

    @field_validator("tool_allowlist")
    @classmethod
    def _unique(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("tool_allowlist has duplicates")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> SystemRecord:
        declared = {t.name for t in self.versions.tools}
        unknown = set(self.tool_allowlist) - declared
        if unknown:
            raise ValueError(f"allowlisted tools without a version: {sorted(unknown)}")
        side_effects = {t.name for t in self.versions.tools if t.side_effect}
        if side_effects and self.risk_tier == "high" and self.approval_policy is None:
            raise ValueError("high-risk system with side-effect tools needs an approval_policy")
        if self.approval_policy:
            not_allowed = set(self.approval_policy.gated_tools) - set(self.tool_allowlist)
            if not_allowed:
                raise ValueError(f"gated tools not on the allowlist: {sorted(not_allowed)}")
        return self


class LoadedSystem(BaseModel):
    model_config = ConfigDict(frozen=True)

    record: SystemRecord
    path: str
    digest: str


def load_system(path: Path) -> LoadedSystem:
    """Load and validate a system record. The digest covers the file's exact bytes."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a mapping at the top level")
    record = SystemRecord.model_validate(raw)
    return LoadedSystem(record=record, path=str(path), digest=file_digest(path))
