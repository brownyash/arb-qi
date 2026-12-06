# Qi Arbitrage
**Quantinfinium research · BTC & ETH cross-exchange arbitrage scanner**
Status: MVP public-data scanner and approximate historical paper replay. No real orders are submitted. Exchange coverage is configured, not certified. Do not deploy this as an autonomous fund manager.

## Start
Python 3.12, preferably a virtual environment.
```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
QI_DEMO=1 python server.py
# Open http://127.0.0.1:8000
```
Demo is generated, not market data. To start live public feeds: stop demo, run `python server.py`. Or `docker compose up --build -d`. The service listens on loopback when run directly; Docker exposes it only on loopback. Persistent volume retains history across restarts. Keep one worker. No API keys required. The process must run on a continuously powered computer/VPS; GitHub Actions only tests, not a 24/7 collector. Keep private behind VPN/authentication if remotely accessible.

## Dashboard
- BTC and ETH; native currency bid, ask and midpoint; indicative USD and EUR per 1 coin; USD/EUR per unit of quote currency.
- Lowest/highest fresh comparable midpoint; global spread = (max/min - 1) × 100. Midpoint difference is not profit.
- Route table compares directed buy and sell on different venues using depth-weighted ask/bid for the chosen size. Filters for asset, quantity, net edge, confidence, currency and route class; feed status and age.
- Reference FX: ECB daily EUR-base rates, dated and aged out after 96 hours. USD conversion = USD/EUR divided by quote/EUR. EUR conversion = 1/(quote/EUR). Missing currencies and USDT remain native, not assumed to equal USD. No executable currency cross is assumed.
- Candidate markets: Kraken, Coinbase, Bitstamp, Bitvavo, bitFlyer, Upbit, Bitso, Independent Reserve, Luno, Bitbns, Binance. Market availability, geographies, account eligibility, quote currency, rate limits and fees must be verified. The loader detects absent/inactive spot symbols. It reports connection errors instead of filling gaps with fabricated prices.
- Public CCXT Pro order book streams where available; REST fallback if streaming is unsupported or repeatedly fails; periodically retry streaming, and reject slow/invalid books. 20 depth levels stored. Stream reconnect with backoff, timestamps, receive-time age and skew; native adapter integrity checks and sequence verification are a production requirement.
- Compressed snapshots saved into SQLite every 2s with 14-day retention, UTC epoch seconds. Replay last 1/6/24 hours. For production store compressed event logs in object storage, with partitions by exchange/pair/day. Two-second snapshots are insufficient for subsecond execution analysis; do not represent as tick-level data.

## Model
At quantity Q, walk asks for the entire buy cost C and bids for the entire sell proceeds S. Reject insufficient observed depth, invalid crossed book, stale feed and excess receive-time skew. Convert to USD with relevant reference FX. Gross = S/C - 1. Net = S(1 - sell fee) - C(1 + buy fee) - C(buffer + rebalance reserve). No duplicated slippage deduction: price impact is already included in the walked depth. Defaults are illustrative 30 bps per leg, 10 bps buffer and 10 bps rebalance reserve; set venue-specific fees for research. Actual fees depend on account tier, base/quote fee currency etc. Reserve is a rough estimate, not a guaranteed rebalancing cost.
- Cross-fiat routes ranked only as **FX indicative**, regardless of spread. Need actual FX executable prices, available balances, conversion fees and local settlement eligibility.
- Same USD/USD or EUR/EUR routes with sufficient modeled net are **paper candidates** only. Never label an opportunity executable without fresh actual balances, account tier fees, approved venue/market, FX where required, fill-risk model and execution checks.
- Confidence (0–100 heuristic, not probability): freshness up to 25; 20 for whole requested depth both sides; same supported quote 15; configured venue fees 10; configured sufficient inventory 10; allowed venues 10; exchange timestamps 5; WS feeds 5. Configured inventory is not authenticated. Stale routes are removed, not rescued by a high score. Score is not calibrated; collect out-of-sample signal/fill results before setting a production threshold.

## Replay
Signal at t; at the next snapshot 1–10 seconds later, check the same direction, size, eligibility and net threshold. 10-second cooldown. Never use later data to generate the prior signal. Paper ledger simulates simultaneous full fills at that later snapshot; synthetic per-venue wallets start with 10,000 units per supported USD/EUR currency and 0.1 BTC or 1 ETH. No automatic rebalance; insufficient virtual inventory is rejected. Estimated USD net is the sum of modeled spreads, not portfolio mark-to-market or actual P&L. No order queue, open-order reconciliation, partial fills, exchange outage settlement, FX execution, or funding costs beyond estimated reserve. Historical data before first deployment must be sourced separately (synchronized historical L2 data; candles alone cannot prove executable opportunities). Demo history is separated from captured live history.

