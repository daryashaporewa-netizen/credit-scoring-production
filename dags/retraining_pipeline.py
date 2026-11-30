from datetime import timedelta
from pathlib import Path

from airflow.sdk import DAG, get_current_context, task

from src.orchestration.retraining import (
    candidate_directory,
    promote_candidate,
    read_roc_auc,
    run_module,
    should_retrain,
    validate_candidate,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MONITORING_SUMMARY = PROJECT_ROOT / "reports" / "monitoring" / "monitoring_summary.json"
BASELINE_METRICS = PROJECT_ROOT / "models" / "neural_network" / "baseline_metrics.csv"
CHAMPION_DIR = PROJECT_ROOT / "models" / "neural_network"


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
    def create_candidate_directory():
        run_id = get_current_context()["run_id"]
        return str(candidate_directory(PROJECT_ROOT, run_id))

    @task
    def prepare_data():
        run_module(PROJECT_ROOT, "src.data.make_dataset")

    @task
    def prepare_features(candidate_dir):
        run_module(
            PROJECT_ROOT,
            "src.models.neural_network.prepare_data",
            candidate_dir,
        )

    @task
    def train_model(candidate_dir):
        run_module(PROJECT_ROOT, "src.models.neural_network.train_nn", candidate_dir)

    @task
    def evaluate_model(candidate_dir):
        run_module(PROJECT_ROOT, "src.models.neural_network.evaluate", candidate_dir)

    @task
    def quality_gate(baseline_auc, candidate_dir):
        candidate_auc = read_roc_auc(Path(candidate_dir) / "baseline_metrics.csv")
        return validate_candidate(baseline_auc, candidate_auc)

    @task
    def export_onnx(candidate_dir):
        run_module(
            PROJECT_ROOT, "src.models.neural_network.convert_onnx", candidate_dir
        )

    @task
    def validate_onnx(candidate_dir):
        run_module(
            PROJECT_ROOT, "src.models.neural_network.validate_onnx", candidate_dir
        )

    @task
    def quantize_model(candidate_dir):
        run_module(PROJECT_ROOT, "src.models.neural_network.quantize", candidate_dir)

    @task
    def promote_model(candidate_dir, quality_result):
        run_id = get_current_context()["run_id"]
        return promote_candidate(
            candidate_dir,
            CHAMPION_DIR,
            run_id,
            quality_result,
        )

    @task
    def skip_retraining():
        print("Retraining skipped: no schedule, force flag, or drift alert")

    decision = choose_path()
    baseline = capture_baseline()
    candidate = create_candidate_directory()
    prepared = prepare_data()
    features = prepare_features(candidate)
    trained = train_model(candidate)
    evaluated = evaluate_model(candidate)
    accepted = quality_gate(baseline, candidate)
    exported = export_onnx(candidate)
    validated = validate_onnx(candidate)
    quantized = quantize_model(candidate)
    promoted = promote_model(candidate, accepted)
    skipped = skip_retraining()

    decision >> [baseline, skipped]
    baseline >> candidate >> prepared >> features >> trained >> evaluated
    evaluated >> accepted >> exported >> validated >> quantized
    quantized >> promoted
