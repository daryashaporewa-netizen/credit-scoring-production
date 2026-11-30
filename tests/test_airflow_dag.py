from dags.retraining_pipeline import dag


def test_retraining_dag_structure():
    assert dag.dag_id == "credit_scoring_retraining"
    assert str(dag.schedule) == "0 2 * * 1"
    assert set(dag.task_dict) == {
        "choose_path",
        "capture_baseline",
        "create_candidate_directory",
        "prepare_data",
        "prepare_features",
        "train_model",
        "evaluate_model",
        "quality_gate",
        "export_onnx",
        "validate_onnx",
        "quantize_model",
        "promote_model",
        "skip_retraining",
    }
