"""Deterministic, EUR-only, pre-funded IOC replay. No network or live order interfaces."""
from collections import Counter, deque
from decimal import Decimal as D
from itertools import permutations
from engine import dec, fresh
from market_data import positive_number

ZERO=D(0)
BPS=D(10000)
DEFAULTS={
    "venues":["kraken","coinbase","bitstamp","bitvavo"],
    "starting_eur":5000,"starting_btc":0.05,"starting_eth":0.5,
    "buy_delay_seconds":1,"sell_delay_seconds":2,"deadline_seconds":8,
    "limit_bps":5,"recovery_limit_bps":100,"cooldown_seconds":5,
    "minimum_net_bps":10,"depth_fraction":0.75,"rebalance_fixed_eur":2,"rebalance_fiat_fixed_eur":1,
}
def config_for(config):
    p={**DEFAULTS,**config.get("prefunded",{})}
    for k in ("starting_eur","starting_btc","starting_eth","buy_delay_seconds","sell_delay_seconds",
              "deadline_seconds","limit_bps","recovery_limit_bps","cooldown_seconds","minimum_net_bps",
              "depth_fraction","rebalance_fixed_eur","rebalance_fiat_fixed_eur"):
        p[k]=dec(p[k])
        if not p[k].is_finite() or p[k]<0:raise ValueError("Invalid prefunded parameter "+k)
    if not ZERO<p["depth_fraction"]<=1 or not ZERO<p["deadline_seconds"]<=30:
        raise ValueError("Invalid depth or deadline")
    if max(p["buy_delay_seconds"],p["sell_delay_seconds"])>p["deadline_seconds"] or min(p["buy_delay_seconds"],p["sell_delay_seconds"])<=0:
        raise ValueError("Delays must be positive and within deadline")
    if max(p["limit_bps"],p["recovery_limit_bps"])>=BPS:raise ValueError("Invalid limit")
    p["venues"]=list(dict.fromkeys(v for v in p["venues"] if v in config["markets"]))
    return p

def take(book,side,qty,limit=None,fraction=D(1)):
    """Walk only price levels within a limit; apply conservative visible-depth haircut."""
    filled=total=ZERO; worst=None
    if not book or qty<=0:return filled,total,worst
    levels=book["asks" if side=="buy" else "bids"]
    for raw in levels:
        try: price,available=positive_number(raw[0]),positive_number(raw[1])*fraction
        except (ValueError,IndexError,TypeError):return ZERO,ZERO,None
        if limit is not None and (price>limit if side=="buy" else price<limit):break
        q=min(qty-filled,available)
        if q<=0:break
        filled+=q;total+=q*price;worst=price
        if filled==qty:break
    return filled,total,worst

