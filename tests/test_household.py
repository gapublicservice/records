import io
import unittest

from harvester import extract, household as h

# The layout of Georgia Power's monthly bad debt report (Docket 42516), as
# pdftotext -layout prints it. The figures are made up.
REPORT = """
                                         PUBLIC DISCLOSURE
                                     PSC Monthly Bad Debt Report
                                   2022        2022        2022
ALL CUSTOMER CLASSES               JULY        AUGUST      SEPTEMBER
Number of customers               2,700,001   2,700,002   2,700,003
Dollar amount billed              $ 500,000   $ 600,000   REDACTED
Total number of accounts past due    400,000     410,000     420,000
30 - 60 days past due                300,000     310,000     320,000
120+ days past due                     5,000       6,000       7,000
30 - 60 days past due             $ 1,000,000 $ 1,100,000 $ 1,200,000
120+ days past due                $    90,000 $    95,000 $    99,000
Number of disconnection notices issued 401,000   402,000     403,000
Number of disconnections for nonpayment 20,001    20,002      20,003
Number of service reconnections after disconnection for  15,001  15,002  15,003
nonpayment
Number of customers charged a late payment fee   -    -   1,234
                                                                 Page 1 of 2
                                   2022        2022        2022
RESIDENTIAL CLASS ONLY  Definition  JULY        AUGUST      SEPTEMBER
Number of customers  Number of Residential Customers  2,300,001  2,300,002  2,300,003
Number of disconnections for nonpayment  Number of Residential accounts disconnected for nonpayment  18,001  18,002  18,003
Number of disconnection notices issued  Number of Residential disconnect messages issued on bill  390,001  390,002
Bad Debt Budget  15% Risk Factor
Jun-22  $ 1,736,047  $ 260,407  $ 1,996,454  $ 31,896  $ (1,964,559)
"""


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.r = h.parse_bad_debt(REPORT, (2022, 9))

    def test_months_and_rows(self):
        a = self.r["sections"]["all"]
        self.assertEqual(sorted(a), ["2022-07", "2022-08", "2022-09"])
        self.assertEqual(a["2022-09"]["disconnections"], 20003)
        self.assertEqual(a["2022-07"]["notices"], 401000)
        self.assertEqual(a["2022-08"]["customers"], 2700002)

    def test_wrapped_label(self):
        self.assertEqual(self.r["sections"]["all"]["2022-08"]["reconnections"], 15002)

    def test_counts_and_dollars_kept_apart(self):
        a = self.r["sections"]["all"]["2022-07"]
        self.assertEqual(a["past_due_30_60"], 300000)
        self.assertEqual(a["past_due_30_60_usd"], 1000000)
        self.assertEqual(a["past_due_120_plus_usd"], 90000)

    def test_dash_is_zero_and_redacted_is_none(self):
        a = self.r["sections"]["all"]
        self.assertEqual(a["2022-07"]["late_fees"], 0)
        self.assertIsNone(a["2022-09"]["billed_usd"])

    def test_residential_with_definition_column(self):
        r = self.r["sections"]["residential"]
        self.assertEqual(r["2022-09"]["disconnections"], 18003)

    def test_short_row_is_left_out_not_guessed(self):
        r = self.r["sections"]["residential"]
        self.assertNotIn("notices", r["2022-07"])
        self.assertTrue(any("disconnection notices" in p for p in self.r["problems"]))

    def test_budget_table_is_not_read_as_rows(self):
        self.assertNotIn("2022-06", self.r["sections"]["residential"])

    def test_years_counted_back_only_when_last_column_is_the_report_month(self):
        text = "\n".join(l for l in REPORT.split("\n") if not h._years_in(l.strip()))
        self.assertEqual(sorted(h.parse_bad_debt(text, (2022, 9))["sections"]["all"]),
                         ["2022-07", "2022-08", "2022-09"])
        r = h.parse_bad_debt(text, (2022, 10))
        self.assertEqual(r["sections"].get("all", {}), {})
        self.assertTrue(r["problems"])

    def test_month_across_new_year(self):
        self.assertEqual(h._backward([11, 12, 1, 2], (2021, 2)), [(2020, 11), (2020, 12), (2021, 1), (2021, 2)])

    def test_report_month_from_file_name(self):
        self.assertEqual(h.report_month("dkt_42516_incr__bad_debt_sep_2022_pd.zip"), (2022, 9))
        self.assertEqual(h.report_month("x.zip", "Incremental Bad Debt Report for June"), None)
        self.assertEqual(h.report_month("Cover.docx", "Incremental Bad Debt Oct 2025 PD"), (2025, 10))


