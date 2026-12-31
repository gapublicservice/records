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
        self.assertIsNone(meetings.meeting_of("PSC Utility Outage Update after Hurricane Helene"))

    def test_hearing_ids(self):
        for title, want in [
                ("PSC GUFPA Hearing 10-21-2026", "2026-10-21-hearing-gufpa"),
                ("PSC Docket No. 57171 Hearings 09-01-2026", "2026-09-01-hearing-57171"),
                ("PSC Doc 56298 & 56310 GPC All Source-Supplemental 10/21/25 (Part 2)", "2025-10-21-hearing-56298-56310-p2"),
                ("PSC Docket No. 44280 Georgia Power 2022 Rate Case - 11/29/2022 - Day 1 - Part 2", "2022-11-29-hearing-44280-d1-p2"),
                ("PSC Docket 43838: PT 2 - GPC Application To Adjust Rates - 10/14/2021", "2021-10-14-hearing-43838-p2"),
                ("Docket No. 55650 Liberty Utilities Corporation 2024-2025 Gas Supply Plan 9-26-24", "2024-09-26-hearing-55650"),
                ("PSC Administrative Session 11-17-2026", "2026-11-17-session")]:
            self.assertEqual(meetings.meeting_id(title), want, title)
        # No date in the title: a hearing takes the stream date it is given; nothing else does.
        t = "Docket #57062 Hearing for the Liberty Utilities 26-27 Gas Supply Plan and Special Energy Committee"
        self.assertIsNone(meetings.meeting_id(t))
        self.assertEqual(meetings.meeting_id(t, "2026-09-10"), "2026-09-10-hearing-57062")
        self.assertEqual(meetings.meeting_id("Hearing on Petitioners Challenge of Trade Secret Info.", "2026-10-29"),
                         "2026-10-29-hearing-other")
        self.assertIsNone(meetings.meeting_id("PSC Committee Hearings, Dockets 42316 & 42317", "2019-09-12"))

    def test_mac_script_matches_records(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("tm", Path(__file__).parent.parent / "tools/transcribe_meetings.py")
        tm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tm)
        for title in ["PSC GUFPA Hearing 10-21-2026", "PSC Administrative Session - 07.06.2021",
                      "PSC Doc 56298 & 56310 GPC All Source-Supplemental 10/21/25 (Part 2)",
                      "Special Administrative Session 2-29-24", "PSC Public Forum Savannah 9-15-2026"]:
            self.assertEqual(tm.meeting_id(title), meetings.meeting_id(title), title)
        segs = [{"start": float(i * 60), "end": float(i * 60 + 50), "text": f"line {i}"} for i in range(20)]
        segs[10]["text"] = "That exhibit is marked trade secret."
        out, runs = tm.hold(segs)
        self.assertEqual(len(runs), 1)
        self.assertEqual([s["start"] for s in runs[0]["segments"]], [480.0, 540.0, 600.0, 660.0, 720.0, 780.0])
        self.assertIn(tm.HOLD_TEXT, [s["text"] for s in out])
        self.assertFalse(any("trade secret" in s["text"] for s in out))
        self.assertEqual(tm.hold(segs[:5]), (segs[:5], []))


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
    date, kind = mid[:10], mid[11:].split("-")[0]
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


class HearingHold(unittest.TestCase):
    def test_take_refuses_unheld_hearing_but_takes_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            mid = "2026-10-21-hearing-gufpa"
            meta, tr = _meeting(mid, "PSC GUFPA Hearing 10-21-2026")
            tr["segments"].append({"start": 9, "end": 10, "text": "This part is confidential."})
            held = json.loads(json.dumps(tr))
            held["segments"][-1]["text"] = meetings.HOLD_TEXT
            with mock.patch.object(meetings, "MEETINGS", tmp / "meetings"):
                for name, t, replace, want in [("a.zip", tr, False, []), ("b.zip", held, False, [mid]),
                                               ("c.release.zip", tr, True, [mid])]:
                    z = tmp / name
                    with zipfile.ZipFile(z, "w") as zf:
                        zf.writestr(f"meetings/{mid}/meta.json", json.dumps(meta))
                        zf.writestr(f"meetings/{mid}/transcript.json", json.dumps(t))
                    self.assertEqual(meetings.take(z, replace=replace), want, name)
                got = json.loads((tmp / "meetings" / mid / "transcript.json").read_text())
                self.assertEqual(got["segments"][-1]["text"], "This part is confidential.")


