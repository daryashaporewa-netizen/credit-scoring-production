import json

import pytest

from src.orchestration.retraining import (
    candidate_directory,
    drift_detected,
    promote_candidate,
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


def test_candidate_directory_is_isolated(tmp_path):
    path = candidate_directory(tmp_path, "scheduled__2026-11-30T02:00:00+00:00")

    assert path.is_dir()
    assert path.parent.name == "candidates"
    assert ":" not in path.name


def test_promote_candidate_writes_artifacts_and_manifest(tmp_path):
    candidate = tmp_path / "candidate"
    champion = tmp_path / "champion"
    candidate.mkdir()
    for name in [
        "best_model.pth",
        "preprocessor.joblib",
        "model.onnx",
        "model_int8.onnx",
        "baseline_metrics.csv",
    ]:
        (candidate / name).write_bytes(name.encode())

    manifest = promote_candidate(
        candidate,
        champion,
        "test-run",
        {"candidate_roc_auc": 0.78, "accepted": True},
    )

    assert manifest["run_id"] == "test-run"
    assert set(manifest["sha256"]) == {
        "best_model.pth",
        "preprocessor.joblib",
        "model.onnx",
        "model_int8.onnx",
        "baseline_metrics.csv",
    }
    assert (champion / "model_manifest.json").is_file()
