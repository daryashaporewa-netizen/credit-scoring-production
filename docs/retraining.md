# Автоматическое переобучение

Airflow DAG `dags/retraining_pipeline.py` использует существующие модули
нейросетевого pipeline и не дублирует код обучения.

## Условия запуска

- регулярный запуск каждый понедельник в 02:00 UTC;
- ручной запуск с `force_retrain=true`;
- запуск с причиной `data_drift`, `concept_drift` или `drift`;
- ручной запуск без параметров, если отчёт раздела 6 содержит drift alert.

Один DAG поддерживает и расписание, и событие drift:

```bash
airflow dags trigger credit_scoring_retraining \
  --conf '{"trigger":"drift"}'
```

## Последовательность

1. Проверить причину запуска.
2. Сохранить ROC-AUC текущей модели.
3. Проверить и подготовить данные.
4. Обучить нейросеть.
5. Оценить кандидата.
6. Отклонить кандидата, если ROC-AUC снизился более чем на 0.02.
7. Экспортировать кандидата в ONNX, проверить его и создать INT8-вариант.
8. Только после всех проверок контролируемо заменить production-артефакты и
   записать `model_manifest.json` с `run_id`, метриками и SHA-256.

Кандидаты хранятся в `models/candidates/<run_id>/`. Неуспешный кандидат не
изменяет текущую модель в `models/neural_network/`; каталог кандидатов можно
очищать отдельной retention-задачей после сохранения необходимых артефактов.

## Локальный запуск Airflow

Airflow устанавливается отдельно от runtime API:

```bash
python -m pip install -r requirements.txt
python -m pip install -r requirements-airflow.txt

export AIRFLOW_HOME="$PWD/.airflow"
export AIRFLOW__CORE__DAGS_FOLDER="$PWD/dags"
airflow standalone
```

Исходный датасет и DVC-артефакты должны быть доступны до запуска DAG.
Фактическое регулярное выполнение требует постоянно работающего Airflow
scheduler; наличие DAG в репозитории само по себе не означает, что scheduler
был развёрнут.