class WorkbookFirstTest(unittest.TestCase):
    def test_pdf_copy_is_dropped_when_a_workbook_is_there(self):
        text = "===== a/report.xlsx =====\nBOOK\n===== a/report.pdf =====\nPDF\n"
        self.assertIn("BOOK", h.prefer_workbook(text))
        self.assertNotIn("PDF", h.prefer_workbook(text))
        self.assertEqual(h.prefer_workbook("===== a/x.pdf =====\nPDF\n"), "===== a/x.pdf =====\nPDF\n")

    def test_footnotes(self):
        self.assertEqual(h.footnotes("row 1 2\n** Notices were paused.\n"), ["** Notices were paused."])


class SpreadsheetTest(unittest.TestCase):
    def test_xlsx_copy_parses_like_the_pdf(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        import datetime as dt
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["ALL CUSTOMER CLASSES", dt.date(2022, 8, 1), dt.date(2022, 9, 1)])
        ws.append(["Number of disconnections for nonpayment", 20002, 20003])
        ws.append(["30 - 60 days past due", 310000, 320000])
        ws.append(["30 - 60 days past due", 1100000.0, 1200000.0])
        buf = io.BytesIO()
        wb.save(buf)
        text, how = extract.text_for("report.xlsx", buf.getvalue())
        self.assertEqual(how, "xlsx")
        a = h.parse_bad_debt(text, (2022, 9))["sections"]["all"]
        self.assertEqual(a["2022-09"]["disconnections"], 20003)
        self.assertEqual(a["2022-08"]["past_due_30_60_usd"], 1100000)


SURVEY = """<form id="filterForm" method="get" action="/utilities/electric/residential-rate-survey/">
<select name="s"><option value="w26">Winter 2026</option><option value="s26" selected>Summer 2026</option></select>
<input type="hidden" name="c" value="1000"></form>
<table><tr><th>Provider</th><th>Charges</th><th>Cents/kWh</th></tr>
<tr><td>Georgia Power</td><td>$182.93</td><td>$0.1829</td></tr>
<tr><td>Some EMC</td><td>$140.00</td><td>$0.1400</td></tr>
<tr><td>Average: $148.14</td><td></td><td>$0.1481</td></tr></table>"""


