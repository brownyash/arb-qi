import json, unittest
from pathlib import Path
from engine import calculate,walk,rate
from decimal import Decimal as D
CFG=json.loads((Path(__file__).parents[1]/"config.json").read_text())
def book(ex, bid, ask, quote="USD", received=100):
    return dict(exchange=ex,asset="BTC",quote=quote,received=received,source_ts=received,
                bids=[[bid,1]],asks=[[ask,1]],feed="ws")
FX={"rates":{"USD":1.1,"EUR":1,"JPY":165},"received":100}
class EngineTest(unittest.TestCase):
    def test_depth(self):
        self.assertEqual(walk([[100,.1],[110,.1]],.2),D("21.0"))
        self.assertIsNone(walk([[100,.1]],.2))
    def test_fees(self):
        out=calculate([book("a",99,100),book("b",102,103)],FX,100,CFG,"BTC",.1)
        self.assertAlmostEqual(out["routes"][0]["net_pct"],1.194)
        self.assertEqual(out["routes"][0]["status"],"paper candidate")
    def test_stale(self):
        self.assertFalse(calculate([book("a",99,100,received=90),book("b",102,103)],FX,100,CFG,"BTC")["routes"])
    def test_fx(self):
        self.assertAlmostEqual(float(rate("JPY",FX,100)),1/150)
        self.assertIsNone(rate("USDT",FX,100))
        self.assertIsNone(rate("EUR",FX,999999))
        out=calculate([book("a",99,100),book("b",15000,15100,"JPY")],FX,100,CFG,"BTC")
        self.assertTrue(all(r["status"]=="FX indicative only" for r in out["routes"]))
    def test_skew(self):
        self.assertFalse(calculate([book("a",99,100,received=97),book("b",102,103)],FX,100,CFG,"BTC")["routes"])
    def test_no_self(self):
        self.assertFalse(calculate([book("a",99,100),book("a",102,103)],FX,100,CFG,"BTC")["routes"])
if __name__=="__main__": unittest.main()
