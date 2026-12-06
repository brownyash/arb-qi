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
