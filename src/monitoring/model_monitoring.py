import argparse
import json
from math import erfc, sqrt
from pathlib import Path

import joblib
import numpy as np
import onnxruntime as ort
import pandas as pd
from evidently import DataDefinition, Dataset, Report
from evidently.core.datasets import BinaryClassification
from evidently.presets import ClassificationPreset, DataDriftPreset
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from sklearn.metrics import roc_auc_score

from src.features.build_features import build_features

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = PROJECT_ROOT / "models" / "neural_network"
TARGET_COLUMN = "default.payment.next.month"
PREDICTION_COLUMN = "prediction"
PROBABILITY_COLUMN = "probability"
MAX_ROC_AUC_DROP = 0.05


def predict_probabilities(data, preprocessor_path, model_path):
    """Возвращает вероятности дефолта для набора входных данных."""

    preprocessor = joblib.load(preprocessor_path)
    session = ort.InferenceSession(
        str(model_path),
        providers=["CPUExecutionProvider"],
    )
    features = build_features(data.copy())
    transformed = preprocessor.transform(features).astype(np.float32)
    logits = session.run(None, {"input": transformed})[0].reshape(-1)
    return 1 / (1 + np.exp(-logits))


def add_predictions(data, probabilities, threshold=0.5):
    """Добавляет вероятности и бинарные решения модели."""

    result = data.copy()
    result[PROBABILITY_COLUMN] = probabilities
    result[PREDICTION_COLUMN] = (probabilities >= threshold).astype(int)
    return result


def classification_metrics(data):
    """Вычисляет метрики качества на данных с известным target."""

    target = data[TARGET_COLUMN]
    prediction = data[PREDICTION_COLUMN]
    probability = data[PROBABILITY_COLUMN]
    return {
        "roc_auc": float(roc_auc_score(target, probability)),
        "accuracy": float(accuracy_score(target, prediction)),
        "precision": float(precision_score(target, prediction, zero_division=0)),
        "recall": float(recall_score(target, prediction, zero_division=0)),
        "f1": float(f1_score(target, prediction, zero_division=0)),
    }


def performance_decay(reference_metrics, current_metrics, max_drop=MAX_ROC_AUC_DROP):
    """Определяет деградацию качества по снижению ROC-AUC."""

    drop = reference_metrics["roc_auc"] - current_metrics["roc_auc"]
    return {
        "roc_auc_drop": float(drop),
        "threshold": max_drop,
        "alert": bool(drop > max_drop),
    }


def _two_proportion_p_value(success_a, total_a, success_b, total_b):
    if total_a == 0 or total_b == 0:
        return 1.0

    rate_a = success_a / total_a
    rate_b = success_b / total_b
    pooled = (success_a + success_b) / (total_a + total_b)
    standard_error = sqrt(pooled * (1 - pooled) * (1 / total_a + 1 / total_b))
    if standard_error == 0:
        return 1.0

    z_score = abs(rate_b - rate_a) / standard_error
    return float(erfc(z_score / sqrt(2)))


