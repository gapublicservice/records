"""Reading scanned PDFs (OCR), older Word files, and which stored files to read again."""

import shutil
import unittest
from pathlib import Path
from unittest import mock

from harvester import extract, meetingprep
from harvester.run import needs_text

FIX = Path(__file__).parent / "fixtures"
HAVE_OCR = bool(shutil.which("tesseract") and shutil.which("pdftoppm") and shutil.which("pdftotext"))
HAVE_ANTIWORD = bool(shutil.which("antiword"))


class ScannedPdf(unittest.TestCase):
    def test_looks_scanned(self):
        self.assertTrue(extract.looks_scanned("", 1))
        self.assertTrue(extract.looks_scanned("  \x0c 3 \x0c", 2))
        self.assertFalse(extract.looks_scanned("Staff recommends approval. " * 10, 1))

    @unittest.skipUnless(HAVE_OCR, "tesseract and poppler not installed")
    def test_scanned_page_is_read_by_ocr_and_says_so(self):
        text, how = extract.text_for("229342.pdf", (FIX / "scanned_page.pdf").read_bytes())
        self.assertTrue(how.startswith("ocr (tesseract; 1 pages)"), how)
        self.assertIn("44280", text)
        self.assertIn("Staff recommends", text)

    def test_no_ocr_tools_says_why(self):
        with mock.patch.object(extract.shutil, "which", return_value=None):
            text, how = extract.ocr_pdf("unused.pdf", 1)
        self.assertIsNone(text)
        self.assertEqual(how, "not read: scanned PDF (OCR tools not installed)")

    def test_budget_used_up_leaves_it_for_a_later_run(self):
        with mock.patch.object(extract, "_ocr_spent", extract.OCR_BUDGET_SECONDS), \
             mock.patch.object(extract.shutil, "which", return_value="/usr/bin/x"):
            text, how = extract.ocr_pdf("unused.pdf", 3)
        self.assertIsNone(text)
        self.assertTrue(how.startswith("not read yet"))


class OldWord(unittest.TestCase):
    @unittest.skipUnless(HAVE_ANTIWORD, "antiword not installed")
    def test_doc_read_by_antiword(self):
        text, how = extract.text_for("44280 Staff memo.doc", (FIX / "staff_memo.doc").read_bytes())
        self.assertEqual(how, "doc (antiword)")
        self.assertIn("Docket No. 44280", text)

    def test_doc_without_tools_says_why(self):
        with mock.patch.object(extract.shutil, "which", return_value=None):
            text, how = extract.text_for("memo.doc", b"\xd0\xcf\x11\xe0" + b"\0" * 600)
        self.assertIsNone(text)
        self.assertEqual(how, "not read: .doc (antiword not installed)")

    def test_docx_named_doc(self):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("word/document.xml",
                       '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       "<w:body><w:p><w:r><w:t>Recommended Final Order</w:t></w:r></w:p></w:body></w:document>")
        text, how = extract.text_for("order.doc", buf.getvalue())
        self.assertEqual(how, "docx (named .doc)")
        self.assertIn("Recommended Final Order", text)


class ZipUnread(unittest.TestCase):
    def _zip(self, files):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return buf.getvalue()

    def test_unread_files_listed_with_reason(self):
        data = self._zip({"R-27.txt": "SCHEDULE: R-27", "riders.xls": b"\xd0\xcf\x11\xe0old"})
        text, how = extract.zip_text(data)
        self.assertEqual(how, "zip (1 read; 1 not read: 1 .xls)")
        self.assertIn("SCHEDULE: R-27", text)
        self.assertIn("riders.xls (not read: .xls)", text)

    def test_ocr_time_used_up_reads_again(self):
        data = self._zip({"sheet.pdf": b"%PDF-1.4"})
        with mock.patch.object(extract, "text_for",
                               return_value=(None, "not read yet: scanned PDF, OCR time for this run used up")):
            text, how = extract.zip_text(data)
        self.assertTrue(how.startswith("not read yet: zip (0 read; 1 not read: 1 scanned PDF, OCR time used up)"))
        self.assertTrue(needs_text({"text": how, "text_file": "data/text/x.txt"}))


class ReadAgain(unittest.TestCase):
    def test_needs_text(self):
        self.assertTrue(needs_text({"text": "not read yet"}))
        self.assertTrue(needs_text({"text": "not read: .doc"}))
        self.assertTrue(needs_text({"text": "not read yet: scanned PDF, OCR time for this run used up"}))
        self.assertTrue(needs_text({"text": "pdftotext"}))  # scanned, read before OCR existed
        self.assertTrue(needs_text({"text": "download failed: URLError"}))
        self.assertFalse(needs_text({"text": "pdftotext", "text_file": "data/text/x.txt"}))
        self.assertFalse(needs_text({"text": "not read: scanned PDF, OCR found no text"}))
        self.assertFalse(needs_text({"text": "not read: .doc, antiword and catdoc could not read it"}))
        self.assertFalse(needs_text({"text": "not read yet", "trade_secret_marked": True}))
        self.assertFalse(needs_text({"text": "not stored: x", "withheld": "x"}))
        # Tariff zips read before unread files were listed get one more read.
        old = {"text": "zip (6 read, 86 not read)", "text_file": "data/text/x.txt"}
        self.assertTrue(needs_text(old, "2022 Rate Case Compliance Filing 10-1-2024"))
        self.assertTrue(needs_text(old, "FCR-27 - Temporary Rate Adjustment Riders"))
        self.assertFalse(needs_text(old, "STF-PIA-24 Data Request Responses"))
        self.assertFalse(needs_text(dict(old, text="zip (6 read; 86 not read: 86 .xls)"), "Storm Damage Recovery Tariffs"))


class Choose(unittest.TestCase):
    def rec(self, n, date, company, desc):
        return {"document_id": n, "filed_date": date, "company": company, "description": desc,
                "attachments": [], "url": f"u{n}"}

    def test_staff_orders_and_latest(self):
        recs = [
            self.rec(9, "2026-11-20", "Georgia Power Company", "Monthly report"),
            self.rec(8, "2026-11-04", "GPSC", "ORDER APPROVING THE 2025 ASR"),
            self.rec(7, "2026-10-22", "Staff", "SUMMARY REPORT ON THE 2025 ASR"),
            self.rec(6, "2026-10-01", "Intervenor Group", "Comments"),
            self.rec(5, "2026-09-01", "Georgia Power Company", "Letter"),
            self.rec(4, "2026-01-01", "Staff", "Recommendation from long ago"),
        ]
        got = [r["document_id"] for r in meetingprep.choose(recs, "2026-06-01")]
        self.assertEqual(got, [9, 8, 7])  # latest three from anyone, plus Staff and orders
        self.assertEqual(meetingprep.kind_of(recs[1]), "order")
        self.assertEqual(meetingprep.kind_of(recs[2]), "staff")
        self.assertEqual(meetingprep.kind_of(recs[0]), "")

    def test_the_petition_an_item_is_about(self):
        recs = [self.rec(n, f"2026-11-{n:02d}", "Atlanta Gas Light Company", "Monthly True Up")
                for n in range(20, 10, -1)]
        recs.append(self.rec(3, "2026-09-21", "Atlanta Gas Light Company",
                             "Atlanta Gas Light Company's Petition to Modify Tariff"))
        got = [r["document_id"] for r in meetingprep.choose(recs, "2026-06-01")]
        self.assertIn(3, got)


if __name__ == "__main__":
    unittest.main()
