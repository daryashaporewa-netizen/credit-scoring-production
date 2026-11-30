import json
import subprocess
import sys
from pathlib import Path

MAX_ROC_AUC_DROP = 0.02


def drift_detected(summary_path):
    """Проверяет сигналы data drift и concept drift из раздела 6."""

    summary_path = Path(summary_path)
    if not summary_path.exists():
        return False

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    return bool(
        summary.get("data_drift_alert")
        or summary.get("concept_drift_alert")
        or summary.get("performance_decay", {}).get("alert")
    )


def should_retrain(run_type, run_config, summary_path):
    """Разрешает регулярный, принудительный или вызванный drift запуск."""

    run_config = run_config or {}
    if str(run_type).lower() == "scheduled":
        return True
    if run_config.get("force_retrain") is True:
        return True
    if run_config.get("trigger") in {"data_drift", "concept_drift", "drift"}:
        return True
    return drift_detected(summary_path)


def read_roc_auc(metrics_path):
    """Читает ROC-AUC кандидата или текущей модели."""

    metrics_path = Path(metrics_path)
    if not metrics_path.exists():
        raise FileNotFoundError(f"Файл метрик не найден: {metrics_path}")

    if metrics_path.suffix == ".csv":
        import pandas as pd

        metrics = pd.read_csv(metrics_path)
        return float(metrics.iloc[0]["roc_auc"])

    metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
    return float(metrics["roc_auc"])


def validate_candidate(baseline_auc, candidate_auc, max_drop=MAX_ROC_AUC_DROP):
    """Не допускает кандидата со значимым падением качества."""

    if candidate_auc < baseline_auc - max_drop:
        raise ValueError(
            "Candidate model rejected: "
            f"ROC-AUC {candidate_auc:.4f} is below allowed "
            f"{baseline_auc - max_drop:.4f}"
        )
    return {
        "baseline_roc_auc": baseline_auc,
        "candidate_roc_auc": candidate_auc,
        "accepted": True,
    }


def run_module(project_root, module):
    """Запускает существующий модуль pipeline из корня проекта."""

    subprocess.run(
        [sys.executable, "-m", module],
        cwd=Path(project_root),
        check=True,
    )
