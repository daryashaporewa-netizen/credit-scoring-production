# Credit Scoring Production

[![CI/CD](https://github.com/daryashaporeva-netizen/credit-scoring-production/actions/workflows/ci.yml/badge.svg)](https://github.com/daryashaporeva-netizen/credit-scoring-production/actions/workflows/ci.yml)

Учебный end-to-end MLOps-проект для прогнозирования дефолта клиента кредитной карты. Проект охватывает обучение и оптимизацию нейросети, инфраструктуру как код, контейнеризацию, CI/CD, observability, мониторинг модели и автоматическое переобучение.

## Результат

Основная production-модель — MLP на PyTorch, экспортированная в ONNX FP32 для инференса через FastAPI.

| Метрика | Значение |
|---|---:|
| ROC-AUC PyTorch | 0.7766 |
| Average Precision PyTorch | 0.5546 |
| ROC-AUC ONNX INT8 | 0.7740 |
| Размер ONNX FP32 | 18.71 КБ |
| Размер ONNX INT8 | 9.27 КБ |

ONNX Runtime оказался быстрее PyTorch на CPU во всех проверенных batch size. INT8-квантование уменьшило размер модели на 50.46%, но не ускорило эту компактную сеть, поэтому для API выбран ONNX FP32. Полные измерения находятся в [отчёте о бенчмарках](reports/benchmarks/README.md).

## Архитектура

```text
UCI dataset
    │
    ▼
Validation → feature engineering → train/test split
    │
    ├── PyTorch MLP → ONNX validation → INT8 benchmark
    │                         │
    │                         ▼
    │                 FastAPI /predict + /metrics
    │                         │
    │              ┌──────────┴──────────┐
    │              ▼                     ▼
    │         Docker + GHCR       Prometheus/Grafana
    │              │              Loki/Alertmanager
    │              ▼
    │         Kubernetes
    │
    └── Evidently + quality check + offline A/B → drift signal
                                                   │
                                                   ▼
          Airflow: prepare → train → quality gate → ONNX → quantize

GitHub Actions:
build → test/validate/security → publish → staging → monitor
                                          → production → monitor
```

## Выполнение восьми разделов

| Раздел | Реализация | Доказательство |
|---|---|---|
| 1. Нейросеть и оптимизация | PyTorch MLP, ONNX, проверка эквивалентности, INT8, CPU/GPU-бенчмарки | `src/models/neural_network/`, `reports/benchmarks/` |
| 2. Infrastructure as Code | Terraform для Google Cloud: VPC, GKE, CPU/GPU node pools, GCS, monitoring | `terraform/`, автоматический `terraform validate` |
| 3. Docker и Kubernetes | Multi-stage backend, frontend, DVC-артефакты, RollingUpdate, probes, limits, NetworkPolicy | `Dockerfile`, `frontend/Dockerfile`, `k8s/` |
| 4. CI/CD | Build, тесты, Terraform/Kubernetes validation, Trivy, GHCR, staging/production и smoke checks | `.github/workflows/ci.yml` |
| 5. Observability | Prometheus, Grafana, Loki, Alertmanager и runbook | `k8s/monitoring/`, `docs/runbook.md` |
| 6. Мониторинг модели | Evidently data drift, контроль ROC-AUC, concept drift и offline A/B | `src/monitoring/model_monitoring.py`, `docs/model_monitoring.md` |
| 7. Переобучение | Airflow DAG по расписанию и drift-сигналу с quality gate | `dags/retraining_pipeline.py`, `docs/retraining.md` |
| 8. Документация | Архитектура, воспроизведение, эксплуатация, результаты и ограничения | этот README и `docs/` |

## Данные и обучение

Используется UCI-датасет **Default of Credit Card Clients**: 30 000 наблюдений, целевая переменная `default.payment.next.month`.

После клонирования исходный CSV должен быть доступен как:

```text
data/raw/UCI_Credit_Card.csv
```

Исходный CSV отслеживается отдельным DVC-файлом, а полный нейросетевой
pipeline описан стадиями в `dvc.yaml`. Сначала настройте доступный вам
read-only или личный DVC remote:

```bash
dvc remote add -d storage gs://YOUR_BUCKET/credit-scoring-dvc
dvc pull
dvc repro
```

Remote и credentials намеренно не хранятся в Git. Без доступа к remote
исходный CSV необходимо предоставить вручную. `dvc repro` выполняет подготовку
данных, baseline и полную цепочку MLP → ONNX → validation → INT8.
Отдельный ручной запуск нейросетевой части:

```bash
python -m src.models.neural_network.prepare_data
python -m src.models.neural_network.train_nn
python -m src.models.neural_network.evaluate
python -m src.models.neural_network.convert_onnx
python -m src.models.neural_network.validate_onnx
python -m src.models.neural_network.quantize
```

## Установка и проверки

Проект рассчитан на Python 3.12.

```bash
git clone https://github.com/daryashaporewa-netizen/credit-scoring-production.git
cd credit-scoring-production
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-airflow.txt
```

Локальные проверки:

```bash
python -m black --check src tests dags
python -m flake8 src tests dags
python -m pytest tests/ -v
terraform fmt -check -recursive terraform/
terraform -chdir=terraform init -backend=false -input=false
terraform -chdir=terraform validate
```

CI также валидирует Kubernetes-манифесты через Kubeconform и сканирует backend/frontend через Trivy.

## API и Docker

Для API должны присутствовать `models/neural_network/model.onnx` и `preprocessor.joblib`:

```bash
uvicorn src.api.app:app --host 127.0.0.1 --port 8000
```

Endpoints:

- `GET /` — health check;
- `POST /predict` — класс и вероятность дефолта;
- `GET /metrics` — метрики Prometheus;
- `GET /docs` — Swagger UI.

```bash
docker build -t credit-scoring-api .
docker run --rm -p 8000:8000 credit-scoring-api
```

Dockerfile использует multi-stage build, запускает API от непривилегированного пользователя и при заданном `DVC_REMOTE_URL` получает артефакты из DVC remote.

## Infrastructure as Code

Terraform описывает Google Cloud VPC, private-node GKE cluster с Cloud NAT,
масштабируемый CPU node pool, опциональный GPU node pool, GCS для DVC и
Cloud Monitoring alerts. Control plane остаётся публичным, но доступ ограничен
переменной `control_plane_authorized_cidr`. Безопасное значение по умолчанию
использует документационный диапазон и не даёт фактического доступа; перед
`apply` его нужно заменить на CIDR администратора или CI runner.

Google Cloud выбран потому, что GKE, GCS и Cloud Monitoring непосредственно соответствуют требуемым Kubernetes, artifact storage и monitoring. Реальное создание платных ресурсов для учебной проверки не требуется.

```bash
terraform -chdir=terraform init -backend=false
terraform -chdir=terraform validate
```

Для реального использования нужно создать GCS bucket для remote state, настроить `terraform/backend.hcl.example` и выполнить `terraform plan/apply` с действующими Google Cloud credentials.

## Kubernetes и observability

Манифесты содержат backend/frontend Deployment и Service, Ingress,
RollingUpdate, readiness/liveness probes, resource limits, security context,
NetworkPolicy, HPA и PodDisruptionBudget. Runtime secrets создаются вне Git;
Deployment опционально читает `credit-scoring-runtime-secrets`. Monitoring
stack включает Prometheus, Grafana, Loki и Alertmanager; конфигурация webhook
Alertmanager создаётся из Kubernetes Secret по инструкции в runbook.

```bash
kubectl apply -f k8s/
kubectl apply -f k8s/monitoring/
```

При необходимости runtime-секреты создаются отдельно и не коммитятся:

```bash
kubectl create secret generic credit-scoring-runtime-secrets \
  --from-literal=EXAMPLE_SECRET='replace-me'
```

Перед установкой monitoring stack создайте `alertmanager-config` по инструкции
в runbook; без этого Alertmanager намеренно не запускается с фиктивным каналом.

Runbook: [docs/runbook.md](docs/runbook.md). Команды требуют доступного Kubernetes-кластера. В CI проверяется корректность манифестов; фактическое облачное развёртывание не заявляется.

## CI/CD

```text
build
  ├── Python tests
  ├── Terraform validation
  ├── Kubernetes validation
  └── security scanning
            │
            ▼
       publish to GHCR
            │
            ▼
staging → smoke check → production → smoke check
```

Deployment включается только при repository variable `ENABLE_DEPLOYMENT=true`.
Для GitHub Environments `staging` и `production` нужен secret `KUBE_CONFIG` с
base64-encoded kubeconfig. Без него deployment jobs пропускаются, а не
имитируют облачный запуск. Неуспешный rollout или smoke check вызывает
`kubectl rollout undo` для API и frontend.

## Мониторинг данных и модели

Evidently сравнивает reference/current datasets, рассчитывает data drift и, при наличии фактического target, сравнивает ROC-AUC для контроля concept drift. Падение ROC-AUC более чем на 0.05 создаёт alert. Также выполняется воспроизводимое offline A/B-сравнение порогов 0.50 и 0.45.

```bash
python -m src.monitoring.model_monitoring \
  --reference data/processed/train.csv \
  --current data/processed/test.csv \
  --output-dir reports/monitoring
```

Интерпретация: [docs/model_monitoring.md](docs/model_monitoring.md).

## Автоматическое переобучение

Airflow DAG `credit_scoring_retraining` запускается еженедельно или по
drift-сигналу. Каждый кандидат обучается в изолированном каталоге по `run_id`.
Кандидат отклоняется, если его ROC-AUC более чем на 0.02 хуже текущей модели;
production-артефакты при этом не изменяются. После ONNX validation принятые
артефакты продвигаются, а `model_manifest.json` фиксирует метрики и SHA-256.

```bash
export AIRFLOW_HOME="$PWD/.airflow"
export AIRFLOW__CORE__DAGS_FOLDER="$PWD/dags"
airflow standalone

airflow dags trigger credit_scoring_retraining \
  --conf '{"trigger":"drift"}'
```

Подробности: [docs/retraining.md](docs/retraining.md).

## Подтверждённые результаты

- PyTorch/ONNX проверены на 6 000 объектах; совпадение классов — 100%;
- ONNX Runtime ускорил CPU inference относительно PyTorch;
- INT8 уменьшил размер на 50.46% при снижении ROC-AUC на 0.0026;
- Airflow разбирает DAG без import errors;
- 18 автоматических Python-тестов проходят;
- GitHub Actions проверяет код, Docker, Terraform, Kubernetes и security scanning;
- образы публикуются в GHCR с immutable SHA-тегом и `latest`.

## Ограничения

- Проект учебный и не предназначен для принятия реальных кредитных решений.
- Google Cloud/GKE ресурсы не создавались; Terraform и Kubernetes проверены статически.
- Staging/production настроены, но без подключённого к GitHub кластера пропускаются.
- Drift и A/B проверены офлайн; это не реальный production drift или online A/B-тест.
- Регулярное переобучение требует работающего Airflow scheduler и доступных данных; scheduled end-to-end run не заявляется.
- MLflow используется локально, без production model registry.
- Prometheus и Loki используют PVC; StorageClass, backup и внешний alert webhook
  настраиваются для конкретного кластера и требуют пользовательских credentials.

## Структура

```text
credit-scoring-production/
├── .github/workflows/ci.yml
├── dags/retraining_pipeline.py
├── docs/
├── frontend/
├── k8s/
├── models/neural_network/
├── reports/benchmarks/
├── src/
│   ├── api/
│   ├── data/
│   ├── features/
│   ├── models/
│   ├── monitoring/
│   └── orchestration/
├── terraform/
├── tests/
├── Dockerfile
├── dvc.yaml
└── README.md
```

## Технологии

Python 3.12, PyTorch, ONNX Runtime, scikit-learn, Great Expectations, MLflow, DVC, FastAPI, Docker, Kubernetes, Terraform, GitHub Actions, Trivy, Prometheus, Grafana, Loki, Evidently и Apache Airflow.
