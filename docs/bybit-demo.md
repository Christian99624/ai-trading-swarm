# Bybit demo account (virtual money)

There are two ways to use the demo account:

* **Direct (`EXECUTION_MODE=bybit_demo`, recommended):** the execution service trades the demo account itself.
  See "Direct execution" below.
* **Copy (`EXECUTION_MODE=paper` + `BYBIT_DEMO_ENABLED=true`):** paper stays the main account and the
  `bybit-demo` follower copies its positions. Described in the rest of this page.

## Direct execution

`EXECUTION_MODE=bybit_demo` (needs `BYBIT_DEMO_API_KEY/SECRET`, `AGENT_VENUE=bybit`):

* Approved orders go to Bybit as market orders (`orderLinkId` = `client_order_id`). Fill price, quantity and fee
  come from Bybit. Orders are saved before they are sent; after a restart, unconfirmed ones are looked up on
  Bybit and booked (and protected) if they filled.
* SL/TP are set on the exchange right after the fill and re-synced every 2 s from the open position, so
  trailing stops from the Exit agent and edits in the terminal reach Bybit. If the mark price goes 0.1% past a
  stop while Bybit still shows the position, the engine closes it itself.
* Closes done by Bybit (its SL/TP, liquidation, closing in the Bybit app) are booked from
  `/v5/position/closed-pnl` with reason stop_loss / take_profit / exchange.
* Balance, equity, unrealized PnL and positions come from the Bybit wallet. Risk limits and sizing therefore use
  the demo balance. The demo account gets its own account row (`bybit-demo`): the paper history stays in the
  database under `paper-main`, and drawdown peak / daily / weekly counters start fresh for the demo account.
* Only market orders on venue `bybit`; anything else is rejected. The follower is off in this mode.
* Back to paper: `EXECUTION_MODE=paper` and `docker compose up -d execution bybit-demo`.

## Copy mode

The `bybit-demo` service copies the **paper** account onto a Bybit **Demo Trading** account, so the same
decisions are executed on Bybit's own matching engine with virtual funds. Real money is never involved:
the client is pinned to `https://api-demo.bybit.com` and refuses any other host, and `LIVE_TRADING_ENABLED`
stays `false`.

## How it follows paper

Every `BYBIT_DEMO_POLL_S` seconds (default 3):

1. Read the paper portfolio and the open paper positions; sum them per coin across venues.
2. Scale each one: `demo qty = paper qty × demo equity / paper equity × BYBIT_DEMO_SIZE_MULT`, rounded
   down to Bybit's lot step (skipped below Bybit's minimum order).
3. Open / add / reduce / close the demo position with market orders (`reduceOnly` for reductions).
4. Put the paper position's stop-loss and take-profit on the demo position on the exchange side
   (`/v5/position/trading-stop`), and re-apply them when the Exit agent moves the stop.

Rules:

* Only paper positions opened **after** the follower was first switched on are copied
  (`BYBIT_DEMO_COPY_EXISTING=true` copies the ones already open too).
* The follower only closes demo positions it opened itself; your own manual demo trades are left alone.
* If Bybit closes a demo position by its own SL/TP (prices differ slightly between venues), it is not
  re-opened while the paper trade is still running.
* Kill switch on: nothing new is opened; closes still go through.
* Leverage per coin is set to `BYBIT_DEMO_LEVERAGE` (default 5) before the first order.
* Errors on one coin pause that coin for 60 s; the others keep following.

## Setup

1. bybit.com → switch to **Demo Trading** → avatar → **API** → create a key (Read-Write; Contracts:
   Orders + Positions; no withdrawals).
2. Put into `.env` on the server (never in git or chat):

   ```
   BYBIT_DEMO_ENABLED=true
   BYBIT_DEMO_API_KEY=...
   BYBIT_DEMO_API_SECRET=...
   ```
3. `docker compose up -d --build bybit-demo gateway terminal`

The terminal header shows a **BYBIT DEMO** badge (equity, unrealized PnL); click it for positions, SL/TP
and the last actions. API: `GET /api/v1/bybit-demo`. Logs: `docker compose logs -f bybit-demo`.

To stop copying: `BYBIT_DEMO_ENABLED=false` and `docker compose up -d bybit-demo`. Open demo positions stay
as they are (close them in the Bybit app if needed).