class PrefundedReplay:
    def __init__(self,config):
        self.cfg=config;self.p=config_for(config)
        self.wallets={v:{"EUR":self.p["starting_eur"],**{
            a:self.p["starting_"+a.lower()] for a in ("BTC","ETH")
            if a+"/EUR" in config["markets"][v]}} for v in self.p["venues"]}
        self.initial={v:w.copy() for v,w in self.wallets.items()}
        self.counts=Counter();self.events=deque(maxlen=100)
        self.pending=None;self.exposure=None;self.last_ts=None;self.last_signal=None
        self.net_cash=ZERO;self.fees=ZERO;self.reserve=ZERO;self.buffer=ZERO;self.matched_spread=ZERO
        self.marks={};self.first_ts=None;self.frames=0
        self.route_counts=Counter()

    def fee(self,v):
        fee=dec(self.cfg["fee_bps_by_exchange"].get(v,self.cfg["fee_bps_estimate"]))/BPS
        if not ZERO<=fee<1:raise ValueError("Invalid fee")
        return fee

    def log(self,ts,kind,**kw):
        self.counts[kind]+=1;self.events.append({"ts":ts,"kind":kind,**kw})

    def books(self,books,ts):
        result={}
        for b in books:
            if b.get("exchange") in self.wallets and b.get("quote")=="EUR" and b.get("asset") in self.wallets[b["exchange"]] and fresh(b,ts,self.cfg):
                key=(b["exchange"],b["asset"])
                if key not in result or b["received"]>result[key]["received"]:result[key]=b
        return result

    def inventory_deviation(self,v,a,delta):
        return abs(self.wallets[v][a]+delta-self.initial[v][a])-abs(self.wallets[v][a]-self.initial[v][a])

    def select(self,books,ts):
        candidates=[]
        for a in ("BTC","ETH"):
            q=dec(self.cfg["size"][a])
            if not q.is_finite() or q<=0:raise ValueError("Invalid size")
            for buy,sell in permutations(self.wallets,2):
                b,s=books.get((buy,a)),books.get((sell,a))
                if not b or not s or abs(b["received"]-s["received"])>self.cfg["max_skew_seconds"]:continue
                if b.get("source_ts") is not None and s.get("source_ts") is not None and abs(b["source_ts"]-s["source_ts"])>self.cfg["max_skew_seconds"]:continue
                bq,cost,bw=take(b,"buy",q,fraction=self.p["depth_fraction"])
                sq,proceeds,sw=take(s,"sell",q,fraction=self.p["depth_fraction"])
                if bq!=q or sq!=q:continue
                bl=bw*(1+self.p["limit_bps"]/BPS);sl=sw*(1-self.p["limit_bps"]/BPS)
                # Check worst-case limit execution rather than just the currently displayed spread.
                worst_cost=q*bl;worst_proceeds=q*sl
                reserve=worst_cost*dec(self.cfg["rebalance_bps_estimate"]+self.cfg["buffer_bps"])/BPS
                net=worst_proceeds*(1-self.fee(sell))-worst_cost*(1+self.fee(buy))-reserve
                if net<=0 or net/worst_cost*BPS<self.p["minimum_net_bps"]:continue
                if self.wallets[buy]["EUR"]<worst_cost*(1+self.fee(buy)) or self.wallets[sell][a]<q:
                    self.counts["inventory_rejections"]+=1;continue
                delta=self.inventory_deviation(buy,a,q)+self.inventory_deviation(sell,a,-q)
                candidates.append((net,-delta,{"asset":a,"qty":q,"signal_ts":ts,
                    "restoring_inventory":delta<0,"estimated_net":net,
                    "legs":{"buy":{"venue":buy,"limit":bl,"received":b["received"],"source_ts":b.get("source_ts"),"due":ts+float(self.p["buy_delay_seconds"]),"result":None},
                            "sell":{"venue":sell,"limit":sl,"received":s["received"],"source_ts":s.get("source_ts"),"due":ts+float(self.p["sell_delay_seconds"]),"result":None}}}))
        return max(candidates,key=lambda c:(c[0],c[1]))[2] if candidates else None

    def fill(self,v,a,side,qty,limit,b):
        w=self.wallets[v];f=self.fee(v)
        # Worst-case limit is a hard affordability bound.
        q=min(qty,w["EUR"]/(limit*(1+f))) if side=="buy" else min(qty,w[a])
        filled,gross,_=take(b,side,q,limit,self.p["depth_fraction"])
        fee=gross*f
        cash=-(gross+fee) if side=="buy" else gross-fee
        w["EUR"]+=cash;w[a]+=filled if side=="buy" else -filled
        self.net_cash+=cash;self.fees+=fee
        return {"filled":filled,"gross":gross,"fee":fee,"cash":cash}

    def step(self,ts,raw):
        if self.last_ts is not None and ts<=self.last_ts:return
        self.last_ts=ts;self.frames+=1
        if self.first_ts is None:self.first_ts=ts
        books=self.books(raw,ts)
        self.marks={}
        for a in ("BTC","ETH"):
            mids=sorted((dec(b["bids"][0][0])+dec(b["asks"][0][0]))/2 for (v,asset),b in books.items() if asset==a)
            if mids:self.marks[a]=mids[len(mids)//2]
        if self.exposure:
            e=self.exposure;b=books.get((e["venue"],e["asset"]))
            if b and b["received"]>e["last_received"] and ts>e["created"] and (e["last_source"] is None or b.get("source_ts") is None or b["source_ts"]>e["last_source"]):
                e["last_received"]=b["received"];e["last_source"]=b.get("source_ts")
                r=self.fill(e["venue"],e["asset"],e["side"],e["remaining"],e["limit"],b)
                e["remaining"]-=r["filled"]
                if r["filled"]:self.log(ts,"recovery_fill",venue=e["venue"],asset=e["asset"],side=e["side"],qty=r["filled"],cash=r["cash"])
                if e["remaining"]==0:self.log(ts,"recovered");self.exposure=None
            return  # never open a fresh trade while recovering
        if self.pending:
            p=self.pending;a=p["asset"]
            for side,leg in p["legs"].items():
                if leg["result"] is not None or ts<leg["due"]:continue
                b=books.get((leg["venue"],a))
                if ts-p["signal_ts"]>float(self.p["deadline_seconds"]) or not b or b["received"]<=leg["received"] or (leg["source_ts"] is not None and b.get("source_ts") is not None and b["source_ts"]<=leg["source_ts"]):
                    r={"filled":ZERO,"gross":ZERO,"fee":ZERO,"cash":ZERO}
                else:r=self.fill(leg["venue"],a,side,p["qty"],leg["limit"],b)
                leg["result"]=r
                self.log(ts,"leg",side=side,venue=leg["venue"],asset=a,qty=r["filled"],cash=r["cash"])
            if all(l["result"] is not None for l in p["legs"].values()):
                buy=p["legs"]["buy"];sell=p["legs"]["sell"];br=buy["result"];sr=sell["result"]
                matched=min(br["filled"],sr["filled"])
                if matched:
                    matched_cost=(br["gross"]+br["fee"])*matched/br["filled"]
                    matched_credit=(sr["gross"]-sr["fee"])*matched/sr["filled"]
                    self.matched_spread+=matched_credit-matched_cost
                    self.reserve+=br["gross"]*matched/br["filled"]*dec(self.cfg["buffer_bps"]+self.cfg["rebalance_bps_estimate"])/BPS
                    self.buffer+=br["gross"]*matched/br["filled"]*dec(self.cfg["buffer_bps"])/BPS
                    self.route_counts[f'{buy["venue"]} → {sell["venue"]} {a}']+=1
                    if p["restoring_inventory"]:self.counts["inventory_restoring_pairs"]+=1
                if br["filled"]==sr["filled"]:
                    self.log(ts,"paired_full" if matched==p["qty"] else "paired_partial" if matched else "no_fill",asset=a,matched=matched)
                else:
                    side="sell" if br["filled"]>sr["filled"] else "buy"
                    leg=buy if side=="sell" else sell
                    r=leg["result"];avg=r["gross"]/r["filled"]
                    limit=avg*(1-self.p["recovery_limit_bps"]/BPS if side=="sell" else 1+self.p["recovery_limit_bps"]/BPS)
                    self.exposure={"venue":leg["venue"],"asset":a,"side":side,"remaining":abs(br["filled"]-sr["filled"]),
                                   "limit":limit,"created":ts,"last_received":ts,"last_source":books.get((leg["venue"],a),{}).get("source_ts")}
                    self.log(ts,"unmatched",asset=a,quantity=self.exposure["remaining"],recovery_side=side)
                self.pending=None
            return
        if self.last_signal is None or ts-self.last_signal>=float(self.p["cooldown_seconds"]):
            p=self.select(books,ts)
            if p:
                self.pending=p;self.last_signal=ts
                self.log(ts,"signal",asset=p["asset"],buy=p["legs"]["buy"]["venue"],sell=p["legs"]["sell"]["venue"],estimated_net=p["estimated_net"])

    def summary(self):
        def totals(w):return {a:sum((v.get(a,ZERO) for v in w.values()),ZERO) for a in ("EUR","BTC","ETH")}
        start,end=totals(self.initial),totals(self.wallets)
        delta={a:end[a]-start[a] for a in end}
        # A partial unmatched fill has cash flow but not closed profit. Mark only with fresh prices.
        mark_ok=all(not delta[a] or a in self.marks for a in ("BTC","ETH"))
        relative=(delta["EUR"]+sum((delta[a]*self.marks.get(a,ZERO) for a in ("BTC","ETH")),ZERO)) if mark_ok else None
        # Estimate hypothetical transfers needed to restore initial inventory. Never submit them.
        plans=[];fiat_plans=[]
        for a in ("BTC","ETH","EUR"):
            deficits=[(v,self.initial[v][a]-w[a]) for v,w in self.wallets.items() if a in w and w[a]<self.initial[v][a]]
            surpluses=[(v,w[a]-self.initial[v][a]) for v,w in self.wallets.items() if a in w and w[a]>self.initial[v][a]]
            for v,amount in deficits:
                left=amount
                for i,(src,available) in enumerate(surpluses):
                    q=min(left,available)
                    if q<=0:continue
                    (fiat_plans if a=="EUR" else plans).append({"from":src,"to":v,"asset":a,"quantity":q,"estimated_fee_eur":self.p["rebalance_fiat_fixed_eur" if a=="EUR" else "rebalance_fixed_eur"],"status":"indicative; verify settlement path, limits and actual fee"})
                    surpluses[i]=(src,available-q);left-=q
                    if not left:break
        settlement=sum((p["estimated_fee_eur"] for p in plans+fiat_plans),ZERO)
        return {"execution":"disabled","model":"hypothetical EUR spot; shared cash, independently sampled IOC legs, conservative depth haircut; no order/withdrawal API",
                "frames":self.frames,"first_ts":self.first_ts,"last_ts":self.last_ts,"counts":dict(self.counts),
                "pending":self.pending,"unmatched_exposure":self.exposure,"risk_blocked":bool(self.pending or self.exposure),"wallets":self.wallets,"initial":self.initial,
                "inventory_delta":delta,"fees_eur":self.fees,"matched_spread_eur":self.matched_spread,"cash_flow_eur":self.net_cash,
                "estimated_net_vs_baseline_eur":relative-self.reserve if relative is not None else None,
                "risk_and_rebalance_reserve_eur":self.reserve,"coin_rebalance_suggestions":plans,"fiat_rebalance_suggestions":fiat_plans,
                "estimated_rebalance_fee_eur":settlement,"estimated_net_after_rebalance_eur":relative-self.buffer-settlement if relative is not None and not self.pending and not self.exposure else None,
                "route_counts":dict(self.route_counts),"events":list(self.events),
                "limitations":"No queue, actual fees, market impact beyond depth haircut, market precision, exchange outages or settlement simulation; no real execution. Snapshot granularity limits latency estimates. Unmatched inventory is marked against the unchanged starting asset quantities, not closed P&L."}
