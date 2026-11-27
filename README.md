# AI Trading Bot — PAPER only

This project is a paper-trading simulator. It has no broker integration, no live-trading switch, and no code path that submits real orders. Production serving uses Gunicorn and the Flask WSGI application; `app.run()` is only a local development fallback.

## Local production-style run

Install dependencies with `pip install -r requirements.txt`. Set `PAPER_API_TOKEN` to a secret random value of at least 32 characters and `PAPER_DB_PATH` to an absolute SQLite file path, then run:

```text
gunicorn --workers 1 --threads 4 --bind 0.0.0.0:10000 main:app
```

The dashboard shell is available at `/` and `/dashboard`. Enter the existing `PAPER_API_TOKEN` to view account data; the browser keeps it in session storage for that tab and does not put it in a URL. The `/status`, `/signals`, `/positions`, and `/trades` API routes require an `Authorization: Bearer <PAPER_API_TOKEN>` header. `/health` remains public for Render health checks and omits balances, positions, and risk amounts. Missing or weak required configuration causes startup to fail with an error that does not include the token.

## Render configuration

The checked-in `render.yaml` configures a single paid Starter web instance, one Gunicorn worker, a 4-thread worker, health check `/health`, a 1 GB persistent disk mounted at `/var/data`, and an auto-generated `PAPER_API_TOKEN`. It sets `PAPER_DB_PATH=/var/data/paper_trading.sqlite3`; the application rejects a database path outside the configured disk mount. `autoDeployTrigger: off` leaves deployment under your control.

