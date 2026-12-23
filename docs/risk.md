# Risk Management (Этап 4)

Risk Engine — отдельный сервис `risk`. Через него проходит каждый ордер: ручной, агентский, закрытие по Exit Agent. Исполнитель принимает только ордера с HMAC-токеном одобрения (живёт 10 секунд и привязан к `client_order_id`, стороне и объёму). Все правила — детерминированный код в `packages/core/swarm_core/risk/`, без LLM.

## Правила для каждого ордера

Проверяются по порядку, первое нарушение отклоняет ордер. Ордер, который только уменьшает позицию, проходит мимо лимитов убытков, частоты и спреда: блокировать выход значит увеличивать риск.

| Правило | По умолчанию | Действие |
| --- | --- | --- |
| Kill Switch | — | отказ |
| Связь с биржей (heartbeat) | ≤ 10 с | отказ |
| Свежесть стакана | ≤ 5 с | отказ |
| Дневной убыток от equity на начало суток (UTC) | 3% | отказ |
| Недельный убыток от equity на начало недели (UTC, ISO) | 6% | отказ |
| Просадка от пика equity | 10% | отказ |
| Серия убытков | 4 подряд → пауза 120 мин | отказ на время паузы, потом торговля продолжается |
| Частота новых ордеров | 10 в минуту | отказ |
| Число открытых позиций | 5 | отказ |
| Стоп-лосс обязателен и стоит с правильной стороны | — | отказ |
| Спред для рыночного входа | ≤ 25 bps | отказ |
| Отклонение лимитной цены от рынка | ≤ 100 bps | отказ |
| Риск на сделку (убыток при срабатывании стопа) | 1% equity | уменьшение объёма |
| Плечо на позицию | 5× equity | уменьшение |
| Валовая экспозиция | 3× equity | уменьшение |
| Нетто-экспозиция (лонги минус шорты) | 2× equity | уменьшение; сделка, которая хеджирует, проходит |

Все лимиты, кроме системных порогов, меняются в терминале на вкладке «Риск» или через `PUT /api/v1/risk/limits`. Каждое изменение пишется в `audit_log`.

## Автоматические действия

Монитор проверяет счёт каждую секунду.

- Дневной, недельный убыток или просадка достигли лимита: включается Kill Switch.
- По бирже, на которой есть открытая позиция, нет данных `FEED_STALE_ALERT_S` (30 с): событие риска `feed_stale` в журнале и терминале.
- Данных нет дольше `FEED_STALE_KILL_S` (300 с): Kill Switch. В paper-режиме стоп срабатывает по ленте сделок, без данных он не сработает. В live (Этап 6) стоп будет стоять на бирже.

Kill Switch снимает все ордера, по выбору закрывает позиции и останавливает новые решения агентов. Exit Agent продолжает вести открытые позиции. Снимается только вручную.

## Пауза монеты после ручного закрытия

Сделку, которую открыла стратегия, целиком закрыли вручную: 4 часа рой сам не открывает эту монету на этом счёте, ни одной стратегией, ни в лонг, ни в шорт (`swarm_core/risk/manual_pause.py`, ключ Redis `manual_pause:<main|hyro|hl>:<монета>`).

- Считается: кнопка «Закрыть» в терминале на любом счёте, встречный ручной ордер, закрытие основной позиции в приложении Bybit.
- Не считается: стоп, тейк, выход стратегии, закрытие части, «Стоп всё», сделка, открытая вручную.
- Закрытие прямо на сайте Hyperliquid или в приложении Bybit на проп-субсчёте не распознаётся.
- Проп и Hyperliquid копируют новые сделки основного счёта, поэтому пауза на нём останавливает и новые копии. Пауза на пропе или Hyperliquid действует только там.
- Ручные ордера пауза не держит. В журнале решений пропущенная сделка видна с причиной.

## Поведение при сбоях

| Сбой | Что происходит | Тест |
| --- | --- | --- |
| Postgres недоступен при проверке ордера | ордер отклоняется с причиной `risk engine error`, событие пишется через Redis; ордер не одобряется и не теряется | `test_database_down_fails_closed` |
| Потеря связи с биржей | новые входы отклоняются, выходы разрешены, тревога `feed_stale` | `test_exchange_disconnect_blocks_entries_allows_exit` |
| Данных нет 5 минут при открытой позиции | Kill Switch | `test_feed_silent_too_long_engages_kill_switch` |
| Перезапуск исполнителя | баланс, позиции, лимитные ордера, счётчики дня и недели восстанавливаются из Postgres, стоп продолжает работать | `test_execution_restart_keeps_positions_and_stops` |
| Redis потерял состояние Kill Switch | восстанавливается из Postgres при старте Risk Engine; при ошибке чтения считается включённым | `test_kill_switch_restored_after_risk_restart` |
| Повторная доставка одобренного ордера | не исполняется второй раз (`client_order_id`) | `test_duplicate_approval_is_not_executed_twice` |
| Поддельный или просроченный токен | отклоняется исполнителем | `test_forged_token_rejected`, `test_expired_token_rejected` |
| Падение сервиса | Docker перезапускает его (`restart: unless-stopped`), неподтверждённые сообщения Redis Streams доставляются повторно | — |

## API

- `GET /api/v1/risk/overview` — насколько близко каждый лимит к срабатыванию, свежесть данных бирж, оставшаяся пауза после серии убытков.
- `GET /api/v1/risk/status` — Kill Switch и последние события риска.
- `GET`/`PUT /api/v1/risk/limits` — лимиты.
- `POST /api/v1/risk/kill-switch` `{reason, flatten}`, `POST /api/v1/risk/resume`.

## «Если сработают все стопы»

The header and the «Счета» page show, for the demo, the prop and Hyperliquid, what each account loses from the current
price if every open position goes to its stop (`apps/terminal/lib/stops.ts`; fees and slippage are not included).
Shares are taken from the balance the account's own limits count from: the day's start on the demo and Hyperliquid, the
challenge balance on the prop. A red line appears under the header when that loss plus what is already lost today
reaches the daily limit, when it reaches the total one, or when a position has no stop. It only warns: no order is
blocked by it.

«Счета» also lists every demo trade with its copies (`GET /api/v1/accounts/copies`). When a service does not copy a
trade it writes the reason to `hyro:skips` / `hl:skips`; older trades take it from the action log if it is there.
