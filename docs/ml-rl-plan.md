# ML и RL: план интеграции

Полный план с разбором источников: https://claude.ai/artifact/9T7WJv8AmCz5i1ondnPcW9

ML и RL встраиваются в Лабораторию, а не ставятся вторым ботом. ML-стратегия реализует тот же интерфейс
`LabStrategy`, проходит тот же бэктест с издержками и тот же вердикт, попадает в торговлю той же кнопкой «+».

| Этап | Что | Статус |
| --- | --- | --- |
| 0 | Серверные правки в GitHub, образ `ml-trainer` | готово (18.12.2026) |
| 1 | Строгая валидация: walk-forward, purged CV / CPCV, PBO, Deflated Sharpe, стресс издержек | готово (18.12.2026) |
| 2 | Признаки (несколько ТФ, funding, OI, ликвидации) и метки тройного барьера, хранилище parquet | — |
| 3 | ML-фильтр (мета-разметка, LightGBM) поверх сигналов существующих стратегий | — |
| 4 | Самостоятельные ML-стратегии `ml_*` с переобучением по окну и детектором выбросов (идеи FreqAI) | — |
| 5 | RL-песочница: Gymnasium-среда на движке Лаборатории, Stable-Baselines3, проверка Gort et al., ансамбль | — |
| 6 | Bybit demo с риском 0.25%, мониторинг дрейфа, авто-отключение | — |

## Образ ml-trainer

`infra/Dockerfile.ml`, сервис `ml-trainer` в профиле `ml` (не стартует с `make up`):

```bash
docker compose --profile ml build ml-trainer
docker compose --profile ml run --rm ml-trainer          # печатает "ml-trainer ok"
```

Зависимости вынесены в extras: `ml` (LightGBM, scikit-learn, pyarrow) ставит только этот образ; `rl`
(Gymnasium, Stable-Baselines3) понадобится на этапе 5, PyTorch тогда берётся из CPU-индекса
download.pytorch.org, потому что колесо с PyPI тянет ~3 ГБ библиотек CUDA. Торговые контейнеры не меняются.

## Валидация (этап 1)

Код: `packages/core/swarm_core/lab/validation.py`, встроено в `runner.document()`, то есть работает и в ручном
`python -m swarm_core.lab backtest`, и в ночном прогоне. Подробности и результаты: раздел «Проверка на
переобучение» в `docs/strategy-lab.md`.
