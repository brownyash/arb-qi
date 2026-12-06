import argparse, asyncio, json, logging, os, sqlite3, time, urllib.request, xml.etree.ElementTree as ET
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import FileResponse
from engine import calculate
from paper import PaperLedger

ROOT=Path(__file__).parent
CONFIG=json.loads((ROOT/"config.json").read_text())
DB=Path(os.getenv("QI_DB","data/snapshots.db"))
BOOKS={}; HEALTH={}; FX={}; DEMO=os.getenv("QI_DEMO")=="1"
logging.basicConfig(level=logging.INFO)
log=logging.getLogger("qi")

def db():
    DB.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB,timeout=5)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY, ts REAL NOT NULL, demo INTEGER NOT NULL, payload TEXT NOT NULL)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_snapshots ON snapshots(demo,ts)")
    return c

def save(now, books, fx):
    with db() as c:
        c.execute("INSERT INTO snapshots(ts,demo,payload) VALUES (?,?,?)",(now,int(DEMO),json.dumps({"books":books,"fx":fx})))
        c.execute("DELETE FROM snapshots WHERE ts < ?",(now-CONFIG["retention_days"]*86400,))

def fx_request():
    url="https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
    with urllib.request.urlopen(url,timeout=10) as resp: root=ET.fromstring(resp.read())
    day=next(n.attrib["time"] for n in root.iter() if "time" in n.attrib)
    from datetime import datetime,timezone
    timestamp=datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()
    return {"rates":{"EUR":1,**{n.attrib["currency"]:float(n.attrib["rate"]) for n in root.iter() if "currency" in n.attrib}},
            "date":day,"received":timestamp,"source":"ECB daily reference (indicative)"}

async def fx_task():
    while True:
        try: FX.update(await asyncio.to_thread(fx_request))
        except Exception as e: log.warning("FX unavailable: %s",type(e).__name__)
        await asyncio.sleep(900)

async def exchange_task(name,symbols):
    import ccxt.pro as ccxt
    ex=None
    try:
        ex=getattr(ccxt,name)({"enableRateLimit":True,"timeout":10000})
        await ex.load_markets()
        async def watch(symbol):
            asset,quote=symbol.split("/")
            market=ex.markets.get(symbol,{})
            k=name+":"+symbol
            if not market.get("spot") or market.get("active") is False:
                HEALTH[k]="unsupported / inactive"; return
            failures=0
            while True:
                try:
                    ws=bool(ex.has.get("watchOrderBook"))
                    if ws: raw=await asyncio.wait_for(ex.watch_order_book(symbol),timeout=30)
                    else: raw=await asyncio.wait_for(ex.fetch_order_book(symbol),timeout=15)
                    stamp=raw.get("timestamp")
                    BOOKS[k]={"exchange":name,"asset":asset,"quote":quote,"received":time.time(),
                        "source_ts":stamp/1000 if stamp is not None else None,
                        "bids": [list(x[:2]) for x in raw["bids"][:20]],
                        "asks": [list(x[:2]) for x in raw["asks"][:20]],"feed":"ws" if ws else "rest"}
                    HEALTH[k]="connected"; failures=0
                    if not ws: await asyncio.sleep(3)
                except asyncio.CancelledError: raise
                except Exception as e:
                    BOOKS.pop(k,None); failures+=1; HEALTH[k]="retry: "+type(e).__name__
                    await asyncio.sleep(min(60,2**min(failures,6)))
        await asyncio.gather(*(watch(s) for s in symbols))
    except asyncio.CancelledError: raise
    except Exception as e:
        HEALTH[name]="adapter unavailable: "+type(e).__name__
        log.warning("%s: %s",name,type(e).__name__)
    finally:
        if ex: await ex.close()

async def supervise(name,symbols):
    while True:
        await exchange_task(name,symbols)
        await asyncio.sleep(60)

