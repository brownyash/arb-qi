import asyncio, json, logging, os, shutil, sqlite3, time, urllib.request, xml.etree.ElementTree as ET, zlib
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from engine import calculate
from paper import PaperLedger
from prefunded import PrefundedReplay
from continuous_paper import schema as paper_schema, process_frame, report as paper_report
from market_data import normalized_book, coverage

ROOT=Path(__file__).parent
CONFIG=json.loads(Path(os.getenv("QI_CONFIG",str(ROOT/"config.json"))).read_text())
if os.getenv("QI_EXCHANGES"):
    requested={name.strip() for name in os.environ["QI_EXCHANGES"].split(",") if name.strip()}
    unknown=requested-CONFIG["markets"].keys()
    if unknown: raise ValueError("Unknown configured exchanges: "+", ".join(sorted(unknown)))
    CONFIG["markets"]={name:markets for name,markets in CONFIG["markets"].items() if name in requested}
DB=Path(os.getenv("QI_DB","data/snapshots.db"))
BOOKS={}; HEALTH={}; FX={}; STORAGE={"last_write":None,"error":None}; DEMO=os.getenv("QI_DEMO")=="1"
logging.basicConfig(level=logging.INFO)
log=logging.getLogger("qi")

def db():
    DB.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB,timeout=5)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY, ts REAL NOT NULL, demo INTEGER NOT NULL, payload TEXT NOT NULL)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_snapshots ON snapshots(demo,ts)")
    paper_schema(c)
    return c

def save(now, books, fx):
    DB.parent.mkdir(parents=True,exist_ok=True)
    minimum=int(CONFIG.get("min_free_disk_mb",512))*1024*1024
    if shutil.disk_usage(DB.parent).free < minimum:
        raise RuntimeError("snapshot disk free space below configured minimum")
    payload=zlib.compress(json.dumps({"books":books,"fx":fx},separators=(",",":"),allow_nan=False).encode(),level=3)
    c=db()
    try:
        with c:
            cursor=c.execute("INSERT INTO snapshots(ts,demo,payload) VALUES (?,?,?)",(now,int(DEMO),payload))
            process_frame(c,cursor.lastrowid,now,books,fx,CONFIG,DEMO)
            c.execute("DELETE FROM snapshots WHERE ts < ?",(now-CONFIG["retention_days"]*86400,))
    finally:
        c.close()

def decode_snapshot(payload):
    # Old MVP databases have uncompressed JSON strings; new rows have compressed bytes.
    return json.loads(zlib.decompress(payload) if isinstance(payload,bytes) else payload)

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
        try:
            fresh_fx=await asyncio.to_thread(fx_request)
            FX.clear();FX.update(fresh_fx)
        except Exception as e: log.warning("FX unavailable: %s",type(e).__name__)
        await asyncio.sleep(900)

async def exchange_task(name,symbols):
    import ccxt.pro as ccxt_ws
    import ccxt.async_support as ccxt_rest
    ex=None
    keys=[name+":"+symbol for symbol in symbols]
    for k in keys: HEALTH[k]="loading markets"
    try:
        adapter=getattr(ccxt_ws,name,None) or getattr(ccxt_rest,name,None)
        if adapter is None:
            for k in keys: HEALTH[k]="adapter unsupported in installed CCXT"
            return
        ex=adapter({"enableRateLimit":True,"timeout":10000,
                    "options":{"defaultType":"spot"}})
        await asyncio.wait_for(ex.load_markets(),timeout=45)
        async def watch(symbol):
            k=name+":"+symbol
            market=ex.markets.get(symbol,{})
            if not market.get("spot") or market.get("active") is False:
                HEALTH[k]="unsupported / inactive"; return
            failures=0
            ws_failures=0
            next_ws=0
            supports_ws=bool(ex.has.get("watchOrderBook"))
            supports_rest=bool(ex.has.get("fetchOrderBook"))
            if not supports_ws and not supports_rest:
                HEALTH[k]="no public book method";return
            while True:
                ws=supports_ws and (not supports_rest or time.monotonic()>=next_ws)
                try:
                    started=time.monotonic()
                    if ws: raw=await asyncio.wait_for(ex.watch_order_book(symbol),timeout=30)
                    else: raw=await asyncio.wait_for(ex.fetch_order_book(symbol),timeout=15)
                    book=normalized_book(raw,name,symbol,time.time(),"ws" if ws else "rest",
                         request_seconds=None if ws else time.monotonic()-started,
                         max_age=CONFIG["max_age_seconds"])
                    BOOKS[k]=book
                    HEALTH[k]="connected: "+book["feed"]
                    failures=0
                    if ws: ws_failures=0
                    else: await asyncio.sleep(3)
                except asyncio.CancelledError: raise
                except Exception as e:
                    BOOKS.pop(k,None); failures+=1
                    if ws:
                        ws_failures+=1
                        if supports_rest and ws_failures>=2:
                            next_ws=time.monotonic()+60
                            ws_failures=0
                    HEALTH[k]="retry: "+type(e).__name__
                    await asyncio.sleep(min(60,2**min(failures,6)))
        await asyncio.gather(*(watch(s) for s in symbols))
    except asyncio.CancelledError: raise
    except Exception as e:
        for k in keys: HEALTH[k]="adapter unavailable: "+type(e).__name__
        log.warning("%s: %s",name,type(e).__name__)
    finally:
        for k in keys: BOOKS.pop(k,None)
        if ex:
            try: await ex.close()
            except Exception: log.warning("failed to close %s",name)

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
            try:
                now=time.time()
                await asyncio.to_thread(save,now,list(BOOKS.values()),dict(FX))
                STORAGE.update(last_write=now,error=None)
            except Exception as exc:
                STORAGE["error"]=type(exc).__name__
                log.exception("snapshot write failed")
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
    status=health_report()
    result.update({"demo":DEMO,"as_of":now,"health":dict(HEALTH),"fx_source":FX.get("source","Unavailable"),"fx_date":FX.get("date"),"execution":"disabled",
                   "data_ready":status["data_ready"],"comparable_assets":status["comparable_assets"],"storage":status["storage"]})
    return result