class PagesTest(unittest.TestCase):
    def test_survey(self):
        s = h.parse_survey(SURVEY)
        self.assertEqual(s["survey"], "Summer 2026")
        self.assertEqual(s["georgia_power"], 182.93)
        self.assertEqual(s["average"], 148.14)
        form, opts = h.survey_options(SURVEY)
        self.assertEqual(form["select"], "s")
        self.assertEqual([o["text"] for o in opts], ["Winter 2026", "Summer 2026"])

    def test_gas_links_use_the_link_text_not_the_address(self):
        page = ('<a href="/utilities/natural-gas/marketers-pricing-index/september-2027/">September 2026</a>'
                '<a href="/x/">Contact us</a>')
        self.assertEqual(h.gas_month_links(page),
                         [("2026-09", "https://psc.ga.gov/utilities/natural-gas/marketers-pricing-index/september-2027/")])

    def test_gas_table(self):
        # Rows as the Commission's variable pricing chart lays them out (Nov 2026).
        text = ("November 2026 Pricing Chart\n"
                "NOTE: Senior citizens discount is either $14.00 or the total amount of the AGLC base charges, whichever is LESS\n"
                "                          Standard Plans\n"
                "Regulated Provider Group 1      $      83.94    $   1.61   $     0.6591    $  3.50      11/5/2026\n"
                "Town Square Energy 1 Month Standard   $  101.00   $  1.94   $  0.9400   $  5.95\n"
                "Gas South   $  165.84    $  3.19   $  2.1100   $6.95 - $9.95 CSC may be 9.95 based on credit   11/6/2026\n"
                "                            Other Plans\n"
                "Georgia Natural Gas-Market Intro      $      64.32    $   1.24   $     0.3490    $   -\n"
                "                    Existing Customer Plans\n"
                "                           SCANA Energy\n"
                "Two-part Variable        $     167.44    $   3.22   $       2.009   $   5.75\n"
                "The October 2026 base charge is $39.71 for a typical customer, and is $25.59 for qualifying seniors.\n"
                "(5) Total Monthly Bill = [(Marketer rate (variable or fixed) x 52 therms) + (customer service charge)]\n"
                "(6) Total Annual Bill = [(Marketer fixed rate x 641 therms)]\n")
        g = h.parse_gas_pdf_text(text)
        self.assertEqual(g["therms"], 52)
        self.assertEqual(g["agl_base_charge"], 39.71)
        self.assertEqual(g["base_charge_month"], "2026-10")  # the month the line names, kept as written
        self.assertEqual(g["marketers"], 5)
        self.assertEqual([r["section"] for r in g["rows"]], ["standard", "standard", "standard", "other", "existing"])
        self.assertEqual(g["rows"][-1]["name"], "SCANA Energy: Two-part Variable")
        # Lowest and highest are standard plans other than the regulated provider.
        self.assertEqual(g["lowest"], {"marketer": "Town Square Energy 1 Month Standard", "bill": 101.00})
        self.assertEqual(g["highest"], {"marketer": "Gas South", "bill": 165.84})

    def test_gas_row_must_match_its_own_price_per_therm(self):
        text = "x 50 therms\nOdd Line   $ 580.53   $ 2.00   $ 1.00   $ 3.00\nGood Gas   $ 100.00   $ 2.00   $ 1.00  $ 4.00\n"
        g = h.parse_gas_pdf_text(text)
        self.assertEqual(g["marketers"], 1)
        self.assertEqual(g["highest"]["bill"], 100.00)

    def test_gas_chart_whose_stated_therms_disagree(self):
        # Sept 2025: footnote says 23 therms, rows are priced at about 13.
        text = ("Standard Plans\n"
                "Constellation      $  59.63   $  4.59   $ 1.2990   $ 5.95\n"
                "Fuel Georgia       $  66.00   $  5.08   $ 1.9900   $ 6.00\n"
                "Gas South          $  70.20   $  5.40   $ 1.9900   $ 6.95\n"
                "(5) Total Monthly Bill = [(Marketer rate (variable or fixed) x 23 therms)]\n")
        g = h.parse_gas_pdf_text(text)
        self.assertEqual(g["marketers"], 3)
        self.assertIsNone(g["therms"])
        self.assertIn("23 therms", g["therms_note"])

    def test_page_builds_with_no_data_and_marks_gaps(self):
        from unittest import mock
        from harvester import site
        with mock.patch.object(h, "_load", return_value={}):
            b = h.body(site)
        self.assertIn("What Georgia households pay", b)
        self.assertIn("Georgia Power residential disconnections", b)
        self.assertIn("[to confirm]", b)
        self.assertIn("Docket 42516", b)


