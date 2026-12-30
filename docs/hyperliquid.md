# Hyperliquid (real money)

The `hyperliquid` service repeats the swarm's trades on the owner's Hyperliquid perpetuals account. This is the only
part of the platform that can touch real money. It is **off** by default (`HL_ENABLED=false`), and even when it is on
it sends no orders until the owner turns on
«Реальные ордера» in «Настройки профиля». `LIVE_TRADING_ENABLED` (main account) stays `false`.

## How it trades

* **Own risk.** Each trade is sized from the distance to its stop so that it loses `HL_RISK_PCT` (1%) of this account,
  costs included, whatever the main account risks. The share the main decision was sized with
  (trial, weak test, agent setups, similar trades; see strategy-lab.md) applies here too, and `hl_risk_mult` in a strategy's `params` (table `strategies`) lowers
  it for that strategy, e.g. 0.25 for a trial; it can never raise it. All positions together: at most `HL_MAX_NOTIONAL` (2x) of equity
  and `HL_MAX_POSITIONS` (3). Isolated margin, leverage at most `HL_LEVERAGE` (3):
  lowered per trade until liquidation is 1.5 times further away than the stop. The size also has to fit the free margin.
* **Minimum order 10 USDC.** A smaller trade is skipped and the reason shown; it is never rounded up, because that
  would raise the risk. On 100 USDC at 1% risk this happens when the stop is further than about 9% from the price.
  At 0.25% risk the limit is about 2%.
* **A take too small for an order.** The take is an order of its own, so a short with a take far below the entry can
  be over 10 USDC at the entry and under it at the take. Such a trade opens with its stop on the exchange and no take;
  the service closes it when the price reaches the take or the main trade ends. While the service or its connection is
  down, only the stop works; on the next pass after that it closes what the main account has closed meanwhile. A very
  short touch of the take between two passes (5 s) can be missed. The table shows «рой» next to such a take.
  A close of the *whole* position under 10 USDC is not covered by Hyperliquid's docs; others saw it accepted on the
  testnet (HerodotusDev/Diorama#12). If it is refused, the stop stays, the error is shown and it is tried every minute.
* Only trades the main account opened less than `HL_ENTRY_WINDOW_S` (120 s) ago are copied. Adds are not copied.
  The strategy's own partial closes are, if both parts stay above the minimum. Positions opened by hand are never touched.
* **Closed by hand on the main account** (all or part, Redis `positions:manual_exit`): the copy stays open and lives on
  its own with its current stop and take. The same after its stop, take or size is changed in the terminal. Only the
  total loss limit still closes it.
* Entry: immediate-or-cancel, at most 1% through the mid price, with stop and take attached. Every pass checks that
  the stop is on the exchange. If it is missing and can't be placed, the position is closed.
* `HL_DAILY_LOSS_PCT` (5%): no new trades until 00:00 UTC. `HL_MAX_LOSS_PCT` (20% of the first seen equity): all
  closed, trading stops until `hl:halt` is deleted in Redis. **A withdrawal looks like a loss**: after moving money,
  delete `hl:base` and `hl:day`.
* The owner changes risk per trade, both loss limits, the number of positions and the total size in «Настройки
  профиля» → Hyperliquid (`PUT /hyperliquid/limits`, `system_state` `hl:limits`, ranges in
  `swarm_core/accounts/hl_limits.py`). Once saved, they replace the `HL_*` values above, within about 10 seconds and
  without a restart, for new trades only. Leverage grows by itself if the total size needs it. A total loss limit
  that is already reached is refused, because it would close every trade at once.
* «Стоп всё» stops new trades and closes every trade the swarm has on Hyperliquid, also those living apart after a
  manual close (Redis `stop_all:at`: trades opened before it are closed, retried until they are gone). Positions opened
  there by hand are not touched. The pause button in the account menu only stops new trades.

Fees at the base tier: 0.045% per market order, 0.015% per limit order. Withdrawal: 1 USDC (checked 22.12.2026).

## Keys

Orders are signed by an **API wallet**, a separate key the main wallet approves. It has no funds of its own. The code
contains no transfer or withdrawal call and refuses the main wallet's own key. The approval lasts at most 180 days;
the account menu shows the date. Never enter the main wallet's key or seed phrase, and never send any key in chat.
The key is entered in «Настройки профиля» → Hyperliquid.
The gateway seals it at once (`swarm_core/accounts/keybox.py`) and stores only the sealed form in the database
(`system_state` `hl:account`); the seal key is in the `hldata` volume, which only this service mounts. The key itself
is never shown again. Without a saved account the service falls back to `HL_ADDRESS` / `HL_AGENT_KEY` in
`.env.hyperliquid` (`scripts/hl-keys.sh`). A different wallet address starts the loss limits afresh.

## Setup

1. Put USDC on Hyperliquid (app.hyperliquid.xyz).
2. app.hyperliquid.xyz/API: create and authorize an API wallet, and copy its private key.
3. Terminal → «Настройки профиля» → Hyperliquid: wallet address and API-wallet key. Real orders stay off.
4. Watch the Hyperliquid entry in the account menu: it lists what would be traded and what is skipped.
5. Real orders: the owner turns on «Реальные ордера» in the same block and confirms. The switch (`system_state`
   `hl:live`) counts only for the wallet it was turned on for. Off: no new trades, open ones are followed until they
   close. `HL_LIVE_ORDERS=true` in `.env.hyperliquid` forces it on and the switch can't undo that: leave it `false`.

Before any wallet exists, `HL_ENABLED=true` alone runs the check on an assumed `HL_TEST_DEPOSIT` (100 USDC).

Reading (coins, prices, account state, stop orders) was checked against the live API on 22.12.2026; no order has ever
been sent. Compare the equity in the menu with the site before switching orders on.

Status: `GET /api/v1/hyperliquid` (Redis `hl:status`), trades: `/api/v1/hyperliquid/trades`.
