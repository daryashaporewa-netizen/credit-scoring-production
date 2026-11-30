import json

import pytest

from src.orchestration.retraining import (
    drift_detected,
    should_retrain,
    validate_candidate,
)


def test_scheduled_run_always_retrains(tmp_path):
    assert should_retrain("scheduled", {}, tmp_path / "missing.json") is True


def test_drift_alert_triggers_retraining(tmp_path):
    summary = tmp_path / "summary.json"
    summary.write_text(
        json.dumps({"data_drift_alert": True}),
        encoding="utf-8",
    )

    assert drift_detected(summary) is True
    assert should_retrain("manual", {}, summary) is True


def test_manual_run_without_signal_is_skipped(tmp_path):
    assert should_retrain("manual", {}, tmp_path / "missing.json") is False


def test_quality_gate_accepts_candidate():
    result = validate_candidate(0.78, 0.77)

    assert result["accepted"] is True


def test_quality_gate_rejects_degraded_candidate():
    with pytest.raises(ValueError, match="Candidate model rejected"):
        validate_candidate(0.78, 0.74)