class GasTableFilesTest(unittest.TestCase):
    """Every month page also links the site's own forms. Nov 2026: all 94 months
    had stored the Senior Energy Assistance application instead of the table."""
    def test_site_forms_left_out_and_the_month_first(self):
        murl = "https://psc.ga.gov/utilities/natural-gas/marketers-pricing-index/november-2026/"
        form = "/site/assets/files/1195/21758_agl_seniorenergyassistance_application_psc-apr2023.pdf"
        links = [(form, "Apply"), ("/site/assets/files/9/other.pdf", "Other"),
                 ("/site/assets/files/9/november_2026_marketers.pdf", "November 2026")]
        got = h.gas_table_files(links, murl, "2026-11", {"https://psc.ga.gov" + form})
        self.assertEqual(got, ["https://psc.ga.gov/site/assets/files/9/november_2026_marketers.pdf",
                               "https://psc.ga.gov/site/assets/files/9/other.pdf"])


class CombinedBillsTest(unittest.TestCase):
    def test_survey_and_orders_are_marked_apart(self):
        from harvester import site
        survey = {"surveys": {"Summer 2026": {"survey": "Summer 2026", "georgia_power": 182.93, "average": None,
                                              "url": "https://psc.ga.gov/x?s=Summer+2026"}}}
        changes = [{"effective": "2026-06-01", "change_1000kwh": -4.02, "approx": True, "what": "Fuel and storm",
                    "sources": [{"document_id": 227445, "docket": 56765}]}]
        items = h.bill_items(site, survey, changes)
        self.assertEqual([i["kind"] for i in items], ["order", "survey"])
        html = h.section_bills(site, survey, changes)
        self.assertIn(h.KIND_SURVEY, html)
        self.assertIn(h.KIND_ORDER, html)
        self.assertIn("−$4.02 (approx.)", html)
        self.assertIn('data-href="https://psc.ga.gov/x?s=Summer+2026"', html)


class BillChangesTest(unittest.TestCase):
    def test_each_quote_is_in_the_order_it_cites(self):
        import re
        from harvester.run import ROOT, text_path
        for c in h.load_bill_changes():
            for src in c["sources"]:
                p = text_path(src["document_id"], src["attachment_id"])
                if not p.exists():
                    continue
                text = re.sub(r"\s+", " ", p.read_text())
                for key in ("quote", "effective_quote"):
                    if src.get(key):
                        self.assertIn(src[key], text, f'{src["document_id"]}: {key}')


if __name__ == "__main__":
    unittest.main()


class MenuTabsTest(unittest.TestCase):
    def test_tabs_follow_live_switch(self):
        from unittest import mock
        from harvester import site
        with mock.patch.object(site, "household_live", return_value=True):
            html_ = site.page("Bills", "<p>x</p>", "bills")
        self.assertIn('href="bills.html" class="on k-records">Bills</a>', html_)
        self.assertIn('href="disconnections.html" class="k-records">Disconnections</a>', html_)
        with mock.patch.object(site, "household_live", return_value=False):
            self.assertNotIn("disconnections.html", site.page("Search", "<p>x</p>", "search"))


