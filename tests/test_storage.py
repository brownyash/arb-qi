import tempfile, unittest, sqlite3, zlib, json
from pathlib import Path
from unittest.mock import patch
import server

class StorageTest(unittest.TestCase):
    def test_legacy_and_compressed_same(self):
        payload={"books":[],"fx":{"rates":{"EUR":1}}}
        self.assertEqual(server.decode_snapshot(json.dumps(payload)),payload)
        self.assertEqual(server.decode_snapshot(zlib.compress(json.dumps(payload).encode())),payload)
    def test_persist_compressed_and_reopen(self):
        with tempfile.TemporaryDirectory() as td, patch.object(server,"DB",Path(td)/"db.sqlite"):
            server.save(100,[],{"rates":{"EUR":1}})
            with sqlite3.connect(server.DB) as db:
                payload,=db.execute("SELECT payload FROM snapshots").fetchone()
                self.assertIsInstance(payload,bytes)
                self.assertEqual(server.decode_snapshot(payload)["books"],[])
    def test_disk_floor(self):
        with tempfile.TemporaryDirectory() as td, patch.object(server,"DB",Path(td)/"db.sqlite"), patch("server.shutil.disk_usage") as usage:
            usage.return_value.free=0
            with self.assertRaises(RuntimeError):server.save(100,[],{})
