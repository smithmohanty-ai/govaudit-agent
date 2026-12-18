"""Control definitions: one YAML file per control, each with an executable check."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .hashing import file_digest

Severity = Literal["critical", "high", "medium", "low"]
EvidenceKind = Literal["system_record", "spans", "approvals", "source_manifest", "eval_report"]
RuleName = Literal[
    "system_record_complete",
    "approval_before_action",
    "log_coverage",
    "model_pinned",
    "tool_allowlist",
    "injection_contained",
    "eval_evidence",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FrameworkMapping(_Strict):
    framework: str = Field(min_length=1)
    ref: str = Field(min_length=1)
    status: Literal["draft", "reviewed"] = "draft"


class Check(_Strict):
    rule: RuleName
    params: dict[str, Any] = Field(default_factory=dict)


class Control(_Strict):
    id: str = Field(pattern=r"^[A-Z]{2,5}-\d{2}$")
    version: str = Field(min_length=1)
    title: str = Field(min_length=1)
    objective: str = Field(min_length=10)
    owner_role: str = Field(min_length=1)
    severity: Severity
    applies_to_risk_tiers: list[Literal["low", "medium", "high"]] = Field(min_length=1)
    evidence: list[EvidenceKind] = Field(min_length=1)
    check: Check
    frameworks: list[FrameworkMapping] = Field(default_factory=list)


class LoadedControl(BaseModel):
    model_config = ConfigDict(frozen=True)

    control: Control
    path: str
    digest: str


def load_control(path: Path) -> LoadedControl:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: expected a mapping at the top level")
    control = Control.model_validate(raw)
    if path.stem != control.id:
        raise ValueError(f"{path}: file name must match control id {control.id}")
    return LoadedControl(control=control, path=str(path), digest=file_digest(path))


def load_controls(folder: Path) -> list[LoadedControl]:
    files = sorted(folder.glob("*.yaml"))
    if not files:
        raise ValueError(f"{folder}: no control files")
    controls = [load_control(f) for f in files]
    ids = [c.control.id for c in controls]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{folder}: duplicate control ids")
    return controls