class BillPartsTest(unittest.TestCase):
    """Bill parts rebuilt from the tariff sheets (data/reference/bill-parts.json)."""
    def setUp(self):
        self.ref = h.load_bill_parts()
        self.sheet = self.ref["sets"][-1]

    def _text(self, doc):
        from pathlib import Path
        d = Path(h.ROOT) / "data" / "text" / str(doc)[:3] / str(doc)
        return "".join(p.read_text(errors="ignore") for p in sorted(d.glob("*.txt")))

    def test_every_quote_is_in_the_filing(self):
        for s in self.ref["sets"]:
            srcs = [*s["from_source"], s["order_source"]]
            for p in s["parts"]:
                srcs += [{"document_id": p["document_id"], "quote": q} for q in p["quotes"]]
            for src in srcs:
                t = self._text(src["document_id"])
                if not t:
                    self.skipTest(f"stored text for {src['document_id']} not in this checkout")
                self.assertIn(src["quote"], t, src["document_id"])

    def test_summer_2026_matches_the_survey(self):
        parts = h.bill_parts(self.sheet, "summer", self.ref["kwh"], self.ref["days"])
        self.assertEqual(round(sum(p["amount"] for p in parts), 2), 182.93)
        self.assertEqual([p["key"] for p in parts], ["base", "eccr", "dsm", "fuel", "mff"])

    def test_blocks_and_outside_city(self):
        w = h.bill_parts(self.sheet, "winter", 1000, 30, inside=False)
        self.assertAlmostEqual(w[0]["amount"], 0.4603 * 30 + 1000 * 0.082116, places=6)
        s = h.bill_parts(self.sheet, "summer", 1200, 30)
        self.assertAlmostEqual(s[0]["amount"], 0.4603 * 30 + 650 * .087738 + 350 * .145738 + 200 * .150828, places=6)

    def test_parts_stay_off_the_live_page_until_paul_says(self):
        from unittest import mock
        from harvester import site
        with mock.patch.object(h, "parts_live", return_value=False):
            self.assertNotIn('id="parts"', h.body_bills(site))
        self.assertIn('id="parts"', h.body_bills(site, True))


class GasRowsHeldTest(unittest.TestCase):
    def test_rows_stay_off_until_checked(self):
        from unittest import mock
        from harvester import site
        data = {"months": {"2026-11": {"page": "https://psc.ga.gov/x/", "agl_base_charge": 580.53, "marketers": 7,
                                       "lowest": {"bill": 3.99}, "highest": {"bill": 4.95}}}}
        with mock.patch.object(h, "gas_rows_checked", return_value=False):
            self.assertNotIn("580.53", h.section_gas(site, data))
        with mock.patch.object(h, "gas_rows_checked", return_value=True):
            self.assertIn("580.53", h.section_gas(site, data))

    def test_open_range_marks_promos_and_skips_closed_plans(self):
        from unittest import mock
        from harvester import site
        rows = [{"name": "Regulated Provider Group 1", "bill": 50.0, "section": "standard", "regulated_provider": True, "closed": False},
                {"name": "Plain Standard", "bill": 101.0, "section": "standard", "regulated_provider": False, "closed": False},
                {"name": "Old Standard", "bill": 90.0, "section": "standard", "regulated_provider": False, "closed": True},
                {"name": "Big Standard", "bill": 175.83, "section": "standard", "regulated_provider": False, "closed": False},
                {"name": "Intro Deal", "bill": 64.32, "section": "other", "regulated_provider": False, "closed": False},
                {"name": "Closed Co: Old Plan", "bill": 40.0, "section": "existing", "regulated_provider": False, "closed": True}]
        v = {"page": "https://psc.ga.gov/x/", "agl_base_charge": 39.71, "marketers": 6, "therms": 52, "rows": rows}
        o = h.gas_open_plans(v)
        self.assertEqual((o["low"]["name"], o["high"]["name"], o["std_low"]["name"], o["count"]),
                         ("Intro Deal", "Big Standard", "Plain Standard", 3))
        with mock.patch.object(h, "gas_rows_checked", return_value=True):
            page = h.section_gas(site, {"months": {"2026-11": v, "2026-10": dict(v), "2019-12": dict(v)}})
        self.assertIn('$64.32 <span class="kind promo">Promo</span>', page)
        self.assertIn('class="hv col"', page)
        self.assertNotIn("Dec 2019", page)

    def test_senior_sheet_goes_last(self):
        murl = "https://psc.ga.gov/utilities/natural-gas/marketers-pricing-index/november-2026/"
        links = [("/site/assets/files/9796/november_2026_senior_pricing.pdf", "Senior"),
                 ("/site/assets/files/9796/november_2026_pricing.pdf", "Pricing")]
        self.assertEqual(h.gas_table_files(links, murl, "2026-11", set())[0],
                         "https://psc.ga.gov/site/assets/files/9796/november_2026_pricing.pdf")
