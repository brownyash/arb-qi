"""Strict public order-book admission and readiness. Never executes orders."""
from decimal import Decimal, InvalidOperation
import math

def positive_number(value):
    if isinstance(value, bool):
        raise ValueError("boolean market value")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("invalid market value") from exc
    if not result.is_finite() or result <= 0:
        raise ValueError("non-positive or non-finite market value")
    # Reject impossible floats before serializing to JSON.
    if not math.isfinite(float(result)) or float(result) <= 0:
        raise ValueError("market value outside float range")
    return result

def normalized_book(raw, exchange, symbol, received, feed, *, request_seconds=None, depth=20, max_age=5):
    """CCXT unified books must be sorted, positive, finite, uncrossed and nonempty.
    Reject entire snapshots rather than silently repairing malformed feeds.
    """
    def side(name, descending):
        values = raw.get(name)
        if not isinstance(values, (list, tuple)) or not values:
            raise ValueError("missing order-book side")
        levels, previous = [], None
        for entry in values[:depth]:
            if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                raise ValueError("malformed order-book level")
            price, qty = positive_number(entry[0]), positive_number(entry[1])
            if previous is not None and (price >= previous if descending else price <= previous):
                raise ValueError("unsorted or duplicate prices")
            levels.append([float(price), float(qty)])
            previous = price
        return levels
    bids, asks = side("bids", True), side("asks", False)
    if bids[0][0] >= asks[0][0]:
        raise ValueError("locked or crossed order book")
    stamp = raw.get("timestamp")
    if stamp is not None:
        stamp = float(positive_number(stamp)) / 1000
        if not -2 <= received - stamp <= max_age:
            raise ValueError("stale or future exchange timestamp")
    if request_seconds is not None and (not math.isfinite(request_seconds) or request_seconds < 0 or request_seconds > max_age):
        raise ValueError("REST request exceeded freshness budget")
    asset, quote = symbol.split("/")
    return dict(exchange=exchange, asset=asset, quote=quote, received=received,
                source_ts=stamp, bids=bids, asks=asks, feed=feed,
                request_seconds=request_seconds)

def coverage(books, now, config):
    from engine import fresh
    by_market = {}
    for book in books:
        if fresh(book,now,config):
            k = book["asset"]+"/"+book["quote"]
            by_market.setdefault(k,set()).add(book["exchange"])
    counts = {key:sorted(venues) for key,venues in by_market.items()}
    # A global monitor is ready only when every supported asset has a comparable
    # same-quote pair across two venues. This is not execution readiness.
    comparable = {asset:any(len(venues)>=2 and key in
                            {asset+"/"+q for q in config["currency_trade_allowlist"]}
                            for key,venues in counts.items()) for asset in config["size"]}
    return counts, comparable
