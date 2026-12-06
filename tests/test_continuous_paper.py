import copy,json,sqlite3,tempfile,unittest
from pathlib import Path
from continuous_paper import schema,process_frame,report
from test_engine import CFG,FX,book

class ContinuousPaperTest(unittest.TestCase):
    def setUp(self):
        self.cfg=copy.deepcopy(CFG)
        self.cfg["markets"]={"kraken":["BTC/USD"],"bitstamp":["BTC/USD"]}
        self.cfg["size"]={"BTC":.01}
        self.td=tempfile.TemporaryDirectory()
        self.path=Path(self.td.name)/"db"
        self.c=sqlite3.connect(self.path);schema(self.c)
    def tearDown(self):
        self.c.close();self.td.cleanup()
    def frame(self,id,ts,profit=True,demo=False):
        books=[book("kraken",99,100,received=ts),book("bitstamp",102 if profit else 99,103 if profit else 100,received=ts)]
        with self.c:process_frame(self.c,id,ts,books,FX,self.cfg,demo)
    def get(self,demo=False):return report(self.c,self.cfg,demo,"BTC")
    def test_restart_and_duplicate(self):
        self.frame(1,100);self.assertEqual(self.get()["state"]["signals"],1)
        self.c.close();self.c=sqlite3.connect(self.path)
        self.frame(2,102);self.frame(2,102)
        r=self.get();self.assertEqual(r["summary"]["paper_fills"],1)
        self.assertEqual(len(r["events"]),2)
        self.assertEqual(r["state"]["ledger"]["balances"]["kraken"]["BTC"],"0.11")
    def test_expired_and_demo_isolation(self):
        self.frame(1,100);self.frame(2,111)
        r=self.get();self.assertEqual(r["state"]["misses"],1)
        self.assertEqual(r["summary"]["paper_fills"],0)
        self.frame(3,112,demo=True)
        self.assertEqual(self.get(True)["state"]["signals"],1)
        self.assertEqual(self.get()["state"]["signals"],2)
    def test_disappearing_edge(self):
        self.frame(1,100);self.frame(2,102,False)
        self.assertEqual(self.get()["events"][0]["kind"],"miss")
    def test_new_config_separate_session(self):
        self.frame(1,100)
        self.cfg["fee_bps_estimate"]+=1
        self.assertIsNone(self.get()["state"])
    def test_transaction_rollback(self):
        try:
            with self.c:
                process_frame(self.c,1,100,[book("kraken",99,100),book("bitstamp",102,103)],FX,self.cfg,False)
                raise RuntimeError()
        except RuntimeError:pass
        self.assertIsNone(self.get()["state"])