async def demo_task():
    import math
    FX.update({"rates":{"EUR":1,"USD":1.10,"JPY":165,"KRW":1500,"AUD":1.65,"MXN":20,"ZAR":19,"INR":95},
               "received":time.time(),"date":"synthetic","source":"DEMO: invented rates"})
    while True:
        now=time.time()
        for i,(name,symbols) in enumerate(CONFIG["markets"].items()):
            for symbol in symbols:
                asset,q=symbol.split("/")
                if q not in FX["rates"]: continue
                price=(90000 if asset=="BTC" else 3100)*(1+0.0015*i+0.002*math.sin(now/8+i))*FX["rates"][q]/1.10
                k=name+":"+symbol
                BOOKS[k]={"exchange":name,"asset":asset,"quote":q,"received":now,"source_ts":now,
                    "bids":[[price*.9995,0.4],[price*.999,2]],"asks":[[price*1.0005,.4],[price*1.001,2]],"feed":"demo"}
                HEALTH[k]="synthetic"
        await asyncio.sleep(1)

async def record_task():
    while True:
        if BOOKS:
            try: await asyncio.to_thread(save,time.time(),list(BOOKS.values()),dict(FX))
            except Exception: log.exception("snapshot write failed")
        await asyncio.sleep(CONFIG["snapshot_seconds"])

@asynccontextmanager
async def lifespan(app):
    if not DEMO:
        import ccxt.pro
    tasks=[asyncio.create_task(record_task())]
    if DEMO: tasks.append(asyncio.create_task(demo_task()))
    else:
        tasks.append(asyncio.create_task(fx_task()))
        tasks.extend(asyncio.create_task(supervise(n,s)) for n,s in CONFIG["markets"].items())
    yield
    for t in tasks:t.cancel()
    await asyncio.gather(*tasks,return_exceptions=True)

app=FastAPI(title="Qi Arbitrage",lifespan=lifespan)

@app.get("/")
def index():return FileResponse(ROOT/"static/index.html")
@app.get("/api/scan")
async def scan(asset:str="BTC",size:float=Query(0,ge=0,le=100)):
    if asset not in CONFIG["size"]: raise HTTPException(400,"Unsupported asset")
    now=time.time()
    result=calculate(list(BOOKS.values()),dict(FX),now,CONFIG,asset,size or None)
    result.update({"demo":DEMO,"as_of":now,"health":dict(HEALTH),"fx_source":FX.get("source","Unavailable"),"fx_date":FX.get("date"),"execution":"disabled"})
    return result

@app.get("/api/replay")
def replay(asset:str="BTC",minutes:int=Query(60,ge=1,le=1440),size:float=Query(0,ge=0,le=100),min_bps:float=Query(10,ge=0,le=1000)):
    if asset not in CONFIG["size"]:raise HTTPException(400,"Unsupported asset")
    with db() as c:
        frames=c.execute("SELECT ts,payload FROM snapshots WHERE demo=? AND ts>=? ORDER BY ts LIMIT 45000",(int(DEMO),time.time()-minutes*60)).fetchall()
    # Signal at t, evaluate the same route at a later snapshot; no fill or cumulative P&L claims.
    ledger=PaperLedger(CONFIG,asset)
    prev=None; signals=survived=0; misses=0; edges=[]; last_signal=0
    for ts,payload in frames:
        frame=json.loads(payload); routes=calculate(frame["books"],frame["fx"],ts,CONFIG,asset,size or None)["routes"]
        same=[r for r in routes if r["status"]=="paper candidate"]
        if prev and ts-prev[0]>=1:
            key=prev[1]; current=next((r for r in same if (r["buy"],r["sell"],r["buy_quote"],r["sell_quote"])==key),None)
            if ts-prev[0]>10 or current is None: misses+=1
            elif current["net_pct"]*100>=min_bps:
                survived+=1;edges.append(current["net_pct"]);ledger.execute(current,frame["fx"],ts)
            else: misses+=1
            prev=None
        if prev is None and ts-last_signal>=10:
            best=next((r for r in same if r["net_pct"]*100>=min_bps),None)
            if best:
                prev=(ts,(best["buy"],best["sell"],best["buy_quote"],best["sell_quote"]))
                signals+=1; last_signal=ts
    return {"demo":DEMO,"frames":len(frames),"signals":signals,"survived":survived,"misses":misses,
            "pending":int(prev is not None),"mean_surviving_net_pct":sum(edges)/len(edges) if edges else None,
            "method":"next snapshot (>=1s, <=10s); 10s cooldown; simulated paired fills only",**ledger.summary()}

@app.get("/health")
async def health():return {"demo":DEMO,"books":len(BOOKS),"feeds":dict(HEALTH)}

if __name__=="__main__":
    import uvicorn
    uvicorn.run(app,host="127.0.0.1",port=8000)
