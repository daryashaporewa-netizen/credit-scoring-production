import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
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


def candidate_directory(project_root, run_id):
    """Возвращает изолированный каталог артефактов конкретного запуска."""

    safe_run_id = "".join(
        character if character.isalnum() or character in "-_" else "_"
        for character in str(run_id)
    )
    path = Path(project_root) / "models" / "candidates" / safe_run_id
    path.mkdir(parents=True, exist_ok=False)
    return path


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def promote_candidate(candidate_dir, champion_dir, run_id, metrics):
    """Продвигает проверенного кандидата; manifest записывается последним."""

    candidate_dir = Path(candidate_dir)
    champion_dir = Path(champion_dir)
    required = [
        "best_model.pth",
        "preprocessor.joblib",
        "model.onnx",
        "model_int8.onnx",
        "baseline_metrics.csv",
    ]
    missing = [name for name in required if not (candidate_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Не найдены артефакты кандидата: {missing}")

    champion_dir.mkdir(parents=True, exist_ok=True)
    checksums = {}
    for name in required:
        source = candidate_dir / name
        temporary = champion_dir / f".{name}.tmp"
        shutil.copy2(source, temporary)
        checksums[name] = _sha256(temporary)
        os.replace(temporary, champion_dir / name)

    manifest = {
        "run_id": str(run_id),
        "promoted_at": datetime.now(timezone.utc).isoformat(),
        "metrics": metrics,
        "sha256": checksums,
    }
    temporary_manifest = champion_dir / ".model_manifest.json.tmp"
    temporary_manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporary_manifest, champion_dir / "model_manifest.json")
    return manifest


def run_module(project_root, module, model_dir=None):
    """Запускает существующий модуль pipeline из корня проекта."""

    environment = os.environ.copy()
    if model_dir is not None:
        environment["CREDIT_SCORING_MODEL_DIR"] = str(Path(model_dir).resolve())

    subprocess.run(
        [sys.executable, "-m", module],
        cwd=Path(project_root),
        env=environment,
        check=True,
    )
