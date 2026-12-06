"""Conservative simulated paired fills, never submits real orders."""
from decimal import Decimal as D
from engine import dec, rate
class PaperLedger:
    def __init__(self, config, asset):
        self.asset=asset
        self.cfg=config
        self.balances={}
        # Explicit synthetic starting funds; reset each replay. Not actual inventory.
        for exchange, markets in config["markets"].items():
            currencies={s.split("/")[1] for s in markets if s.startswith(asset+"/")} & {"USD","EUR"}
            if currencies:
                self.balances[exchange]={q:D(10000) for q in currencies}
                self.balances[exchange][asset]=D("0.1") if asset=="BTC" else D("1")
        self.sim_net_usd=D(0)
        self.fills=0
        self.insufficient=0
    def execute(self,r,fx,ts):
        quote=r["buy_quote"]
        if r["status"]!="paper candidate" or quote!=r["sell_quote"] or quote not in {"USD","EUR"}:return False
        buy=self.balances.get(r["buy"],{});sell=self.balances.get(r["sell"],{})
        conversion=rate(quote,fx,ts)
        if not conversion:return False
        cost=dec(r["buy_usd"])/conversion
        net=dec(r["net_usd"])/conversion
        qty=dec(r["quantity"])
        fee=dec(self.cfg["fee_bps_by_exchange"].get(r["buy"],self.cfg["fee_bps_estimate"]))/10000
        debit=cost*(1+fee)
        # Net already includes both trading fees and reserve; reserve deducted from sell proceeds.
        credit=debit+net
        if net<=0 or credit<=0:return False
        if buy.get(quote,0)<debit or sell.get(self.asset,0)<qty:
            self.insufficient+=1;return False
        buy[quote]-=debit;buy[self.asset]+=qty
        sell[self.asset]-=qty;sell[quote]=sell.get(quote,D(0))+credit
        self.sim_net_usd+=dec(r["net_usd"]);self.fills+=1
        return True
    def summary(self):
        return {"paper_fills":self.fills,"paper_net_usd":float(self.sim_net_usd),
                "paper_inventory_rejections":self.insufficient,
                "paper_starting_inventory":"10,000 per supported USD/EUR wallet; 0.1 BTC or 1 ETH per venue; no automatic rebalance",
                "paper_assumption":"simultaneous full fills at next snapshot, estimated fees and reserve, no queue or partial-fill risk; not realized P&L"}
