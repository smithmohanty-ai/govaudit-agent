from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from govaudit_agent.cli import main
from govaudit_agent.hashing import file_digest
from govaudit_agent.system import SystemRecord, load_system

EXAMPLE = Path(__file__).parent.parent / "examples" / "refund-agent" / "system.yaml"


def _raw() -> dict:
    return yaml.safe_load(EXAMPLE.read_text())


def test_example_validates_and_digest_covers_bytes():
    loaded = load_system(EXAMPLE)
    assert loaded.record.risk_tier == "high"
    assert loaded.digest == file_digest(EXAMPLE)
    assert len(loaded.digest) == 64


def test_unknown_field_rejected():
    raw = _raw() | {"notes": "free text"}
    with pytest.raises(ValidationError):
        SystemRecord.model_validate(raw)


def test_missing_owner_rejected():
    raw = _raw()
    del raw["owner"]
    with pytest.raises(ValidationError):
        SystemRecord.model_validate(raw)


def test_allowlisted_tool_needs_a_version():
    raw = _raw()
    raw["tool_allowlist"].append("delete_customer")
    with pytest.raises(ValidationError, match="without a version"):
        SystemRecord.model_validate(raw)


def test_high_risk_side_effect_needs_approval_policy():
    raw = _raw()
    del raw["approval_policy"]
    with pytest.raises(ValidationError, match="approval_policy"):
        SystemRecord.model_validate(raw)


def test_cli_validate(capsys):
    assert main(["validate", str(EXAMPLE)]) == 0
    assert "OK system fernhill-refund-agent" in capsys.readouterr().out


def test_cli_validate_rejects_bad_file(tmp_path, capsys):
    bad = tmp_path / "system.yaml"
    bad.write_text("id: Not Valid\n")
    assert main(["validate", str(bad)]) == 1
