"""Bounded scanner readiness probe. No credentials, trades, or secret input."""
import argparse,json, pathlib,time,urllib.request,urllib.error

def request(base,path):
    try:
        with urllib.request.urlopen(base+path,timeout=5) as r:
            return r.status,json.load(r)
    except urllib.error.HTTPError as e:
        return e.code,json.load(e)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--base",default="http://127.0.0.1:8000")
    ap.add_argument("--seconds",default=90,type=int)
    ap.add_argument("--output",default="smoke-report.json")
    ap.add_argument("--expect-demo",action="store_true")
    args=ap.parse_args()
    if not 1<=args.seconds<=300:ap.error("seconds must be 1–300")
    deadline=time.monotonic()+args.seconds
    report={"expected_mode":"demo" if args.expect_demo else "live","health":None,"checks":{},"passed":False}
    while time.monotonic()<deadline:
        try:
            status,health=request(args.base,"/ready")
            report["health"]=health
            report["checks"]["readiness_http"]=status
            report["checks"]["mode_matches"]=health["demo"]==args.expect_demo
            report["checks"]["trading_disabled"]=health["execution"]=="disabled"
            if status==200 and report["checks"]["mode_matches"] and report["checks"]["trading_disabled"]:
                for asset in ("BTC","ETH"):
                    status,scan=request(args.base,"/api/scan?asset="+asset)
                    report["checks"][asset]={"status":status,"fresh_prices":sum(p["fresh"] for p in scan["prices"]),
                    "routes":len(scan["routes"]),"demo":scan["demo"],"execution":scan["execution"]}
                status,replay=request(args.base,"/api/replay?minutes=1")
                report["checks"]["replay"]={"status":status,"frames":replay["frames"],"demo":replay["demo"]}
                report["passed"]=all(v["status"]==200 and v["fresh_prices"]>=2 and v["demo"]==args.expect_demo and v["execution"]=="disabled" for v in (report["checks"]["BTC"],report["checks"]["ETH"])) and status==200 and replay["frames"]>0 and replay["demo"]==args.expect_demo
                if report["passed"]:
                    report.pop("error",None)
                    break
        except (OSError,ValueError,KeyError) as e:
            report["error"]=type(e).__name__
        time.sleep(3)
    pathlib.Path(args.output).write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
    return 0 if report["passed"] else 1
if __name__=="__main__":raise SystemExit(main())
