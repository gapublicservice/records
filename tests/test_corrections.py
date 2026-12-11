import unittest

from harvester import corrections


class Corrections(unittest.TestCase):
    def test_on_with_policy_written(self):
        self.assertEqual(corrections.enabled(), corrections.ON)
        self.assertIn(corrections.ADDRESS, corrections.policy_text())

    def test_bold_lead_lede_and_mail_link(self):
        h = corrections.body([], "First.\n\n**Report a mistake:** write to corrections@gapublicservice.org.")
        self.assertIn('<p class="lede">First.</p>', h)
        self.assertIn("<strong>Report a mistake:</strong>", h)
        self.assertIn('<a href="mailto:corrections@gapublicservice.org">', h)

    def test_empty_log(self):
        self.assertIn("No corrections yet.", corrections.body([], "Policy."))

    def test_log_and_policy_escape(self):
        rows = [{"date": "2026-12-03", "page": "positions.html#d57171", "wrong": "<b>x</b>", "changed": "Fixed."}]
        h = corrections.body(rows, "## Heading\n\nA <i>para</i>.")
        self.assertIn("<h3>Heading</h3>", h)
        self.assertNotIn("<b>x</b>", h)
        self.assertNotIn("<i>para</i>", h)
        self.assertIn('href="positions.html#d57171"', h)
        self.assertIn("Dec 3, 2026", h)
        self.assertIn("What it says now", h)


if __name__ == "__main__":
    unittest.main()