Render Persistent Disks require a paid service; the Free web service filesystem is ephemeral. Only files under the mount path survive restarts and deploys. The single attached disk also means this service must stay at one instance. See [Render Persistent Disks](https://render.com/docs/disks) and the [Render Blueprint reference](https://render.com/docs/blueprint-spec).

For isolated Free-tier testing, use the separate `render-free.yaml` Blueprint on branch `paper-trading-integration`. It creates a service named `ai-trading-bot-free`, uses `PAPER_ALLOW_EPHEMERAL_DB=true` and `/tmp/paper_trading.sqlite3`, and has no persistent disk. SQLite state, including paper positions and trade history, is lost when the Free service restarts, spins down, or redeploys. The paid `render.yaml` remains unchanged.

## PAPER controls

Risk settings can be configured with `PAPER_STARTING_BALANCE`, `PAPER_CURRENCY`, `RISK_PER_TRADE`, `MAX_DAILY_LOSS`, `MAX_TOTAL_RISK`, `MAX_OPEN_POSITIONS`, `MAX_NOTIONAL_MULTIPLE`, `STOP_LOSS_PCT`, `TAKE_PROFIT_PCT`, `PAPER_FEE_RATE`, `PAPER_SLIPPAGE_RATE`, `MAX_SPREAD_RATE`, `PAPER_ASSUMED_SPREAD_RATE`, and `MAX_DATA_AGE_SECONDS`. The account and dashboard currency default to `EUR`; set `PAPER_CURRENCY` explicitly to another currency when needed. yfinance does not provide bid/ask quotes here; spread is therefore an explicit paper estimate, not a measured market spread.

Yahoo Finance data is cached independently for US100 and US500. It requests 2-minute bars first, then 1-minute bars if the 2-minute response is empty. If neither Yahoo interval returns bars (or Yahoo fails with a non-rate-limit error), the app can use Massive index minute bars when `MASSIVE_API_KEY` is configured. The fallback maps US100 to `I:NDX` and US500 to `I:SPX`; it never substitutes a different instrument. The dashboard displays the actual source and interval used.

Massive requires an API key and appropriate index data entitlement. Its current individual Indices plans list Basic as end-of-day data, Starter as 15-minute delayed, and Advanced as real-time; the existing 180-second freshness limit blocks execution on stale or delayed bars. Massive's market-data terms restrict non-display use and derived trading strategies unless separately licensed. The integration therefore requires both `MASSIVE_STRATEGY_LICENSE_CONFIRMED=true` and `MASSIVE_PROVIDER_COSTS_CONFIRMED=true`. Set the first only after confirming written rights for this strategy and the second only after explicitly accepting the provider's applicable usage charges. No key or confirmation flag is stored in source control or set by the Blueprint. Without both flags, behavior remains Yahoo-only.

The monitor initiates at most one history fetch per symbol per `YF_MIN_FETCH_INTERVAL_SECONDS` (default `60`), blocks fetches for all symbols during provider cooldown, and skips polling a stale or empty cache outside the standard U.S. cash-session clock window (weekdays 09:30–16:00 America/New_York). The authenticated `/status` and public `/health` responses expose `us_cash_session_clock_open` so the dashboard distinguishes the standard-hours clock from quote availability. That clock does not model exchange holidays or early closes; existing quote-freshness checks still block stale entries and automatic exits. HTTP 429 responses trigger exponential backoff with jitter from `YF_BACKOFF_BASE_SECONDS` (default `60`) up to `YF_BACKOFF_MAX_SECONDS` (default `900`); an exposed `Retry-After` value is honored. The dashboard reports the last fetch error, live candle age, and time until the next permitted request. Data older than `MAX_DATA_AGE_SECONDS` (default `180`) is displayed as stale and cannot be used to open or automatically close a position. A last-good quote may remain visible for diagnostics, but stale quote prices are excluded from risk updates and execution decisions.

Automatic PAPER stop-loss and take-profit checks use the fresh candle's OHLC range when it is valid and the position was open before that candle began. If both levels fall inside one candle, the simulator assumes the stop was hit first. A gap past a stop or target is filled at the candle open. For a position opened during the current candle, or when its OHLC range is invalid or unavailable, checks use the fresh close price until a later candle avoids counting price movement from before entry.

The PAPER account read APIs and control endpoints require the bearer token. Control endpoints are `POST /paper/emergency-stop`, `POST /paper/resume`, `POST /paper/orders`, and `POST /paper/positions/<symbol>/close`; these routes only change simulator state. Emergency STOP is persisted and blocks new positions until explicitly resumed; the daily-loss limit cannot be resumed while still breached. The API token is never included in application log messages, URLs, or the Render Blueprint.

### Yarvis PAPER order tool

`YARVIS_PAPER_ORDER_TOKEN` is an optional, separate bearer token accepted only by `POST /paper/orders`. It must be at least 32 characters and differ from `PAPER_API_TOKEN`. It cannot read account data, stop or resume the simulator, or close a position. The existing full PAPER token remains required for all account reads and other controls.

`tools/yarvis_paper_mcp.py` is a local, dependency-free MCP stdio server for OpenJarvis. It exposes only `yarvis_open_paper_order(symbol, side)`, pins requests to the existing paid PAPER service, stores the scoped token as a Windows DPAPI-encrypted file bound to the current Windows user, and sends no caller-supplied price or quantity. The plaintext token is never stored in the OpenJarvis TOML config or command-line arguments. Before opening a simulated order the tool requires `/health` to report `healthy`, `PAPER_ONLY`, an open standard U.S. cash session, and a fresh quote for the selected symbol. The bot still applies its own freshness, position-sizing, spread, balance, and risk limits. Discovery and health checks never submit an order. The tool does not provide reads, stop/resume, close, or live-broker operations.

OpenJarvis can launch this bridge as a local stdio MCP server. Configure `[tools.mcp]` with this script, whitelist `yarvis_open_paper_order`, and add that name only to the intended managed agent's tool list. The encrypted file lives at `%USERPROFILE%\.openjarvis\yarvis-paper-order.dpapi`. The bridge's `--provision-key` mode is intended to be captured directly into the Render environment-variable store and should never be run in a terminal that displays or records its stdout.

## Tests

Install development/test dependencies with `pip install -r requirements-dev.txt`, then run `python -m pytest -q`. The suite uses temporary SQLite files and does not fetch market data or submit orders.

## BTC/EUR PAPER comparison

Run the BTC/EUR comparison from the repository root with Python 3.10+:

```sh
python -m tools.btc_paper_100 2026-11-20T18:00Z
```

The command reads public Revolut X EEA hourly candles and prints five independent EUR 100 simulations alongside buy-and-hold. It validates 24 warm-up hours and uses completed candles only. Use `--weeks 4` for four continuous weeks, `--stress` for 0.10% execution slippage per side, or `--risk-stop 5` to simulate exiting at the next open after a EUR 5 drawdown at a close. Each invocation recomputes from the start. This standalone project command requires only the Python standard library and does not use the web dashboard's account database.

The confirmed breakout variant enters after two consecutive closes above the maximum of the 20 closes preceding both. It exits after one close below the preceding 20-close minimum. Each strategy has its own initial BTC position worth EUR 100.
