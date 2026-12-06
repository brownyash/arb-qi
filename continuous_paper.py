"""Durable, hypothetical signal and fill journal. No authenticated exchange methods."""
import hashlib
import json
from engine import calculate, dec
from paper import PaperLedger

def session_key(config):
    relevant = {k:config[k] for k in ("markets","size","fee_bps_estimate",
        "fee_bps_by_exchange","buffer_bps","rebalance_bps_estimate","min_net_bps",
        "max_age_seconds","max_skew_seconds","currency_trade_allowlist")}
    relevant["paper"] = config["paper"]
    return hashlib.sha256(json.dumps(relevant,sort_keys=True).encode()).hexdigest()[:24]

def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS paper_state (
        session TEXT NOT NULL, demo INTEGER NOT NULL, asset TEXT NOT NULL,
        frame_id INTEGER NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(session,demo,asset))""")
    c.execute("""CREATE TABLE IF NOT EXISTS paper_events (
        id INTEGER PRIMARY KEY, session TEXT NOT NULL, demo INTEGER NOT NULL,
        asset TEXT NOT NULL, frame_id INTEGER NOT NULL, ts REAL NOT NULL,
        kind TEXT NOT NULL, payload TEXT NOT NULL,
        UNIQUE(session,demo,asset,frame_id,kind))""")
    c.execute("CREATE INDEX IF NOT EXISTS ix_paper_events ON paper_events(session,demo,asset,id)")

def _ledger(config,asset,old=None):
    p=PaperLedger(config,asset)
    if old:
        p.balances={venue:{currency:dec(v) for currency,v in wallet.items()}
                    for venue,wallet in old["balances"].items()}
        p.sim_net_usd=dec(old["net_usd"])
        p.fills=old["fills"]
        p.insufficient=old["insufficient"]
    return p

def _serialize(p):
    return {"balances":{venue:{currency:str(v) for currency,v in wallet.items()}
                        for venue,wallet in p.balances.items()},
            "net_usd":str(p.sim_net_usd),"fills":p.fills,"insufficient":p.insufficient}

def _key(route):
    return [route[k] for k in ("buy","sell","buy_quote","sell_quote")]

def process_frame(c,frame_id,ts,books,fx,config,demo):
    """Call inside a transaction after inserting snapshot; commit alongside frame."""
    if not config.get("paper",{}).get("enabled"):return
    session=session_key(config)
    settings=config["paper"]
    for asset in config["size"]:
        row=c.execute("SELECT frame_id,payload FROM paper_state WHERE session=? AND demo=? AND asset=?",
                      (session,int(demo),asset)).fetchone()
        if row and frame_id<=row[0]:continue
        state=json.loads(row[1]) if row else {"pending":None,"signals":0,"misses":0,
            "last_signal":None,"last_ts":None,"ledger":None}
        # Wall-clock rollback cannot cause a simulated fill.
        if state["last_ts"] is not None and ts<=state["last_ts"]:continue
        ledger=_ledger(config,asset,state["ledger"])
        def event(kind,payload):
            c.execute("INSERT INTO paper_events(session,demo,asset,frame_id,ts,kind,payload) VALUES (?,?,?,?,?,?,?)",
                      (session,int(demo),asset,frame_id,ts,kind,json.dumps(payload,allow_nan=False)))
        routes=[r for r in calculate(books,fx,ts,config,asset)["routes"]
                if r["status"]=="paper candidate"]
        pending=state["pending"]
        if pending and ts-pending["ts"]>=settings["min_delay_seconds"]:
            route=next((r for r in routes if _key(r)==pending["key"]),None)
            if ts-pending["ts"]>settings["max_delay_seconds"] or not route:
                state["misses"]+=1
                event("miss",{"signal":pending,"reason":"expired or edge/depth disappeared"})
            elif ledger.execute(route,fx,ts):
                event("fill",{"signal":pending,"route":route,"delay_seconds":ts-pending["ts"]})
            else:
                state["misses"]+=1
                event("miss",{"signal":pending,"reason":"paper inventory or settlement check failed"})
            state["pending"]=None
        if not state["pending"] and (state["last_signal"] is None or ts-state["last_signal"]>=settings["cooldown_seconds"]):
            if routes:
                r=routes[0]
                state["pending"]={"ts":ts,"key":_key(r),"net_pct":r["net_pct"]}
                state["signals"]+=1
                state["last_signal"]=ts
                event("signal",{"route":r})
        state["last_ts"]=ts
        state["ledger"]=_serialize(ledger)
        c.execute("""INSERT INTO paper_state(session,demo,asset,frame_id,payload) VALUES (?,?,?,?,?)
            ON CONFLICT(session,demo,asset) DO UPDATE SET frame_id=excluded.frame_id,payload=excluded.payload""",
            (session,int(demo),asset,frame_id,json.dumps(state,allow_nan=False)))
    # Events are bounded by the same retention period as snapshots; counters and balances persist.
    c.execute("DELETE FROM paper_events WHERE ts<?",(ts-config["retention_days"]*86400,))

def report(c,config,demo,asset,limit=25):
    if not config.get("paper",{}).get("enabled"):
        return {"enabled":False,"demo":demo,"asset":asset,"execution":"disabled"}
    session=session_key(config)
    row=c.execute("SELECT frame_id,payload FROM paper_state WHERE session=? AND demo=? AND asset=?",
                  (session,int(demo),asset)).fetchone()
    state=json.loads(row[1]) if row else None
    events=[{"id":e[0],"ts":e[1],"kind":e[2],**json.loads(e[3])} for e in c.execute(
        "SELECT id,ts,kind,payload FROM paper_events WHERE session=? AND demo=? AND asset=? ORDER BY id DESC LIMIT ?",
        (session,int(demo),asset,limit))]
    ledger=_ledger(config,asset,state["ledger"] if state else None)
    return {"enabled":True,"demo":demo,"asset":asset,"session":session,
            "execution":"disabled","state":state,"events":events,
            "summary":ledger.summary(),"model":"Independent synthetic inventory per asset; no real funds or fills."}
