import unittest
from market_data import normalized_book, coverage
from test_engine import CFG, book
class BookAdmissionTest(unittest.TestCase):
    def normalize(self, raw, **kwargs):
        return normalized_book(raw,"kraken","BTC/EUR",100,"ws",**kwargs)
    def test_valid(self):
        raw={"bids":[[99,1],[98,2]],"asks":[[100,1],[101,2]],"timestamp":99000}
        out=self.normalize(raw)
        self.assertEqual(out["source_ts"],99)
        self.assertEqual(out["bids"],[[99.,1.],[98.,2.]])
    def test_rejects_invalid(self):
        cases=[
            {"bids":[[100,1]],"asks":[[100,1]]},
            {"bids":[[99,float("nan")]],"asks":[[100,1]]},
            {"bids":[[99,0]],"asks":[[100,1]]},
            {"bids":[[98,1],[99,2]],"asks":[[100,1]]},
            {"bids":[[99,1],[99,2]],"asks":[[100,1]]},
            {"bids":[[99,1]],"asks":[]},
            {"bids":[[99,1]],"asks":[[100,1]],"timestamp":90000},
        ]
        for raw in cases:
            with self.subTest(raw=raw), self.assertRaises(ValueError): self.normalize(raw)
    def test_slow_rest(self):
        with self.assertRaises(ValueError): self.normalize({"bids":[[99,1]],"asks":[[100,1]]},request_seconds=6)
    def test_coverage_not_same_exchange(self):
        _,assets=coverage([book("a",99,100),book("a",98,100)],100,CFG)
        self.assertFalse(assets["BTC"])
        _,assets=coverage([book("a",99,100),book("b",98,100)],100,CFG)
        self.assertTrue(assets["BTC"]);self.assertFalse(assets["ETH"])