def run_ab_test(data, control_threshold=0.5, candidate_threshold=0.45, seed=42):
    """Детерминированно делит наблюдения 50/50 между двумя вариантами."""

    positions = np.random.default_rng(seed).permutation(len(data))
    control_positions = positions[: len(data) // 2]
    control_mask = np.zeros(len(data), dtype=bool)
    control_mask[control_positions] = True
    candidate_mask = ~control_mask
    target = data[TARGET_COLUMN].to_numpy()
    probability = data[PROBABILITY_COLUMN].to_numpy()

    control_predictions = probability[control_mask] >= control_threshold
    candidate_predictions = probability[candidate_mask] >= candidate_threshold
    control_correct = int(np.sum(control_predictions == target[control_mask]))
    candidate_correct = int(np.sum(candidate_predictions == target[candidate_mask]))
    control_total = int(np.sum(control_mask))
    candidate_total = int(np.sum(candidate_mask))
    control_accuracy = control_correct / control_total if control_total else 0.0
    candidate_accuracy = candidate_correct / candidate_total if candidate_total else 0.0
    p_value = _two_proportion_p_value(
        control_correct,
        control_total,
        candidate_correct,
        candidate_total,
    )

    winner = "inconclusive"
    if p_value < 0.05:
        winner = "candidate" if candidate_accuracy > control_accuracy else "control"

    return {
        "control": {
            "threshold": control_threshold,
            "observations": control_total,
            "accuracy": control_accuracy,
        },
        "candidate": {
            "threshold": candidate_threshold,
            "observations": candidate_total,
            "accuracy": candidate_accuracy,
        },
        "accuracy_lift": candidate_accuracy - control_accuracy,
        "p_value": p_value,
        "winner": winner,
    }


def create_evidently_report(reference, current, feature_columns, output_dir):
    """Создаёт Evidently-отчёт по drift данных и качеству классификации."""

    categorical = [
        column
        for column in ["SEX", "EDUCATION", "MARRIAGE"]
        if column in feature_columns
    ]
    numerical = [column for column in feature_columns if column not in categorical]
    definition = DataDefinition(
        numerical_columns=numerical,
        categorical_columns=categorical,
        classification=[
            BinaryClassification(
                target=TARGET_COLUMN,
                prediction_labels=PREDICTION_COLUMN,
                prediction_probas=PROBABILITY_COLUMN,
                pos_label=1,
            )
        ],
    )
    reference_dataset = Dataset.from_pandas(reference, definition)
    current_dataset = Dataset.from_pandas(current, definition)
    snapshot = Report(
        [
            DataDriftPreset(columns=feature_columns, drift_share=0.5),
            ClassificationPreset(),
        ],
        include_tests=True,
    ).run(current_dataset, reference_dataset)

    output_dir.mkdir(parents=True, exist_ok=True)
    snapshot.save_html(str(output_dir / "model_monitoring.html"))
    snapshot.save_json(str(output_dir / "model_monitoring.json"))
    tests = [
        {
            "name": test.name,
            "status": test.status.value,
            "description": test.description,
        }
        for test in snapshot.tests_results
    ]
    return tests


def monitor(reference_path, current_path, output_dir, preprocessor_path, model_path):
    """Запускает полный мониторинг данных и модели."""

    reference = pd.read_csv(reference_path)
    current = pd.read_csv(current_path)
    if TARGET_COLUMN not in reference or TARGET_COLUMN not in current:
        raise ValueError(
            f"Для concept drift и качества необходим столбец {TARGET_COLUMN}"
        )

    feature_columns = [
        column
        for column in reference.columns
        if column != TARGET_COLUMN and column in current.columns
    ]
    reference_probabilities = predict_probabilities(
        reference[feature_columns], preprocessor_path, model_path
    )
    current_probabilities = predict_probabilities(
        current[feature_columns], preprocessor_path, model_path
    )
    reference = add_predictions(reference, reference_probabilities)
    current = add_predictions(current, current_probabilities)

    reference_metrics = classification_metrics(reference)
    current_metrics = classification_metrics(current)
    decay = performance_decay(reference_metrics, current_metrics)
    ab_result = run_ab_test(current)
    evidently_tests = create_evidently_report(
        reference,
        current,
        feature_columns,
        output_dir,
    )
    drift_failed = any(
        test["status"] == "FAIL" and test["name"].startswith("Share of Drifted Columns")
        for test in evidently_tests
    )
    summary = {
        "data_drift_alert": drift_failed,
        "concept_drift_alert": decay["alert"],
        "reference_metrics": reference_metrics,
        "current_metrics": current_metrics,
        "performance_decay": decay,
        "ab_test": ab_result,
        "evidently_tests": evidently_tests,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "monitoring_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


def parse_args():
    parser = argparse.ArgumentParser(description="Мониторинг данных и модели")
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("reports/monitoring"))
    parser.add_argument(
        "--preprocessor",
        type=Path,
        default=MODEL_DIR / "preprocessor.joblib",
    )
    parser.add_argument("--model", type=Path, default=MODEL_DIR / "model.onnx")
    return parser.parse_args()


def main():
    args = parse_args()
    summary = monitor(
        args.reference,
        args.current,
        args.output_dir,
        args.preprocessor,
        args.model,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
