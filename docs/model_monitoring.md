# Мониторинг данных и модели

Раздел 6 реализован одним сценарием `src/monitoring/model_monitoring.py`.
Он сравнивает эталонную и текущую выборки и создаёт:

- Evidently-отчёт по data drift всех входных признаков;
- сравнение качества классификации для выявления concept drift;
- alert при снижении ROC-AUC более чем на 0.05;
- результат A/B-сравнения текущего порога 0.50 и кандидата 0.45.

Для concept drift и оценки качества обе выборки должны содержать фактический
target `default.payment.next.month`. До появления target можно анализировать
только data drift; снижение качества нельзя достоверно вычислить по одним
предсказаниям.

## Запуск

```bash
python -m src.monitoring.model_monitoring \
  --reference data/processed/train.csv \
  --current data/processed/test.csv \
  --output-dir reports/monitoring
```

Результаты:

- `model_monitoring.html` — визуальный Evidently-отчёт;
- `model_monitoring.json` — машиночитаемый Evidently-отчёт;
- `monitoring_summary.json` — alerts, метрики качества и A/B-результат.

## Интерпретация

`data_drift_alert` включается, когда Evidently обнаруживает drift как минимум
у половины контролируемых признаков. `concept_drift_alert` включается, если
ROC-AUC текущей выборки ниже эталонного более чем на 0.05.

A/B-проверка воспроизводимо и случайно делит строки 50/50 между control
threshold 0.50 и candidate threshold 0.45. Победитель указывается только при
`p_value < 0.05`; иначе результат `inconclusive`.
Это офлайн-проверка механизма. Она не выдаётся за реальный production A/B-тест.
