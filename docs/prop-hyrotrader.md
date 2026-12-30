# HyroTrader prop challenge

The `prop-hyro` service repeats the swarm's trades on a **HyroTrader** challenge account. HyroTrader runs its
Bybit challenges on a Bybit **Demo Trading sub-account** that belongs to the trader (virtual money). HyroTrader
watches that sub-account with its own API key; the swarm trades it with a second key. Only
`api-demo.bybit.com` is ever called (`BybitDemoClient` refuses other hosts) and `LIVE_TRADING_ENABLED` stays
`false`.

## What it does

Every `HYRO_POLL_S` seconds (3):

1. Reads the main account's open positions (whatever `EXECUTION_MODE` trades: today the main Bybit demo).
2. Scales each one: `prop qty = main qty × HYRO_INITIAL_BALANCE / main equity × HYRO_SIZE_MULT`, so a trade
   risks the same share of the challenge as of the main account.
3. Opens with a market order that **carries the stop-loss and take-profit**, closes when the main trade
   closes, copies stop moves (trailing stops, chart drags) to Bybit.
4. Only trades the main account opened less than `HYRO_ENTRY_WINDOW_S` (120 s) ago are copied, never later.
   Positions opened by hand on the sub-account are never touched (but they do count in the limits).

## HyroTrader limits (checked 21.12.2026, hyrotrader.com FAQ)

| Program  | Daily drawdown | Max drawdown |
|----------|----------------|--------------|
| Two-Step | 5%             | 10%          |
| One-Step | 4%             | 6% (some sources: 8%) |
| Core     | 3%             | 5%           |
| Instant  | 3%             | 5%           |

* Shares are of the **initial** balance and count equity (open PnL and fees included).
* Daily: **trailing** by default (floor = highest equity of the day − limit); **swing** add-on: floor = equity
  at the start of the day − limit (`HYRO_DAILY_MODE=swing`). Reset once a day (`HYRO_RESET_HOUR_UTC`, 0).
* Max drawdown is static from the initial balance.
* Open margin ≤ 25% of the initial balance, open notional ≤ 2×. Low-cap coins (24h turnover < 5M USDT or
  Innovation Zone) ≤ 5% of the initial balance in total. Martingale and hedging across accounts are banned.
* Stop-loss is not mandatory at HyroTrader; the swarm always sends one.
* The API key HyroTrader uses must not be changed or deleted, and it expires: reconnect it in the HyroTrader
  dashboard when the 5-day reminder comes, or the challenge fails.

Override the program figures with `HYRO_DAILY_DD` / `HYRO_MAX_DD` if your dashboard shows different ones.

## Guard (swarm_core/prop/hyro.py)

* A trade opens only if, with **every** open position stopped out at its stop, equity stays above the nearest
  floor plus `HYRO_SAFETY` (1% of the initial balance). Otherwise it is shrunk to fit, or skipped.
* One trade risks at most `HYRO_RISK_CAP` (1%) of the initial balance to its stop.
* Notional is capped at min(2×, 25% × leverage) of the initial balance; low-cap coins at 5%.
* Equity within `HYRO_FLATTEN` (0.5%) of a floor: every position the swarm opened there is closed and new trades
  stop until the next daily reset (near the max-drawdown floor: until someone clears `hyro:halt` in Redis).
* The kill switch also stops new prop trades. «Стоп всё» closes every prop trade too, including those opened or changed
  by hand and those detached from the main account (Redis `stop_all:at`, carried out once, `hyro:stop_seen`).

## Setup

1. HyroTrader dashboard → buy a Bybit challenge → follow its steps: Bybit → Demo Trading → create a **new
   sub-account** for this challenge, create the API key for HyroTrader there and connect it.
2. On the same sub-account create a **second** API key for the swarm: Read-Write, Unified account, Contracts
   (Orders + Positions), no withdrawals. Keep position mode **one-way**.
3. On the Mac: `bash scripts/hyro-keys.sh` (hidden prompt; writes the server `.env`, starts `prop-hyro` in test
   mode `HYRO_DRY_RUN=true`). Never paste keys in chat.
4. Check the HYRO badge in the terminal header: limits, floors, what it **would** trade.
5. Live orders on the challenge: set `HYRO_DRY_RUN=false` and
   `docker compose -p ai-trading-swarm up -d --no-deps prop-hyro`.

Status: `GET /api/v1/prop/hyro` (Redis `hyro:status`).

## Challenge simulator (menu «Симулятор», also Лаборатория → Челлендж)

Answers «would the swarm have passed Two-Step, and in how many days». `services/lab/prop_job.py` takes what trades
now (live lab strategies with their coins and risk, the agents' setups that are on), replays it on the lab's Bybit
candles from 2024 and starts a challenge on every day (`swarm_core/prop/simulator.py`), through the same guard the
live `prop-hyro` service uses. Balance, limits, the prop's own risk and «Защита цели» come from the profile settings. It runs after the nightly lab run and by the button; it places no orders.
Signals often come together and the account has room for only some of them, so which trades it takes is partly luck. The
history is replayed 9 times with a random order of simultaneous signals (`ORDERS`), about 15 minutes in all. The page
shows the average and every replay on its own: on 23.12.2026 one and the same setup gave from 7% to 42% passed.
API: `GET /api/v1/prop/simulator`, `POST /api/v1/prop/simulator/run`. Report: `LAB_RESULTS_DIR/prop-challenge.json`.

Rules on top of the drawdown limits above (hyrotrader.com FAQ, checked 22.12.2026): targets +10% then +5%; one UTC
day counts for at most 40% of the phase target; 4 trading days per phase, each with a closed trade of at least 5% of
the initial balance that moved at least 1%; 30 days without a trade fail the account.

Read the result with care:

* The strategies were picked on these same years, so the pass rate is optimistic. Neighbouring starts see almost the
  same market: 700 starts are far fewer than 700 independent attempts.
* Strategies behind the ML filter are left out (its model was trained on this history), and so are setups without
  history (liquidations, funding). The agents' consensus vote, the loss cooldowns and the main account's daily loss
  halt are not replayed.
* «Уткнулся в защиту»: no HyroTrader limit was broken, but our guard has no room left for new trades.
* The agents' setups need one nightly lab run after the update (`agent-trades.pkl`); until then they are listed as
  left out.