def _mac_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("tm", Path(__file__).parent.parent / "tools/transcribe_meetings.py")
    tm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tm)
    return tm


class MacScriptQuality(unittest.TestCase):
    def setUp(self):
        self.tm = _mac_script()

    def test_collapse_loops_keeps_votes(self):
        seg = lambda i, t: {"start": float(i), "end": float(i + 1), "text": t}
        segs = ([seg(0, "Call to order.")] + [seg(1 + i, "Yeah.") for i in range(18)]
                + [seg(30 + i, "Aye.") for i in range(5)]
                + [seg(40 + i, "what happens to the customer?") for i in range(3)]
                + [seg(50 + i, "Okay.") for i in range(2)])
        out = [s["text"] for s in self.tm.collapse_loops(segs)]
        self.assertEqual(out, ["Call to order.", "Yeah.", "Aye.", "Aye.", "Aye.", "Aye.", "Aye.",
                               "what happens to the customer?", "Okay.", "Okay."])

    def test_terms_are_short_and_public(self):
        self.assertLessEqual(len(self.tm.TERMS), 60)
        self.assertTrue(all(1 <= len(t.split()) <= 6 for t in self.tm.TERMS))

    def test_split_utterance(self):
        words = [{"text": w, "start": i * 1000, "end": i * 1000 + 900}
                 for i, w in enumerate("Good morning. I call this meeting to order today.".split())]
        out = self.tm.split_utterance({"speaker": "A", "start": 0, "end": 8900, "words": words, "text": "x"})
        self.assertEqual([s["text"] for s in out], ["Good morning. I call this meeting to order today."])
        self.assertEqual(out[0]["speaker"], "A")
        long = [{"text": "word", "start": i * 1000, "end": i * 1000 + 900} for i in range(70)]
        out = self.tm.split_utterance({"speaker": "B", "start": 0, "end": 69900, "words": long})
        self.assertTrue(all(s["end"] - s["start"] <= 31 for s in out))
        self.assertEqual(sum(len(s["text"].split()) for s in out), 70)

    def test_find_takes_longest_video(self):
        lines = "\n".join(json.dumps(v) for v in [
            {"id": "aaaaaaaaaaa", "title": "PSC Administrative Session 4/7/2026", "duration": 61},
            {"id": "bbbbbbbbbbb", "title": "PSC Administrative Session 4/7/2026", "duration": 5400},
            {"id": "ccccccccccc", "title": "PSC Committee Hearings - 4/2/2026", "duration": 3000}])
        with mock.patch.object(self.tm, "yt_dlp", return_value=lines):
            got = self.tm.find("2026-01-01", set(), quiet=True)
        by = {t["id"]: t for t in got}
        self.assertEqual(by["2026-04-07-session"]["url"], "https://www.youtube.com/watch?v=bbbbbbbbbbb")
        self.assertEqual(by["2026-04-07-session"]["others"], ["https://www.youtube.com/watch?v=aaaaaaaaaaa"])
        self.assertEqual(len(got), 2)

    def test_schedule_plist_parses(self):
        import plistlib
        text = self.tm.PLIST_TEXT.format(label="x", runner="/r.sh", log="/l", times=self.tm.plist_times())
        times = plistlib.loads(text.encode())["StartCalendarInterval"]
        self.assertEqual(len(times), 5 * 10 + 2 * 3)
        self.assertIn({"Weekday": 2, "Hour": 11, "Minute": 0}, times)
        self.assertIn({"Weekday": 6, "Hour": 15, "Minute": 0}, times)

    def test_cloud_segments_and_delete(self):
        calls = []
        done = {"status": "completed", "utterances": [
            {"speaker": "A", "start": 0, "end": 2000, "text": "Good morning.",
             "words": [{"text": "Good", "start": 0, "end": 900}, {"text": "morning.", "start": 1000, "end": 2000}]},
            {"speaker": "B", "start": 2500, "end": 4000, "text": "Thank you.", "words": []}]}

        def fake(method, path, key, **kw):
            calls.append((method, path))
            return {"/v2/upload": {"upload_url": "https://cdn.example/u"},
                    "/v2/transcript": {"id": "t1"}}.get(path, done if method == "GET" else {})

        with tempfile.NamedTemporaryFile(suffix=".m4a") as f, \
                mock.patch.object(self.tm, "aai", side_effect=fake), mock.patch("time.sleep"):
            segs = self.tm.cloud_segments(Path(f.name), "k")
        self.assertEqual([(s["speaker"], s["text"]) for s in segs], [("A", "Good morning."), ("B", "Thank you.")])
        self.assertEqual(calls[-1], ("DELETE", "/v2/transcript/t1"))

    def test_cloud_asks_to_keep_voices_apart(self):
        bodies = []
        done = {"status": "completed", "utterances": [{"speaker": "A", "start": 0, "end": 900, "text": "Hi.", "words": []}]}

        def fake(method, path, key, **kw):
            if path == "/v2/transcript":
                bodies.append(json.loads(json.dumps(kw["body"])))
                if len(bodies) == 1 and refuse:
                    raise self.tm.CloudFailed("AssemblyAI said 400 speaker_options is not supported")
                return {"id": "t3"}
            return {"/v2/upload": {"upload_url": "u"}}.get(path, done if method == "GET" else {})

        for refuse in (False, True):
            bodies.clear()
            with tempfile.NamedTemporaryFile(suffix=".m4a") as f, \
                    mock.patch.object(self.tm, "aai", side_effect=fake), mock.patch("time.sleep"):
                self.tm.cloud_segments(Path(f.name), "k", "committee")
            self.assertEqual(bodies[0]["speaker_options"], {"min_speakers_expected": 6, "max_speakers_expected": 16})
            if refuse:  # tried again without the voice settings rather than giving up
                self.assertEqual(len(bodies), 2)
                self.assertNotIn("speaker_options", bodies[1])
            else:
                self.assertEqual(len(bodies), 1)

    def test_agenda_terms(self):
        agendas = {"events": {"x": {"date": "2026-12-10", "files": [
            {"name": "12-10-26_energy_agenda.doc", "text": [
                "R-1. DOCKET NO. 28944: Troup Countywide Safety Plan, and DOCKET NO. 29409: Application of Atlanta Gas "
                "Light Company for Amended Certificate: Consideration. (Janey Chauvet, Nijah James)", "",
                "R-10. DOCKET NO. 55973: Petition of City of Cartersville v. Georgia Power Company: Consideration. "
                "(Benjamin Deitchman)", ""]},
            {"name": "12-10-26_facilities_protection.doc", "text": [
                "C-1. Signed Consent Agreements: (a) DOCKET NO. 56808: J Eady Construction Company LLC;"]},
            {"name": "12-1-26_admin__session_agenda.doc", "text": [
                "C-1. Consideration of GUFPA violations: (a) DOCKET NO. 57238: Construction 57, Inc.;"]}]},
            "y": {"date": "2026-12-11", "files": [{"name": "e.doc", "text": ["R-1. DOCKET NO. 1: Other Co: x. (Pat Roe)"]}]}}}
        got = self.tm.agenda_terms("2026-12-10", agendas)
        self.assertEqual(got, ["Janey Chauvet", "Nijah James", "Troup Countywide Safety Plan",
                               "Benjamin Deitchman", "City of Cartersville", "Georgia Power Company"])
        self.assertNotIn("J Eady Construction Company LLC", got)  # contractors cited for digging stay out
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertEqual(self.tm.agenda_terms("2026-12-10"), [])  # no agendas: the fixed list still goes

    def test_cloud_failure_still_deletes(self):
        calls = []

        def fake(method, path, key, **kw):
            calls.append((method, path))
            if path == "/v2/upload":
                return {"upload_url": "u"}
            if path == "/v2/transcript":
                return {"id": "t2"}
            return {"status": "error", "error": "no credit"} if method == "GET" else {}

        with tempfile.NamedTemporaryFile(suffix=".m4a") as f, \
                mock.patch.object(self.tm, "aai", side_effect=fake), mock.patch("time.sleep"):
            with self.assertRaises(self.tm.CloudFailed):
                self.tm.cloud_segments(Path(f.name), "k")
        self.assertIn(("DELETE", "/v2/transcript/t2"), calls)

    def test_records_drops_speaker_letters_for_now(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            meta, tr = _meeting("2026-11-17-session", "PSC Administrative Session 11-17-2026")
            tr["model"] = "AssemblyAI assemblyai-stt-3-7"
            tr["segments"] = [{"start": 0, "end": 2, "text": "Call to order.", "speaker": "A"}]
            z = tmp / "t.zip"
            with zipfile.ZipFile(z, "w") as zf:
                zf.writestr(f"meetings/{meta['id']}/meta.json", json.dumps(meta))
                zf.writestr(f"meetings/{meta['id']}/transcript.json", json.dumps(tr))
            with mock.patch.object(meetings, "MEETINGS", tmp / "meetings"):
                self.assertEqual(meetings.take(z), [meta["id"]])
            got = json.loads((tmp / "meetings" / meta["id"] / "transcript.json").read_text())
            self.assertEqual(got["segments"], [{"start": 0, "end": 2, "text": "Call to order."}])


class MacScriptDoOne(unittest.TestCase):
    def _run(self, tm, kind, cloud_key, cloud_fails):
        from types import SimpleNamespace as NS
        mid = {"session": "2026-12-10-session", "hearing": "2026-12-09-hearing-57243"}[kind]
        m = {"id": mid, "date": mid[:10], "kind": kind, "title": "t", "url": "https://www.youtube.com/watch?v=abcdefghijk"}
        used = {}

        def fake_dl(*args, **kw):
            out = Path(args[args.index("-o") + 1].replace("%(ext)s", "m4a"))
            out.write_bytes(b"sound")
            out.with_name(f"{mid}.info.json").write_text(json.dumps({"duration": 30, "title": "t"}))

        class Model:
            def transcribe(self, audio, **kw):
                used["local"] = kw
                if "hotwords" in kw:
                    raise TypeError("old version")
                segs = [NS(start=i * 1.0, end=i + 1.0, text=" Yeah.") for i in range(9)]
                return iter(segs), NS(language="en")

        def fake_cloud(audio, key, kind=None, terms=None):
            used["cloud"] = True
            used["kind"], used["terms"] = kind, terms
            if cloud_fails:
                raise tm.CloudFailed("AssemblyAI said 401")
            return [{"start": 0.0, "end": 2.0, "text": "Good morning.", "speaker": "A"}]

        with tempfile.TemporaryDirectory() as out, mock.patch.object(tm, "OUT", Path(out)), \
                mock.patch.object(tm, "yt_dlp", side_effect=fake_dl), mock.patch.object(tm, "decode", return_value=None), \
                mock.patch.object(tm, "cloud_segments", side_effect=fake_cloud), mock.patch.object(tm, "notify"), \
                mock.patch.object(tm, "agenda_terms", return_value=["Nijah James"]):
            tm.do_one(m, lambda: Model(), "small.en", cloud_key)
            tr = json.loads((Path(out) / mid / "transcript.json").read_text())
        return tr, used

    def test_cloud_used_then_local_fallback(self):
        tm = _mac_script()
        tr, used = self._run(tm, "session", "k", cloud_fails=False)
        self.assertEqual(tr["model"], "AssemblyAI assemblyai-stt-3-7")
        self.assertEqual(used["kind"], "session")
        self.assertEqual(used["terms"], tm.TERMS + ["Nijah James"])
        self.assertEqual(tr["segments"][0]["speaker"], "A")
        self.assertNotIn("local", used)
        tr, used = self._run(tm, "session", "k", cloud_fails=True)
        self.assertTrue(used["cloud"])
        self.assertEqual(tr["model"], "faster-whisper small.en")
        self.assertEqual([s["text"] for s in tr["segments"]], ["Yeah."])  # the loop collapsed
        self.assertFalse(used["local"]["condition_on_previous_text"])

    def test_no_key_stays_local(self):
        tm = _mac_script()
        tr, used = self._run(tm, "hearing", None, cloud_fails=False)
        self.assertNotIn("cloud", used)
        self.assertEqual(tr["model"], "faster-whisper small.en")

    def test_hearing_goes_to_cloud_and_is_still_held(self):
        tm = _mac_script()
        from unittest import mock as _m
        with _m.patch.object(tm, "hold", side_effect=lambda segs: ([{**segs[0], "text": tm.HOLD_TEXT}], [{"x": 1}])) as h:
            tr, used = self._run(tm, "hearing", "k", cloud_fails=False)
        self.assertTrue(used["cloud"])
        self.assertTrue(h.called)
        self.assertEqual(tr["segments"][0]["text"], tm.HOLD_TEXT)


class MacScriptRedo(unittest.TestCase):
    def _vids(self, vids):
        return lambda since, skip, quiet=False: [
            {"id": mid, "date": mid[:10], "kind": "session", "title": mid, "length": n, "url": "u", "others": []}
            for mid, n in vids.items() if mid[:10] >= since]

    def test_local_redo_once_and_only_full_videos(self):
        tm = _mac_script()
        done = []

        def do_one(m, *a, **kw):
            (tm.OUT / m["id"]).mkdir(parents=True, exist_ok=True)
            done.append(m["id"])

        vids = self._vids({"2026-04-07-session": 5400, "2026-05-05-session": 157})
        with tempfile.TemporaryDirectory() as out, mock.patch.object(tm, "OUT", Path(out)), \
                mock.patch.object(tm, "find", side_effect=vids), mock.patch.object(tm, "do_one", side_effect=do_one), \
                mock.patch.object(tm, "send", return_value=True) as send, mock.patch.object(tm, "notify"):
            tm.redo_pending(None, None, "small.en", None, set())
            self.assertEqual(done, [])  # nothing without a GitHub key
            tm.redo_pending("k", None, "small.en", None, set())
            tm.redo_pending("k", None, "small.en", None, set())
        self.assertEqual(done, ["2026-04-07-session"])  # once, and not the 157-second one
        self.assertTrue(send.call_args.kwargs["release"])

    def test_cloud_redo_in_batches_newest_first_and_stops_on_failure(self):
        tm = _mac_script()
        have = {f"2026-{m:02d}-01-session" for m in range(1, 11)}
        vids = self._vids({mid: 3600 for mid in have})
        done, fail = [], {"on": None}

        def do_one(m, model, name, cloud, cloud_only=False):
            self.assertTrue(cloud_only)
            if m["id"] == fail["on"]:
                raise tm.CloudFailed("AssemblyAI said 402")
            (tm.OUT / m["id"]).mkdir(parents=True, exist_ok=True)
            done.append(m["id"])

        with tempfile.TemporaryDirectory() as out, mock.patch.object(tm, "OUT", Path(out)), \
                mock.patch.object(tm, "find", side_effect=vids), mock.patch.object(tm, "do_one", side_effect=do_one), \
                mock.patch.object(tm, "send", return_value=True), mock.patch.object(tm, "notify"), \
                mock.patch.object(tm, "REDO_BATCH", 6):
            tm.redo_pending("k", None, "small.en", "aai", have)
            self.assertEqual(done, sorted(have, reverse=True)[:6])
            fail["on"] = "2026-03-01-session"
            tm.redo_pending("k", None, "small.en", "aai", have)
            self.assertEqual(done[-1], "2026-04-01-session")  # stopped at the failure
            fail["on"] = None
            tm.redo_pending("k", None, "small.en", "aai", have)
            tm.redo_pending("k", None, "small.en", "aai", have)
        self.assertEqual(sorted(done), sorted(have))  # each once


def test_transcript_blocks_start_a_paragraph_at_each_named_speaker():
    from harvester import site
    segs = [{"start": 0, "end": 2, "text": "Item R1."}, {"start": 2, "end": 4, "text": "Staff recommends approval.",
            "speaker": "Janey Chauvet", "speaker_role": "Commission Staff"},
            {"start": 4, "end": 5, "text": "Any questions?"}]
    got = site.transcript_blocks(segs)
    assert [(b[1], b[2]) for b in got] == [("Item R1.", None), ("Staff recommends approval.", "Janey Chauvet"),
                                          ("Any questions?", None)]
