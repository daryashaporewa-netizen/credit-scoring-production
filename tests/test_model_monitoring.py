import numpy as np
import pandas as pd

from src.monitoring.model_monitoring import (
    PREDICTION_COLUMN,
    PROBABILITY_COLUMN,
    TARGET_COLUMN,
    add_predictions,
    classification_metrics,
    create_evidently_report,
    performance_decay,
    run_ab_test,
)


def monitoring_data(size=200):
    probability = np.linspace(0.01, 0.99, size)
    target = (probability >= 0.5).astype(int)
    return add_predictions(
        pd.DataFrame({TARGET_COLUMN: target}),
        probability,
    )


def test_predictions_and_quality_metrics():
    data = monitoring_data()

    assert PREDICTION_COLUMN in data
    assert PROBABILITY_COLUMN in data
    assert classification_metrics(data)["roc_auc"] == 1.0


def test_performance_decay_alert():
    result = performance_decay(
        {"roc_auc": 0.80},
        {"roc_auc": 0.70},
    )

    assert result["alert"] is True
    assert round(result["roc_auc_drop"], 2) == 0.10


def test_ab_test_splits_all_observations():
    result = run_ab_test(monitoring_data())

    observations = (
        result["control"]["observations"] + result["candidate"]["observations"]
    )
    assert observations == 200
    assert 0 <= result["p_value"] <= 1


def test_evidently_report_is_created(tmp_path):
    reference = monitoring_data()
    reference["LIMIT_BAL"] = np.linspace(10000, 100000, len(reference))
    current = reference.copy()

    tests = create_evidently_report(
        reference,
        current,
        ["LIMIT_BAL"],
        tmp_path,
    )

    assert tests
    assert (tmp_path / "model_monitoring.html").exists()
    assert (tmp_path / "model_monitoring.json").exists()
