from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from govaudit_agent.cli import main
from govaudit_agent.controls import Control, load_control, load_controls

CONTROLS = Path(__file__).parent.parent / "controls"


def test_seven_controls_validate():
    loaded = load_controls(CONTROLS)
    assert [c.control.id for c in loaded] == [
        "GOV-01",
        "GOV-02",
        "HITL-01",
        "LOG-01",
        "REL-01",
        "SEC-01",
        "SEC-02",
    ]
    for c in loaded:
        assert c.control.frameworks, c.control.id
        assert all(m.status == "draft" for m in c.control.frameworks)


def test_unknown_rule_rejected():
    raw = yaml.safe_load((CONTROLS / "GOV-01.yaml").read_text())
    raw["check"]["rule"] = "looks_fine"
    with pytest.raises(ValidationError):
        Control.model_validate(raw)


def test_bad_id_rejected():
    raw = yaml.safe_load((CONTROLS / "GOV-01.yaml").read_text())
    raw["id"] = "gov-1"
    with pytest.raises(ValidationError):
        Control.model_validate(raw)


def test_file_name_must_match_id(tmp_path):
    src = (CONTROLS / "GOV-01.yaml").read_text()
    (tmp_path / "GOV-02.yaml").write_text(src)
    with pytest.raises(ValueError, match="must match"):
        load_control(tmp_path / "GOV-02.yaml")


def test_cli_validate_with_controls(capsys):
    system = CONTROLS.parent / "examples" / "refund-agent" / "system.yaml"
    assert main(["validate", str(system), "--controls", str(CONTROLS)]) == 0
    out = capsys.readouterr().out
    assert "OK control HITL-01" in out
