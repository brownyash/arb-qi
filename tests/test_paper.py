import unittest
from test_engine import CFG,FX,book
from engine import calculate
from paper import PaperLedger
class PaperTest(unittest.TestCase):
    def test_conserves_base_and_rejects_insufficient(self):
        r=calculate([book("kraken",99,100),book("bitstamp",102,103)],FX,100,CFG,"BTC",.1)["routes"][0]
        p=PaperLedger(CFG,"BTC")
        before=sum(b["BTC"] for b in p.balances.values())
        self.assertTrue(p.execute(r,FX,100))
        self.assertEqual(before,sum(b["BTC"] for b in p.balances.values()))
        self.assertFalse(p.execute(r,FX,100))
        self.assertEqual(p.fills,1)
        self.assertEqual(p.insufficient,1)
    def test_cross_currency_refused(self):
        p=PaperLedger(CFG,"BTC")
        r={"status":"FX indicative only","buy_quote":"USD","sell_quote":"EUR"}
        self.assertFalse(p.execute(r,FX,100))
