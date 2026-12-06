"""Pure deterministic scanner. Monetary calculations use Decimal."""
from decimal import Decimal as D
from itertools import permutations
import math
from market_data import positive_number

def dec(x): return D(str(x))

def walk(levels, amount):
    remaining, total = dec(amount), D(0)
    for price, quantity in levels:
        try: p, q = positive_number(price), positive_number(quantity)
        except ValueError: return None
        filled = min(q, remaining)
        total += filled*p
        remaining -= filled
        if remaining <= 0: return total
    return None

def fresh(book, now, config):
    try:
        return (0 <= now-book["received"] <= config["max_age_seconds"] and
                (book.get("source_ts") is None or
                 -2 <= now-book["source_ts"] <= config["max_age_seconds"]) and
                book["bids"] and book["asks"] and
                positive_number(book["bids"][0][0]) < positive_number(book["asks"][0][0]))
    except (ValueError, KeyError, TypeError, ArithmeticError): return False

def rate(currency, fx, now):
    # ECB rates are quote currency units per EUR. They are indicative only.
    rates = fx.get("rates",{})
    if currency == "USD": return D(1)
    if not 0<=now-fx.get("received",0)<=96*3600 or currency not in rates or "USD" not in rates:
        return None
    try: return positive_number(rates["USD"])/positive_number(rates[currency])
    except ValueError: return None

def calculate(books, fx, now, config, asset, amount=None):
    qty = dec(amount if amount is not None else config["size"][asset])
    if not qty.is_finite() or qty <= 0: raise ValueError("positive finite size required")
    rows, routes = [], []
    selected = []
    for b in books:
        if b["asset"] != asset: continue
        q = b["quote"]; r = rate(q,fx,now); eur = rate("EUR",fx,now)
        ok = bool(fresh(b,now,config))
        if not b.get("bids") or not b.get("asks"): continue
        try: bid, ask = positive_number(b["bids"][0][0]), positive_number(b["asks"][0][0])
        except (ValueError,IndexError,TypeError): continue
        mid = (bid+ask)/2
        row = dict(exchange=b["exchange"], quote=q, native=float(mid), bid=float(bid),
                   ask=float(ask), usd=float(mid*r) if r else None,
                   eur=float(mid*r/eur) if r and eur else None,
                   fx_usd=float(r) if r else None, fx_eur=float(r/eur) if r and eur else None,
                   quantity=float(qty), age=round(max(0,now-b["received"]),2),
                   fresh=ok, feed=b.get("feed","unknown"), source_ts=b.get("source_ts"))
        rows.append(row)
        if ok and r: selected.append((b,r))
    usd = [r["usd"] for r in rows if r["fresh"] and r["usd"] is not None]
    spread = (max(usd)/min(usd)-1)*100 if len(usd)>1 and min(usd)>0 else None
    fees = config["fee_bps_by_exchange"]; fallback = config["fee_bps_estimate"]
    for (buy, br),(sell,sr) in permutations(selected,2):
        if buy["exchange"] == sell["exchange"]: continue
        if abs(buy["received"]-sell["received"]) > config["max_skew_seconds"]: continue
        cost_native=walk(buy["asks"],qty); proceeds_native=walk(sell["bids"],qty)
        if cost_native is None or proceeds_native is None: continue
        cost, proceeds=cost_native*br, proceeds_native*sr
        fb,fs = dec(fees.get(buy["exchange"],fallback))/10000,dec(fees.get(sell["exchange"],fallback))/10000
        gross = (proceeds/cost-1)*100
        extras=dec(config["buffer_bps"]+config["rebalance_bps_estimate"])/10000*cost
        net=proceeds*(1-fs)-cost*(1+fb)-extras
        net_pct=net/cost*100
        if gross <= 0: continue
        same=buy["quote"]==sell["quote"] and buy["quote"] in config["currency_trade_allowlist"]
        verified_fees=buy["exchange"] in fees and sell["exchange"] in fees
        allowed=buy["exchange"] in config["trade_exchange_allowlist"] and sell["exchange"] in config["trade_exchange_allowlist"]
        # Inventory map is manually configured, not verified balances. Never signals actual executable status.
        inv=config.get("inventory",{})
        funded=(dec(inv.get(buy["exchange"],{}).get(buy["quote"],0))>=cost_native*(1+fb)
                and dec(inv.get(sell["exchange"],{}).get(asset,0))>=qty)
        age=max(now-buy["received"],now-sell["received"])
        has_ts=buy.get("source_ts") is not None and sell.get("source_ts") is not None
        ws=buy.get("feed")=="ws" and sell.get("feed")=="ws"
        freshness=max(0,1-age/config["max_age_seconds"])
        # Heuristic, NOT statistical probability of profitable execution.
        score=round(25*freshness+20+15*same+10*verified_fees+10*funded+10*allowed+5*has_ts+5*ws)
        state="paper candidate" if same and net_pct*100>=config["min_net_bps"] else "indicative"
        if not same: state="FX indicative only"
        routes.append(dict(buy=buy["exchange"],sell=sell["exchange"],buy_quote=buy["quote"],
            sell_quote=sell["quote"],asset=asset,quantity=float(qty),buy_usd=float(cost),
            sell_usd=float(proceeds),gross_pct=float(gross),net_pct=float(net_pct),
            net_usd=float(net),score=score,status=state,fee_estimate=not verified_fees,
            inventory_configured=funded,trade_allowed=allowed))
    return {"asset":asset,"quantity":float(qty),"spread_pct":spread,"prices":sorted(rows,key=lambda r:(r["usd"] is None,r["usd"] or 0)),
            "routes":sorted(routes,key=lambda r:r["net_pct"],reverse=True)}
