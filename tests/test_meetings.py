import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from harvester import meetings, site


class MeetingTitles(unittest.TestCase):
    def test_titles(self):
        self.assertEqual(meetings.meeting_of("PSC Administrative Session 11-17-2026"), ("session", "2026-11-17"))
        self.assertEqual(meetings.meeting_of("PSC Committee Hearings - 11/24/2026"), ("committee", "2026-11-24"))
        self.assertEqual(meetings.meeting_of("PSC Public Forum Savannah 9-15-2026"), ("forum", "2026-09-15"))
        for title, want in [
                ("PSC Administrative Session - 07.06.2021", ("session", "2021-07-06")),
                ("Administrative Session 4-2-2024", ("session", "2024-04-02")),
                ("PSC Administrative Sessoins - 08/21/2018", ("session", "2018-08-21")),
                ("PSC Administrative Session - 10/15/19: Administrative Session", ("session", "2019-10-15")),
                ("PSC Administrative Session & Docket 29849: GPC 23rd VCM Report - 12.15.2020", ("session", "2020-12-15")),
                ("PSC Special Energy Committee & Administrative Session 6-16-2026", ("session", "2026-06-16")),
                ("PSC Committee Hearings - 10/15/20", ("committee", "2020-10-15")),
                ("PSC Committee Hearings & Special Admin Session - 12/12/2024", ("committee", "2024-12-12")),
                ("PSC Committee Hearings, Docket No. 44392, Special Administrative Session - 09/01/2022", ("committee", "2022-09-01")),
                ("PSC Committee Meetings - 03/01/2018", ("committee", "2018-03-01"))]:
            self.assertEqual(meetings.meeting_of(title), want, title)
        for title, want in [
                ("Special Administrative Session 2-29-24", ("special", "2024-02-29")),
                ("PSC Special Energy Committee - 12/17/19", ("special", "2019-12-17")),
                ("PSC Special Committee Meeting In Docket No.42959 Liberty Utilities 2023 Annual GRAM- 01/24/2023", ("special", "2023-01-24")),
                ("Special Administrative Session In Docket 43423 - 08.06.20", ("special", "2020-08-06"))]:
            self.assertEqual(meetings.meeting_of(title), want, title)
        for title in ["PSC Special Energy Committee & Special Administrative Session Dockets #56298 & #56310",
                      "PSC Committee Hearings, Special Administrative Session Docket 42315/43115, Docket 42744 - Part 2",
                      "Docket 41607 - Oral Argument & Special Administrative Session"]:
            self.assertIsNone(meetings.meeting_of(title), title)
        self.assertIsNone(meetings.meeting_of("PSC GUFPA Hearing 10-21-2026"))
        self.assertIsNone(meetings.meeting_of("PSC Docket No. 57171 Hearings 09-01-2026"))


class TranscriptPage(unittest.TestCase):
    def test_page_is_labeled_and_escaped(self):
        m = {"id": "2026-11-17-session", "date": "2026-11-17", "kind": "session",
             "source_page": "https://www.youtube.com/watch?v=abc", "duration": 120, "made": "2026-11-25T01:00+00:00",
             "segments": [{"start": 0, "end": 3, "text": "Good morning."},
                          {"start": 65, "end": 70, "text": "Item <one>."}]}
        html = site.transcript_page(m, None, {})
        self.assertIn("unofficial transcript", html)
        self.assertIn("not a Commission record", html)
        self.assertIn("watch?v=abc&amp;t=0s", html)
        self.assertIn("&lt;one&gt;", html)

    def test_link_only_when_transcribed(self):
        by = site.meeting_by_day([{"id": "2026-11-17-session", "date": "2026-11-17", "kind": "session"}])
        self.assertIn("transcript/2026-11-17-session/", site.transcript_link({"date": "2026-11-17", "kind": "session"}, by))
        self.assertEqual(site.transcript_link({"date": "2026-11-17", "kind": "committee"}, by), "")


def _meeting(mid, title, url="https://www.youtube.com/watch?v=Ab3_-xyz12"):
    date, kind = mid[:10], mid[11:]
    meta = {"id": mid, "date": date, "kind": kind, "source_page": url, "title": title, "duration": 60,
            "audio_file": f"{mid}.m4a", "audio_sha256": "a" * 64, "pulled": "2026-11-25T00:00:00Z",
            "made_with": "tools/transcribe_meetings.py", "extra": "dropped"}
    tr = {"id": mid, "model": "faster-whisper small.en", "language": "en", "made": "2026-11-25T00:00:00Z",
          "note": "something else", "segments": [{"start": 0, "end": 2.04, "text": " Call to order. "},
                                                   {"start": 3, "end": 4, "text": " "}]}
    return meta, tr


class TakeZip(unittest.TestCase):
    def test_take_checks_and_cleans(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            z = tmp / "t.zip"
            good = _meeting("2026-11-17-session", "PSC Administrative Session 11-17-2026")
            wrong_title = _meeting("2026-11-18-committee", "PSC Docket No. 57171 Hearings 11-18-2026")
            bad_url = _meeting("2026-11-24-committee", "PSC Committee Hearings - 11/24/2026",
                               url="https://evil.example/watch?v=abc")
            with zipfile.ZipFile(z, "w") as zf:
                for meta, tr in (good, wrong_title, bad_url):
                    zf.writestr(f"meetings/{meta['id']}/meta.json", json.dumps(meta))
                    zf.writestr(f"meetings/{meta['id']}/transcript.json", json.dumps(tr))
                zf.writestr("meetings/../../evil/meta.json", "{}")
            with mock.patch.object(meetings, "MEETINGS", tmp / "meetings"):
                self.assertEqual(meetings.take(z), ["2026-11-17-session"])
                meta = json.loads((tmp / "meetings/2026-11-17-session/meta.json").read_text())
                tr = json.loads((tmp / "meetings/2026-11-17-session/transcript.json").read_text())
                self.assertNotIn("extra", meta)
                self.assertEqual(tr["note"], meetings.NOTE)
                self.assertEqual(tr["segments"], [{"start": 0, "end": 2.0, "text": "Call to order."}])
                self.assertEqual(meetings.take(z), [])  # already there
                self.assertFalse((tmp / "evil").exists())


if __name__ == "__main__":
    unittest.main()
