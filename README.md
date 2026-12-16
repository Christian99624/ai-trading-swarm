# AI Trading Swarm

Мультиагентная торговая платформа. Готовы **Этап 2** (терминал, живые данные Binance и Bybit, paper-трейдинг по реальному стакану, независимый Risk Engine) **Этап 3** (8 AI-агентов, Orchestrator, Decision Engine с полным трейсом, режимы Auto и Semi-Auto) **Этап 4** (полный Risk Management и поведение при сбоях) и **Этап 5** (аналитика: equity, просадка, винрейт, profit factor, Sharpe, разрезы по стратегиям, агентам, инструментам и часам). Подробно: [docs/agents.md](docs/agents.md), [docs/risk.md](docs/risk.md), [docs/analytics.md](docs/analytics.md).

> Реальной торговли нет. `LIVE_TRADING_ENABLED=false`, а исполнитель отказывается запускаться, если флаг включён. Live появится только в Этапе 6 и только после вашего явного разрешения.

Архитектура: [документ Этапа 1](https://claude.ai/artifact/9HcXViGDPfoPxSUUb6RDkn).

## Быстрый старт

Нужны Docker Desktop (или Docker Engine с Compose) и `make`.

```bash
git clone https://github.com/Christian99624/ai-trading-swarm.git
cd ai-trading-swarm
make up          # создаст .env, соберёт образы, применит миграции, запустит всё
```

Откройте http://localhost:3000. Первые 1–3 минуты market-data загружает историю свечей за 7 дней, потом графики начинают обновляться в реальном времени.

```bash
make logs        # логи сервисов
make down        # остановить
```

Проверка, что данные идут: в шапке терминала точки BINANCE и BYBIT зелёные, а `curl localhost:8000/api/v1/venues` показывает `"connected": true`.

### Если биржа недоступна

Binance и Bybit ограничивают доступ из некоторых стран, в том числе к публичным данным. Если одна из точек остаётся красной, а в `make logs` видно `venue_down` с кодом 403 или 451, оставьте в `.env` только доступную биржу, например `VENUES=["bybit"]`, и выполните `make up`.

## Что внутри

| Сервис | Что делает |
| --- | --- |
| `market-data` | WebSocket и REST Binance USD-M и Bybit v5: свечи, сделки, стакан, OI, funding, ликвидации. Считает дельту и CVD по ленте. Пишет в TimescaleDB, публикует в Redis Streams. |
| `risk` | Проверяет каждый ордер: Kill Switch, связь с биржей, свежесть данных, дневной и недельный убыток, просадка, пауза после серии убытков, частота ордеров, число позиций, обязательный стоп, спред, размер по риску, плечо, валовая и нетто-экспозиция. Выдаёт HMAC-токен одобрения. Сам включает Kill Switch при пробое лимитов убытка или при долгой потере данных биржи. Полный список: [docs/risk.md](docs/risk.md). |
| `execution` | Paper-исполнение только с валидным токеном. Рыночные ордера проходят по реальному стакану, лимитные исполняются, когда реальная сделка прошла сквозь цену. Комиссии taker/maker, проскальзывание, задержка. SL/TP срабатывают по реальной ленте. Повторный ордер с тем же `client_order_id` не исполняется. |
| `agents` | AI Orchestrator: на закрытии каждой 5m-свечи собирает контекст из реальных данных, запускает 8 агентов, считает консенсус, пишет трейс, создаёт предложение. В режиме Auto ордер сразу уходит в Risk Engine, в Semi-Auto ждёт подтверждения в терминале. Exit Agent ведёт открытые агентами позиции. |
| `gateway` | REST `/api/v1` и WebSocket `/ws` для терминала. Документация API: http://localhost:8000/docs |
| Лаборатория | 45 стратегий из freqtrade, Jesse и двух MES-репозиториев на одном движке бэктеста: in-sample 2021–2023 и out-of-sample 2024–2026 с комиссиями и проскальзыванием, вердикт PASS / WATCH / REJECT. Прошедшие торгуют в paper через агентов. Вкладка «Лаборатория» в терминале. Подробно: [docs/strategy-lab.md](docs/strategy-lab.md). |
| `terminal` | Next.js: сетка 1–8 графиков, ордер-тикет с расчётом размера по риску, стакан, позиции с редактированием SL/TP, ордера, история, риск-лимиты, Kill Switch, журнал событий. Agent Control Center, предложения Semi-Auto, журнал решений с трейсом, стратегии, новости, маркеры сделок агентов на графиках. |

Структура репозитория:

```text
apps/terminal/          Next.js терминал
packages/core/          общий Python-пакет swarm_core: модели, адаптеры, paper-движок, риск, БД
services/               market_data, risk, execution, agents, gateway
docs/                   описание агентов и Decision Engine
infra/                  Dockerfile'ы
tests/integration/      сквозные тесты конвейера ордера
```

## Тесты

```bash
uv sync                 # Python-зависимости (нужен uv: https://docs.astral.sh/uv/)
make test-unit          # без внешних сервисов
make test               # + интеграционные тесты на Postgres и Redis из docker compose
```

Интеграционные тесты проверяют полный путь gateway → risk → execution → портфель: отказ без стопа, уменьшение размера по риску, Kill Switch, закрытие позиции с точным PnL и комиссиями, срабатывание стопа по сделке, защиту от двойного исполнения и отказ при поддельном токене. Тесты агентов проходят путь решение → трейс → предложение → подтверждение через API → Risk Engine → paper-исполнение → сопровождение Exit Agent → закрытие → статистика стратегии, а также вето и отказ Risk Engine.

## Разработка без Docker для сервисов

```bash
make infra              # только Postgres и Redis
make migrate
uv run python -m services.market_data.main
uv run python -m services.risk.main
uv run python -m services.execution.main
uv run python -m services.agents.main
uv run uvicorn services.gateway.main:app --port 8000
cd apps/terminal && npm install && npm run dev
```

## Ограничения Этапа 2

- Один paper-счёт `paper-main`, режим one-way (одна нетто-позиция на инструмент), линейные USDT-контракты.
- Комиссии берутся из базовой сетки (Binance 0.02/0.05%, Bybit 0.02/0.055%), их можно поменять в коде адаптера.
- Лимитный ордер исполняется только когда цена прошла сквозь уровень: так консервативнее, потому что место в очереди неизвестно.

## Ограничения Этапа 3

- Агенты торгуют одну биржу (`AGENT_VENUE`, по умолчанию binance; если её нет в `VENUES`, берётся первая) и таймфрейм `AGENT_TIMEFRAME` (5m). Решениям нужна история 1h, поэтому первые решения появятся после загрузки свечей.
- Claude используется News Agent для разбора заголовков. Без `ANTHROPIC_API_KEY` или при бюджете 0 агенты работают на детерминированных правилах. Scalper и Risk Manager LLM не используют никогда.
- Новости берутся из публичных RSS (CoinDesk, Cointelegraph, Decrypt). Экономического календаря пока нет.
- Стратегии пока три: откат по тренду, отбой во флэте, пробой с объёмом. Статистика копится по реальным paper-сделкам, бэктест появится на Этапе 5.