## Architecture
Public WebSockets → normalize order books → FX reference service → depth and fee engine → SQLite snapshots / replay → FastAPI / dashboard.
Future production execution isolated service:
- market adapters and integrity checks (native WS sequence/checksum as supported)
- authenticated balance/fee/market-limit service; minimum sizes and precise price/amount rounding
- risk gateway, per-venue inventory reservations, max notional, rate limits, daily loss limit, max unhedged exposure and kill switch
- order manager using idempotent client IDs and concurrent price-bounded IOC orders (where specifically validated); no market-order fallback
- reconcile individual fills and fees; if one leg is missing/partial or acknowledgement uncertain, halt new trades, query order status and use pre-approved bounded hedge policy or escalate
- audit log, paper/sandbox → shadow mode → small manually approved production canary; only later auto-trading after review.
No live trade permissions or active keys in the current build. Do not add withdrawal permissions. No cross-country capital controls bypass. Prefund both venues rather than moving crypto per signal. Periodic settlement/inventory rebalance may erase profit; taxes and reporting are separate business requirements.

## GitHub project milestones
| Milestone | Deliverable | Acceptance |
|---|---|---|
| M1 Scanner | This starter | 2 assets, native/FX price board, freshness, route math, tests |
| M2 Data quality | Native adapters, FX executable quotes | sequence gaps invalidate books; health alerts; record/replay event integrity |
| M3 Replay & paper | Tick-level delayed fills, portfolio ledger | no lookahead; fee/size/FX tests, partial fills, missed-fill sensitivity, out-of-sample results |
| M4 Execution | Isolated trading gateway | exchange sandbox, actual fee and balance verification, idempotency, audit, kill switch and tested partial fill hedge |
| M5 Pilot | Small controlled live canary | manual signoff for venue/accounts, exposure, notional, drawdown and monitoring; no withdrawals |
| M6 24/7 | VPS production ops | restart, health probe, alerting, UTC NTP, encrypted secrets, backups, rollback and observed uptime |

Repository: `brownyash/arb-qi`. Run `python -m unittest discover -s tests -v`. CI tests pure calculation and paper ledger on pushes and PRs. Pin & scan dependencies before production, test real exchange connections and API behavior. See the separate [deployment runbook](docs/DEPLOYMENT.md) and the public feed validation workflow for measured environment-specific results. A successful demo test is not proof of live connectivity.
## Sources / primary technical docs
- https://docs.ccxt.com/docs/pro-manual
- https://docs.ccxt.com/docs/manual
- https://docs-legacy.kraken.com/api/docs/websocket-v2/book/
- https://help.coinbase.com/en/developer-platform/websocket-feeds/advanced-trade
- https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.eu.html

## Phase 2: feed health
Strict ordered, finite, positive, uncrossed depth snapshots; stale timestamps reject admission. The dashboard displays not-ready if comparable coverage, FX or storage is missing. REST-only adapters are supported where installed. Read the [deployment runbook](docs/DEPLOYMENT.md). Snapshots are compressed, old plain JSON rows remain readable, and a disk-space floor stops writes and makes readiness fail. No actual order submission exists.

### Browser live price dashboard

The dependency-free `browser-live/` frontend connects directly to the public
Kraken, Coinbase Exchange, Bitstamp and Bitvavo WebSockets. Serve it locally:
```sh
python -m http.server 8080 --directory browser-live
```
Open http://localhost:8080. It displays BTC/ETH spot bid and ask in USD/EUR,
converted midpoints and daily reference FX (Frankfurter). Quotes older than
15 seconds are omitted from rankings; no demo fallback exists. Fee estimates
are configurable and are not execution estimates. Cross-currency routes use
reference FX only, not executable FX. No API keys or orders are involved.
Feeds operate while the browser is open; the separate Python backend remains
the intended 24/7 order-book, recording and replay service.

```sh
node --test tests/browser-live.test.mjs
node scripts/browser-live-smoke.mjs  # requires exchange network access
```

### Continuous paper trading (Phase 3)

The backend now transactionally persists hypothetical signals, delayed simulated
paired fills, misses and synthetic wallet balances alongside the order-book
snapshots. The backend dashboard shows the journal and summary; the read-only
endpoint is `/api/paper?asset=BTC` (or ETH). Configurable paper policy uses a
1–10 second confirmation window and 10-second cooldown. Configuration changes
and demo/live modes create separate sessions. No actual trades, FX conversion
or transfers are performed. See [deployment and operations](docs/DEPLOYMENT.md).

### Experimental pre-funded strategy (feature branch)

See [strategy and verification gate](docs/PREFUNDED.md). The branch adds a
read-only EUR spot replay using shared cash across BTC and ETH, independent
delayed limit-order fills, bounded exposure recovery and indicative inventory
settlement costs. Select the experimental replay in the local backend dashboard.
No funds or orders are sent; do not merge before validation and review.
