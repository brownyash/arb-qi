# Experimental inventory-based arbitrage

**Feature branch only.** No authenticated exchange endpoints, credentials, funds,
orders or withdrawals. The earlier continuous paper ledger and live dashboard
remain unchanged in main. The experimental endpoint is read-only and resets
its hypothetical wallets at the beginning of each replay.

## Scope and reference allocation

EUR spot on Kraken, Coinbase, Bitstamp and Bitvavo, restricted to available
configured BTC/EUR and ETH/EUR pairs. Both assets share one EUR wallet per
venue. Each venue starts with EUR 5,000, 0.05 BTC and 0.5 ETH where configured.
These are fictional starting balances and not a suggested allocation. Tune
the amounts under `prefunded` in config.json. The existing strategy size,
estimated venue fees, buffer, and rebalancing reserve are used. No FX trades,
borrow, leverage, derivatives or cross-currency settlement are modeled.

## Event model

1. On a fresh synchronized snapshot, enumerate same-EUR routes at configured
   sizes; walk the visible book with a configurable depth haircut (default 75%).
   Require positive worst-case limit edge after both estimated taker fees and
   a reserve, sufficient cash and coin, and a minimum net threshold.
2. Select the largest estimated net euro edge; tie-break on less coin inventory
   deviation from starting balances. Keep only one active pair across assets.
3. Build independent marketable limit orders with simulated buy/sell arrival
   delays of 1s/2s, respectively. At the first later sampled observation after
   each delay, consume only fresh, newly observed levels inside the fixed
   limit. Treat unavailable, repeated, stale or late snapshots as zero fills.
   Fill quantity may be zero, partial, or full. No queue or hidden liquidity.
4. Debit actual simulated notional and fee; credit actual simulated coins or
   EUR. Never overspend a wallet. If amounts differ, block new pairs and
   attempt a bounded unwind on the venue with the unmatched fill using
   subsequent fresh snapshots. If the price limit or funds prevent closing
   exposure, keep it open and blocked rather than invent an exit.
5. A naturally profitable reverse trade can restore inventory. Estimate a
   hypothetical restoration plan from coin and EUR wallet deficits and
   surpluses; model fixed fees per transfer. This is not a verified settlement
   route and does not move money. Reserve-based net and hypothetical
   end-of-window restoration scenario are reported separately to avoid double
   counting. Both may be negative.
6. Report matched spread after trading fees, cash flow, inventory deltas,
   relative marked value versus the unchanged initial coin quantities,
   estimated reserve, illustrative restoration costs, unresolved exposures,
   per-route counts and recent events. Do not equate cash flow with P&L.
   Absolute portfolio mark-to-market includes directional crypto risk; this
   relative metric isolates differences versus holding the initial inventory.
   A pending/unmatched position is not closed profit.

## Run

Use the local server as usual, then select **Experimental · pre-funded arbitrage**
in the backend dashboard or request `GET /api/prefunded/replay?minutes=60`.
Replay is bounded to 1–360 minutes, up to 15,000 frames, from the current
demo/live snapshot partition. No previous paper state is mutated. A fresh
installation cannot backtest a time period before it has recorded data.

```sh
python -m unittest discover -s tests -v
QI_DEMO=1 python server.py
```

## Verification gate before any merge

- [x] Deterministic full-pair, reverse-pair, partial fill, one-sided failure,
  bounded unwind, stale quote, expiry, shared funding, fee, and inventory tests.
- [ ] Observe at least seven days of recorded live books; compare latency
  scenarios, fee tiers and depth haircuts; report total signals, independent
  per-leg fill estimates, adverse recovery, blocked inventory and net results.
- [ ] Verify actual account/trading eligibility, fee tier, lot/price precision,
  order types, settlement network, minimums, fees and local rules per venue.
- [ ] Validate simulator against exchange sandbox or separately authorized
  small controlled tests; compare lag, actual fills, rejects and costs.
- [ ] Obtain review and approval before merging; separately design and approve
  any authenticated execution adapter.

Snapshot resolution (~2s) cannot establish subsecond execution probability;
a replay may miss opportunities and underestimate fills or losses. Snapshot
order-book liquidity is not guaranteed available. No profitability claim is
made; this is a research simulator.
