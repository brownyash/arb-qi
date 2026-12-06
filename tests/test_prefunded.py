import copy, unittest
from decimal import Decimal as D
from prefunded import PrefundedReplay,take
from test_engine import CFG,book

def q(v,bid,ask,ts,asset="BTC",qty=1,quote="EUR"):
    b=book(v,bid,ask,quote,ts);b["asset"]=asset
    b["bids"][0][1]=qty;b["asks"][0][1]=qty;return b

def config():
    c=copy.deepcopy(CFG)
    c["markets"]={"kraken":["BTC/EUR","ETH/EUR"],"bitvavo":["BTC/EUR","ETH/EUR"]}
    c["size"]={"BTC":.01,"ETH":.1}
    c["fee_bps_estimate"]=20;c["buffer_bps"]=10;c["rebalance_bps_estimate"]=10
    c["prefunded"]={"venues":["kraken","bitvavo"],"starting_eur":1000,"starting_btc":.1,"starting_eth":1,"cooldown_seconds":0}
    return c

class PrefundedTest(unittest.TestCase):
    def setUp(self):self.s=PrefundedReplay(config())
    def frame(self,t,reverse=False,shrink=None,missing=False,bad=False):
        b,s=("bitvavo","kraken") if reverse else ("kraken","bitvavo")
        books=[q(b,99,100,t)]
        if not missing:books.append(q(s,100 if bad else 103,104,t,qty=shrink if shrink is not None else 1))
        self.s.step(t,books)
    def test_full_pair_cash_fees_and_conservation(self):
        self.frame(100);self.frame(101);self.frame(102)
        r=self.s.summary()
        self.assertEqual(r["counts"]["paired_full"],1)
        self.assertEqual(r["inventory_delta"]["BTC"],0)
        self.assertEqual(r["fees_eur"],D(".00406"))
        self.assertEqual(r["matched_spread_eur"],D(".02594"))
        self.assertEqual(r["estimated_net_vs_baseline_eur"],D(".02394"))
        self.assertEqual(r["wallets"]["kraken"]["BTC"],D(".11"))
        self.assertEqual(len(r["coin_rebalance_suggestions"]),1)
    def test_reverse_restores_coin_wallets(self):
        self.frame(100);self.frame(101);self.frame(102)
        self.frame(103,True);self.frame(104,True);self.frame(105,True)
        self.assertEqual(self.s.summary()["counts"]["inventory_restoring_pairs"],1)
        self.assertEqual(self.s.wallets["kraken"]["BTC"],D(".1"))
        self.assertFalse(self.s.summary()["coin_rebalance_suggestions"])
    def test_one_sided_fill_recovery(self):
        self.frame(100);self.frame(101);self.frame(102,bad=True)
        self.assertIsNotNone(self.s.exposure)
        self.assertEqual(self.s.summary()["inventory_delta"]["BTC"],D(".01"))
        self.frame(103)
        self.assertIsNone(self.s.exposure)
        self.assertEqual(self.s.counts["recovered"],1)
        self.assertEqual(self.s.summary()["inventory_delta"]["BTC"],0)
        self.assertLess(self.s.summary()["estimated_net_vs_baseline_eur"],0)
    def test_partial_fill_recovery(self):
        self.frame(100);self.frame(101);self.frame(102,shrink=.008)
        self.assertEqual(self.s.exposure["remaining"],D(".004"))
        self.frame(103)
        self.assertEqual(self.s.summary()["inventory_delta"]["BTC"],0)
    def test_recovery_limit_and_new_signals_blocked(self):
        self.frame(100);self.frame(101);self.frame(102,missing=True)
        self.s.step(103,[q("kraken",90,91,103),q("bitvavo",110,111,103)])
        self.assertEqual(self.s.exposure["remaining"],D(".01"))
        self.assertEqual(self.s.counts["signal"],1)
        self.assertTrue(self.s.summary()["risk_blocked"])
    def test_stale_repeated_frame_not_fill(self):
        self.frame(100);self.s.step(101,[q("kraken",99,100,100),q("bitvavo",103,104,100)])
        self.s.step(102,[q("kraken",99,100,100),q("bitvavo",103,104,100)])
        self.assertEqual(self.s.counts["no_fill"],1)
        self.assertEqual(self.s.net_cash,0)
    def test_expired_signal(self):
        self.frame(100);self.frame(110)
        self.assertEqual(self.s.counts["no_fill"],1)
        self.assertEqual(self.s.net_cash,0)
    def test_cross_currency_and_inventory_rejection(self):
        self.s.step(100,[q("kraken",99,100,100),q("bitvavo",103,104,100,quote="USD")])
        self.assertIsNone(self.s.pending)
        self.s.wallets["kraken"]["EUR"]=D(0);self.frame(101)
        self.assertEqual(self.s.counts["inventory_rejections"],1)
        self.assertIsNone(self.s.pending)
    def test_btc_and_eth_share_cash(self):
        self.s.wallets["kraken"]["EUR"]=D("1.5")
        self.frame(100);self.frame(101);self.frame(102)
        self.s.step(103,[q("kraken",9,10,103,"ETH"),q("bitvavo",12,13,103,"ETH")])
        self.assertIsNone(self.s.pending)
        self.assertEqual(self.s.counts["inventory_rejections"],1)
    def test_depth_and_limit(self):
        b=q("kraken",99,100,100);b["asks"]=[[100,.003],[101,.02]]
        fill,total,_=take(b,"buy",D(".01"),D("100"),D(".75"))
        self.assertEqual(fill,D(".00225"));self.assertEqual(total,D(".225"))
    def test_no_duplicate_timestamp(self):
        self.frame(100);self.frame(101);self.frame(101);self.frame(102)
        self.assertEqual(self.s.frames,3);self.assertEqual(self.s.counts["paired_full"],1)
    def test_empty_history(self):
        self.assertEqual(self.s.summary()["frames"],0)
        self.assertEqual(self.s.summary()["execution"],"disabled")
