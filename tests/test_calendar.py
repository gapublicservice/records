import unittest

from harvester import calendar

PAGE = """
<td><a href="/agendas-calendars/commission-calendar/docket-no-57171-rtp-revenue-credit-and-allocation-methodology-hearing-11-12-2026/?date=1794494100">Docket No. 57171 RTP Revenue Credit and Allocation Methodology Hearing</a></td>
<li><a class="x" href="/agendas-calendars/commission-calendar/administrative-session-12-15-2026/?date=1797345000">Admin</a></li>
<a href="/agendas-calendars/commission-calendar/docket-57243-petition-for-expedited-declaratory-judgment-and-enforcement-against-voltagrid/?date=1796828400">Docket # 57243 Petition For Expedited Declaratory Judgment &amp; Enforcement</a>
<a href="/agendas-calendars/commission-calendar/administrative-session-11-17-2026/">no date</a>
"""


class CalendarTest(unittest.TestCase):
    def test_parse(self):
        ev = calendar.parse(PAGE)
        self.assertEqual(len(ev), 3)
        rtp = [e for e in ev if 57171 in e["dockets"]][0]
        self.assertEqual(rtp["date"], "2026-11-12")
        self.assertEqual(rtp["kind"], "hearing")
        self.assertIn("RTP Revenue Credit", rtp["title"])
        admin = [e for e in ev if e["kind"] == "session"][0]
        self.assertEqual((admin["date"], admin["time"]), ("2026-12-15", "9:30 AM"))
        self.assertEqual(admin["title"], "Administrative session")
        volta = [e for e in ev if 57243 in e["dockets"]][0]
        self.assertIn("&", volta["title"])

    def test_grid(self):
        grid = """
<td class="has"><span>5</span><ul><li><span>9:30 am</span>
<a href="/agendas-calendars/commission-calendar/administrative-session-1-5-2027/">Administrative Session 1-5-2027</a></li></ul></td>
<td><span>14</span><ul><li><span>9:30 am</span><a href="/agendas-calendars/commission-calendar/facilities-protection-telecommunication-energy-and-administrative-affairs-committees-1-14-2027/">Facilities Protection/Telecommunication/Energy And Administrative Affairs Committees 1-14-2027</a></li></ul></td>
<td><ul><li><span>10:00 am</span><a href="/agendas-calendars/commission-calendar/docket-57171-hearing/">Docket 57171 hearing</a></li></ul></td>
<a href="/agendas-calendars/commission-calendar/administrative-session-12-15-2026/">Admin Dec</a>
"""
        ev = calendar.parse_grid(grid, 2027, 1)
        self.assertEqual([(e["date"], e["time"], e["kind"]) for e in ev],
                         [("2027-01-05", "9:30 AM", "session"), ("2027-01-14", "9:30 AM", "committee")])
        merged = calendar.merge(calendar.parse(PAGE), ev)
        self.assertEqual(len(merged), 5)
        again = calendar.merge(merged, ev)
        self.assertEqual(len(again), 5)
        listed_dec = calendar.parse_grid(
            '<a href="/agendas-calendars/commission-calendar/administrative-session-12-15-2026/">Admin Dec</a>',
            2026, 12)
        self.assertEqual(len(calendar.merge(calendar.parse(PAGE), listed_dec)), 3)

    def test_grid_cell_day(self):
        # As the PSC posted January and February 2027: some addresses carry no
        # date, and one label says 2026 inside a 2027 cell. The cell decides.
        grid = """
<tr><td class="day"><div><span>14</span><ul><li><span>9:30 am</span>
<a href="/agendas-calendars/commission-calendar/facilities-protection-telecommunications-energy-and-administrative-affairs-committees/">Facilities Protection/Telecommunications/Energy And Administrative Affairs Committees 1-14-2027</a></li></ul></div></td>
<td class="day"><div><span>15</span></div></td>
<td class="day"><div><span>28</span><ul><li><span>9:30 am</span>
<a href="/agendas-calendars/commission-calendar/facilities-protection-telecommunications-energy-and-administrative-affairs-committees-1/">Facilities Protection/Telecommunications/Energy And Administrative Affairs Committees 1-28-2027</a></li></ul></div></td></tr>
"""
        ev = calendar.parse_grid(grid, 2027, 1)
        self.assertEqual([(e["date"], e["time"], e["kind"]) for e in ev],
                         [("2027-01-14", "9:30 AM", "committee"), ("2027-01-28", "9:30 AM", "committee")])
        self.assertNotIn("psc_label_date", ev[0])
        feb = """<td><div><span>2</span><ul><li><span>9:30 am</span>
<a href="/agendas-calendars/commission-calendar/administrative-session-2-2-2026/">administrative Session 2-2-2026</a></li></ul></div></td>"""
        ev = calendar.parse_grid(feb, 2027, 2)
        self.assertEqual(ev[0]["date"], "2027-02-02")
        self.assertEqual(ev[0]["psc_label_date"], "2026-02-02")
        self.assertEqual(ev[0]["kind"], "session")

    def test_next_months(self):
        import datetime as dt
        self.assertEqual(calendar.next_months(dt.date(2026, 12, 11)), [(2027, 1), (2027, 2)])

    def test_upcoming_hearings_only(self):
        ev = calendar.parse(PAGE)
        self.assertEqual([e["dockets"] for e in calendar.upcoming(ev, "2026-11-20")], [[57243]])


if __name__ == "__main__":
    unittest.main()
