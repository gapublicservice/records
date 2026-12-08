import unittest

from harvester import walkthrough

V = {"contested": True, "disagreeing_filers": ["A", "B"], "filings": 45, "first_filed": "2026-07-13",
     "last_filed": "2026-11-30", "laws_cited": {"46-2-20": 3}}
META = {"title": "Petition <x>", "industry": "Electric", "status": "Open"}
AG = [{"date": "2026-11-17", "label": "Admin"}, {"date": "2026-11-12", "label": "Committee"}]


class WalkthroughTest(unittest.TestCase):
    def test_off_shows_nothing(self):
        walkthrough.WALK_ON = False
        self.assertEqual(walkthrough.block(57243, "T", META, V, [], None, AG, True), "")

    def test_nine_notes_from_page_facts(self):
        n = walkthrough.notes(57243, "Petition <x>", META, V, [], None, AG, True)
        self.assertEqual(len(n), 9)
        text = " ".join(t for _, t in n)
        self.assertIn("&lt;x&gt;", text)
        self.assertIn("2 parties", text)
        self.assertIn("45 filings", text)
        self.assertIn("Jul 13, 2026 to Nov 30, 2026", text)
        self.assertIn("2 Commission agenda items", text)
        self.assertIn("Nov 17, 2026", text)
        self.assertIn("1 section", text)
        self.assertIn("No summary has been written", text)

    def test_thin_docket(self):
        v = {"contested": False, "filings": 1, "first_filed": "2024-03-01", "last_filed": "2024-03-01"}
        text = " ".join(t for _, t in walkthrough.notes(1, "Notice", {}, v, [], None, [], False))
        self.assertIn("isn't tagged", text)
        self.assertIn("1 filing in our record", text)
        self.assertIn("filed on Mar 1, 2024", text)
        self.assertIn("no timeline", text)
        self.assertIn("No Commission agenda", text)
        self.assertIn("earliest filing", text)

    def test_with_summary(self):
        x = {"approved_on": "2026-11-25", "sources": [{"document_id": 1}, {"document_id": 2}]}
        text = " ".join(t for _, t in walkthrough.notes(57243, "T", META, V, [], x, AG, True))
        self.assertIn("names the 2 documents", text)
        self.assertIn("Nov 25, 2026", text)

    def test_on_has_button(self):
        walkthrough.WALK_ON = True
        try:
            h = walkthrough.block(57243, "T", META, V, [], None, AG, True)
        finally:
            walkthrough.WALK_ON = False
        self.assertIn("<summary>How to read this page</summary>", h)
        self.assertEqual(h.count("<li>"), 9)


if __name__ == "__main__":
    unittest.main()