@app.get("/api/paper")
def continuous_paper_report(asset:str="BTC",limit:int=Query(25,ge=1,le=100)):
    if asset not in CONFIG["size"]:raise HTTPException(400,"Unsupported asset")
    c=db()
    try: return paper_report(c,CONFIG,DEMO,asset,limit)
    finally: c.close()

@app.get("/api/prefunded/replay")
def prefunded_replay(minutes:int=Query(60,ge=1,le=360)):
    """Independent read-only experimental replay; no effect on continuous paper state."""
    simulation=PrefundedReplay(CONFIG)
    c=db()
    try:
        for ts,payload in c.execute("SELECT ts,payload FROM snapshots WHERE demo=? AND ts>=? ORDER BY ts,id LIMIT 15000",
                                   (int(DEMO),time.time()-minutes*60)):
            simulation.step(ts,decode_snapshot(payload)["books"])
    finally:c.close()
    return {"demo":DEMO,"window_minutes":minutes,**simulation.summary()}

@app.get("/api/replay")
def replay(asset:str="BTC",minutes:int=Query(60,ge=1,le=1440),size:float=Query(0,ge=0,le=100),min_bps:float=Query(10,ge=0,le=1000)):
    if asset not in CONFIG["size"]:raise HTTPException(400,"Unsupported asset")
    # Stream the bounded SQLite cursor rather than load 24 hours of full books into memory.
    c=db()
    frames=c.execute("SELECT ts,payload FROM snapshots WHERE demo=? AND ts>=? ORDER BY ts LIMIT 45000",(int(DEMO),time.time()-minutes*60))
    # Signal at t; evaluate the same route only at a later snapshot.
    ledger=PaperLedger(CONFIG,asset)
    prev=None; signals=survived=0; misses=0; edges=[]; last_signal=0
    frame_count=0
    try:
        for ts,payload in frames:
            frame_count+=1
            frame=decode_snapshot(payload); routes=calculate(frame["books"],frame["fx"],ts,CONFIG,asset,size or None)["routes"]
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
    finally:
        c.close()
    return {"demo":DEMO,"frames":frame_count,"signals":signals,"survived":survived,"misses":misses,
            "pending":int(prev is not None),"mean_surviving_net_pct":sum(edges)/len(edges) if edges else None,
            "method":"next snapshot (>=1s, <=10s); 10s cooldown; simulated paired fills only",**ledger.summary()}

def health_report():
    from engine import rate
    now=time.time()
    markets, comparable=coverage(list(BOOKS.values()),now,CONFIG)
    recent_write=STORAGE["last_write"] is not None and now-STORAGE["last_write"] <= max(10,CONFIG["snapshot_seconds"]*4)
    fx_ok=rate("EUR",FX,now) is not None
    ready=all(comparable.values()) and fx_ok and recent_write and STORAGE["error"] is None
    return {"demo":DEMO,"books":len(BOOKS),"feeds":dict(HEALTH),"fresh_markets":markets,
            "comparable_assets":comparable,"fx_reference_available":fx_ok,
            "storage":dict(STORAGE),"data_ready":ready,"execution":"disabled"}

@app.get("/health")
async def health():return health_report()

@app.get("/ready")
async def readiness():
    result=health_report()
    return JSONResponse(result,status_code=200 if result["data_ready"] else 503)

if __name__=="__main__":
    import uvicorn
    uvicorn.run(app,host="127.0.0.1",port=8000)
