"""harvester.alltext: reading unread filings into the second text repo."""

import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from tests.test_guard import docx_with


class AllText(unittest.TestCase):
    def test_reads_unread_files_into_out_with_the_same_checks(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as o:
            os.environ["RECORDS_ROOT"] = d
            try:
                from harvester import run, alltext
                importlib.reload(run)
                importlib.reload(alltext)
                files = {"1": docx_with("Testimony", "Public words"),
                         "2": docx_with("Testimony", "TRADE SECRET"),
                         "3": b"already read"}
                rec = {"document_id": 7001, "dockets": [12345], "filed_date": "2024-05-01",
                       "description": "Testimony", "attachments": [
                           {"attachment_id": 1, "name": "a.docx", "url": "1",
                            "trade_secret_marked": False, "text": "not read yet"},
                           {"attachment_id": 2, "name": "b.docx", "url": "2",
                            "trade_secret_marked": False, "text": "not read yet"},
                           {"attachment_id": 3, "name": "c.docx", "url": "3",
                            "trade_secret_marked": False, "text": "docx",
                            "text_file": "data/text/7/7001/3.txt"},
                           {"attachment_id": 4, "name": "d_ts.pdf", "url": "4",
                            "trade_secret_marked": True, "text": "not stored: x"}]}
                run.save_json(run.filing_path(7001), rec)
                before = run.filing_path(7001).read_text()

                class F:
                    fetched = []

                    def __init__(self, pause=1.0):
                        pass

                    def get(self, url, max_bytes=None):
                        F.fetched.append(url)
                        return files[url]

                alltext.Fetcher = F
                out = Path(o)
                self.assertEqual([r["document_id"] for r in alltext.pending(out)], [7001])
                alltext.main(["--out", o, "--max-minutes", "1"])
                self.assertEqual(sorted(F.fetched), ["1", "2"])
                meta = json.loads(alltext.meta_path(out, 7001).read_text())
                by = {a["attachment_id"]: a for a in meta["attachments"]}
                self.assertEqual(sorted(by), [1, 2])
                self.assertIn("Public words", (out / by[1]["text_file"]).read_text())
                self.assertTrue(by[2]["text"].startswith("not stored"))
                self.assertNotIn("text_file", by[2])
                self.assertFalse(alltext.text_dest(out, 7001, 2).exists())
                # The record itself is untouched, and a finished filing is skipped next time.
                self.assertEqual(run.filing_path(7001).read_text(), before)
                self.assertEqual(alltext.pending(out), [])
            finally:
                del os.environ["RECORDS_ROOT"]


if __name__ == "__main__":
    unittest.main()
