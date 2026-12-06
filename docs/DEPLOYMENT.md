# Deploying the public-data scanner continuously

## Prerequisites
An always-on Linux computer or VM with outbound access to the configured exchange REST and WebSocket endpoints, ECB FX service and package registry. No exchange credentials are needed. Start with 2 CPU cores, 2–4 GiB RAM and 20+ GiB persistent storage, then monitor resource usage. This is a sizing starting point, not a quote or cloud purchase.

## Run
```sh
git clone https://github.com/brownyash/arb-qi.git
cd arb-qi
docker compose up -d --build
docker compose logs -f scanner
```
The dashboard is bound to loopback: http://127.0.0.1:8000. On a remote host use an authenticated SSH tunnel from your machine:
```sh
ssh -L 8000:127.0.0.1:8000 user@your-vps
```
Do not expose the raw API publicly. Add authentication, TLS, ingress rate limits and access controls before remote multi-user use. Docker restarts the service on process exit; the named volume retains the SQLite snapshots. Do not use multiple workers against the same in-memory feeds.

## Checks
- `/health`: process liveness plus per-market diagnostics; may return 200 with no quotes, deliberately.
- `/ready`: HTTP 200 only when BTC and ETH each have two distinct fresh venues sharing a permitted quote currency, reference FX is available, and storage is writing recently; otherwise HTTP 503. This measures scanner readiness, not arbitrage execution authorization.
- `python scripts/smoke.py --seconds 120`: bounded live-mode verification. Fails on absent fresh coverage, missing recorded history, or incorrect mode; emits JSON diagnostics.
- GitHub Actions **Public feed validation** runs a bounded public-data probe of Kraken, Coinbase, Bitstamp and Bitvavo. Check the artifacts and per-market errors. It does not run the scanner continuously.
- Use `QI_EXCHANGES=kraken,coinbase,bitstamp,bitvavo` to limit markets when running locally. Set `QI_CONFIG` to an alternative configuration file. These are read at startup.
- Exchange location restrictions or access errors must be respected. A failed probe from one host does not imply universal exchange failure.

## Operations
Monitor disk usage, SQLite WAL growth and snapshot rate; 2-second full-depth snapshots can be many GB over 14 days. Snapshots are compressed, retention removes old rows, and the configured minimum free disk threshold stops new writes rather than silently filling the disk. Implement partitioned archival and WAL-aware monitoring before broad deployment. Export safely using SQLite backup, not by copying a live WAL database. Test restore and cold boot. Keep system time synchronized. Observe uptime over a full week; alert on /ready failures, errors, and low disk space. Keep API credentials and data out of public GitHub; no authenticated trading adapter is implemented in this phase.

## Phase 3: durable paper journal

The default configuration enables **hypothetical** continuous paper trading. Every
persisted snapshot and its paper state update commit in one SQLite transaction.
An eligible same-currency route creates a signal; the same route must still
qualify 1–10 seconds later, with a per-asset 10-second signal cooldown. Estimated
fees, reserves, full visible depth, finite synthetic inventory and timestamp
checks apply. No exchange credentials or orders are used. BTC and ETH simulations
have separate hypothetical capital pools and must not be combined as if they
shared one wallet. No automatic transfer or rebalance is simulated.

The backend dashboard exposes the signal/fill/miss journal at `/api/paper?asset=BTC`
(and ETH). Balances, counters and most recent unresolved signal survive restarts.
A changed paper policy or market universe starts a distinct session; the old
session stays in the database. Demo and live-feed sessions never mix. Event history
is pruned with snapshot retention; the cumulative counters and balances persist.
Set `paper.enabled` to false to disable the simulation. Real execution is always disabled.

The broader market configuration includes GBP, CAD and AUD alongside the existing
regional exchanges. Availability is determined at runtime, never assumed; currency
normalization depends on ECB coverage. The global CI observation reports fresh
markets and failures from its runner location, not universal access.

Deploy on a dedicated always-on computer (including a home mini-PC) or VM using
the earlier Docker instructions. The existing browser-only hosted dashboard
continues to provide its original live ticker view independently; it cannot
display the local paper journal until an authenticated backend is deployed.
