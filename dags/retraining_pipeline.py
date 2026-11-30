from datetime import timedelta
from pathlib import Path

from airflow.sdk import DAG, get_current_context, task

from src.orchestration.retraining import (
    read_roc_auc,
    run_module,
    should_retrain,
    validate_candidate,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MONITORING_SUMMARY = PROJECT_ROOT / "reports" / "monitoring" / "monitoring_summary.json"
BASELINE_METRICS = PROJECT_ROOT / "models" / "neural_network" / "baseline_metrics.csv"


with DAG(
    dag_id="credit_scoring_retraining",
    description="Регулярное и drift-triggered переобучение credit scoring модели",
    schedule="0 2 * * 1",
    catchup=False,
    max_active_runs=1,
    default_args={
        "owner": "mlops",
        "retries": 1,
        "retry_delay": timedelta(minutes=5),
    },
    tags=["credit-scoring", "retraining"],
) as dag:

    @task.branch
    def choose_path():
        context = get_current_context()
        dag_run = context["dag_run"]
        if should_retrain(
            dag_run.run_type,
            dag_run.conf,
            MONITORING_SUMMARY,
        ):
            return "capture_baseline"
        return "skip_retraining"

    @task
    def capture_baseline():
        return read_roc_auc(BASELINE_METRICS)

    @task
    def prepare_data():
        run_module(PROJECT_ROOT, "src.data.make_dataset")

    @task
    def prepare_features():
        run_module(PROJECT_ROOT, "src.models.neural_network.prepare_data")

    @task
    def train_model():
        run_module(PROJECT_ROOT, "src.models.neural_network.train_nn")

    @task
    def evaluate_model():
        run_module(PROJECT_ROOT, "src.models.neural_network.evaluate")

    @task
    def quality_gate(baseline_auc):
        candidate_auc = read_roc_auc(BASELINE_METRICS)
        return validate_candidate(baseline_auc, candidate_auc)

    @task
    def export_onnx():
        run_module(PROJECT_ROOT, "src.models.neural_network.convert_onnx")

    @task
    def validate_onnx():
        run_module(PROJECT_ROOT, "src.models.neural_network.validate_onnx")

    @task
    def quantize_model():
        run_module(PROJECT_ROOT, "src.models.neural_network.quantize")

    @task
    def skip_retraining():
        print("Retraining skipped: no schedule, force flag, or drift alert")

    decision = choose_path()
    baseline = capture_baseline()
    prepared = prepare_data()
    features = prepare_features()
    trained = train_model()
    evaluated = evaluate_model()
    accepted = quality_gate(baseline)
    exported = export_onnx()
    validated = validate_onnx()
    quantized = quantize_model()
    skipped = skip_retraining()

    decision >> [baseline, skipped]
    baseline >> prepared >> features >> trained >> evaluated
    evaluated >> accepted >> exported >> validated >> quantized
