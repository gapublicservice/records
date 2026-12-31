"""Unofficial transcripts of Commission administrative sessions and committee
meetings, made by speech-to-text from the Commission's own YouTube stream.

Sessions and committee meetings get no filed transcript, so this is the only
text of what was said. Hearings have a court reporter's transcript in the
docket, which is the record; these are a quicker, searchable stand-in. A hearing
transcript comes with any passage near words like "trade secret" or "closed
session" held back on Paul's computer, and "take" refuses one that wasn't.
The site lists hearing transcripts too (site.HEARING_TRANSCRIPTS_ON), with held passages marked.

    python -m harvester.meetings find [--since 2026-07-01] [--limit 3]
    python -m harvester.meetings pull <youtube url> --date 2026-11-17 --kind session
    python -m harvester.meetings transcribe --id 2026-11-17-session [--model small.en]
    python -m harvester.meetings take psc-transcripts-2026-11-25.zip [--replace]

YouTube turns away GitHub's runners, so transcripts are made on Paul's own
computer with tools/transcribe_meetings.py, which writes a zip; "take" checks
that zip and copies what passes into data/meetings.

Only the audio is downloaded, to transcribe it; no copy of the video is kept or
posted. Each transcript records the stream's address, its title as posted, and
the SHA-256 of the audio that was transcribed.

data/meetings/<id>/meta.json        source page, title, date, kind, duration, audio sha256
data/meetings/<id>/transcript.json  segments with start and end seconds
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from .run import DATA, now_utc, save_json

MEETINGS = DATA / "meetings"
CHANNEL = "https://www.youtube.com/@GeorgiaPSC/streams"
NOTE = ("Unofficial machine transcript, made by speech-to-text from the Commission's "
        "video. It will contain mistakes. A speaker is named only for Commissioners, "
        "Commission Staff and lawyers, and only where something said in the room shows who "
        "it is; a name covers only the lines that carry it. Check any quote and any name "
        "against the video at its time mark.")

# Titles as the channel has posted them since 2018, in many spellings: "PSC Administrative
# Session 11-17-2026", "PSC Administrative Session - 07.06.2021", "Administrative Session 4-2-2024",
# "PSC Committee Hearings - 10/15/20", "PSC Committee Hearings & Special Admin Session - 12/12/2024",
# "PSC Committee Meetings - 03/01/2018", "PSC Public Forum Savannah 9-15-2026". The kind comes from
# how the title starts (or a regular session joined to a special committee); the date is the
# first date in the title. Special sessions and special committee meetings are their own kind,
# "special", and docket, GUFPA and Rule NISI hearings and oral arguments are "hearing".
TITLES = [
    ("session", re.compile(r"^(?:PSC\s+)?Administrative\s+Sess(?:ions?|oins)\b"
                           r"|^PSC\s+Special\s+Energy\s+Committee\b.*&\s*(?:PSC\s+)?Administrative\s+Session\b", re.I)),
    ("committee", re.compile(r"^(?:PSC\s+)?Committee\s+(?:Hearings?|Meetings?)\b", re.I)),
    ("forum", re.compile(r"^(?:PSC\s+)?Public\s+Forums?\b", re.I)),
    ("special", re.compile(r"^(?:PSC\s+)?Special\s+(?:(?:Energy|Telecom)\s+)?"
                           r"(?:Administrative\s+Session|Admin\s+Session|Session|Committee)\b", re.I)),
    # Hearings: a docket number, GUFPA (Gas Utility... facilities protection), Rule NISI or an oral
    # argument, with a date. Several can fall on one day, so their id adds the docket (or "gufpa")
    # and any day or part number: 2025-10-21-hearing-56298-56310-p2.
    ("hearing", re.compile(r"\b(?:Dockets?|Doc\.?)\s*(?:No\.?|#)?\s*\d{3,6}|\bGUFPA\b|\bRule\s+NISI\b"
                           r"|\bOral\s+Argument\b|^Hearing\b", re.I)),
]
DATE = re.compile(r"(?<![\d/.-])(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?![\d/.-])")


def meeting_of(title: str) -> tuple[str, str] | None:
    """(kind, ISO date) for a session or committee stream title, else None."""
    t = (title or "").strip()
    for kind, rx in TITLES:
        if rx.search(t):
            m = DATE.search(t)
            if not m:
                return None
            mo, d, y = map(int, m.groups())
            if y < 100:
                y += 2000
            try:
                return kind, dt.date(y, mo, d).isoformat()
            except ValueError:
                return None
    return None


NUMBER = re.compile(r"(?<![\d/.-])\d{4,6}(?![\d/.-])")


def kind_of(title: str) -> str | None:
    """The kind a title names, whether or not it has a date."""
    t = (title or "").strip()
    return next((kind for kind, rx in TITLES if rx.search(t)), None)


def meeting_id(title: str, date: str | None = None) -> str | None:
    """The id a stream title gets: 2026-11-17-session, or for a hearing
    2026-11-12-hearing-57171, 2025-10-21-hearing-56298-56310-p2, 2026-10-21-hearing-gufpa.
    A hearing whose title has no date takes the date the video was streamed, passed in."""
    got = meeting_of(title)
    if got:
        kind, date = got
    elif kind_of(title) == "hearing" and date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        kind = "hearing"
    else:
        return None
    if kind != "hearing":
        return f"{date}-{kind}"
    t = title or ""
    tag = []
    if re.search(r"\bGUFPA\b", t, re.I):
        tag.append("gufpa")
    if re.search(r"\bRule\s+NISI\b", t, re.I):
        tag.append("nisi")
    for n in NUMBER.findall(t):
        if not (1990 <= int(n) <= 2040) and n not in tag:
            tag.append(n)
    tag = tag[:4] or (["oral"] if re.search(r"\bOral\s+Argument\b", t, re.I) else ["other"])
    day = re.search(r"\bDay\s*(\d{1,2})\b", t, re.I)
    part = re.search(r"\b(?:Part|PT)\s*(\d{1,2})\b", t, re.I)
    if day:
        tag.append(f"d{int(day.group(1))}")
    if part:
        tag.append(f"p{int(part.group(1))}")
    return f"{date}-hearing-" + "-".join(tag)


def mid(date: str, kind: str) -> str:
    return f"{date}-{kind}"


def done(vid: str) -> bool:
    return (MEETINGS / vid / "transcript.json").exists()


def find(since: str, limit: int) -> list[dict]:
    """Session and committee streams on the channel not yet transcribed, oldest first."""
    out = subprocess.run(["yt-dlp", "--flat-playlist", "--dump-json", "--playlist-end", "80", CHANNEL],
                         check=True, capture_output=True, text=True).stdout
    todo = []
    for line in out.splitlines():
        v = json.loads(line)
        vid = meeting_id(v.get("title") or "")
        if not vid:
            continue
        date, kind = vid[:10], vid[11:].split("-")[0]
        if date < since or done(vid) or v.get("live_status") in ("is_live", "is_upcoming"):
            continue
        todo.append({"url": f"https://www.youtube.com/watch?v={v['id']}", "date": date, "kind": kind,
                     "title": v.get("title")})
    todo.sort(key=lambda x: x["date"])
    return todo[:limit]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pull(url: str, date: str, kind: str, work: Path) -> dict:
    vid = mid(date, kind)
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(["yt-dlp", "--no-playlist", "-f", "bestaudio[ext=m4a]/bestaudio", "--write-info-json",
                    "-o", str(work / f"{vid}.%(ext)s"), url], check=True)
    audio = next(p for p in work.glob(f"{vid}.*") if not p.name.endswith(".json"))
    info = json.loads((work / f"{vid}.info.json").read_text())
    meta = {"id": vid, "date": date, "kind": kind, "source_page": info.get("webpage_url") or url,
            "title": info.get("title"), "duration": info.get("duration"), "audio_file": audio.name,
            "audio_sha256": sha256(audio), "pulled": now_utc()}
    save_json(MEETINGS / vid / "meta.json", meta)
    return meta


def transcribe(vid: str, work: Path, model: str) -> dict:
    from faster_whisper import WhisperModel

    audio = next(p for p in work.glob(f"{vid}.*") if not p.name.endswith(".json"))
    m = WhisperModel(model, device="cpu", compute_type="int8")
    segments, info = m.transcribe(str(audio), vad_filter=True, beam_size=5)
    segs = [{"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()}
            for s in segments if s.text.strip()]
    rec = {"id": vid, "model": f"faster-whisper {model}", "language": info.language,
           "made": now_utc(), "note": NOTE, "segments": segs}
    save_json(MEETINGS / vid / "transcript.json", rec)
    return rec


# The same words tools/transcribe_meetings.py holds back from hearing transcripts.
HOLD_WORDS = re.compile(r"trade[\s-]*secrets?|closed\s+(?:session|portion|hearing)|executive\s+session"
                        r"|clear(?:ed|ing)?\s+the\s+(?:room|courtroom|hearing\s+room)|confidential"
                        r"|under\s+seal|proprietary|protective\s+(?:order|agreement)|off\s+the\s+record"
                        r"|in\s+camera|non[\s-]*disclosure", re.I)
HOLD_TEXT = "[Passage held for review]"

ID = re.compile(r"^(\d{4}-\d{2}-\d{2})-(session|committee|forum|special|hearing)(?:-[a-z0-9]+)*$")
YT = re.compile(r"^https://www\.youtube\.com/watch\?v=[\w-]{6,20}$")
META_KEYS = ("id", "date", "kind", "source_page", "title", "duration", "audio_file", "audio_sha256",
             "pulled", "made_with")
TR_KEYS = ("id", "model", "language", "made", "note")


def _check(mid: str, meta: dict, tr: dict) -> str | None:
    """Why a meeting from a zip can't be taken, or None."""
    m = ID.match(mid)
    if not m:
        return "its name isn't a meeting id"
    if meta.get("id") != mid or tr.get("id") != mid:
        return "its files name another meeting"
    if meta.get("date") != m.group(1) or meta.get("kind") != m.group(2):
        return "its date or kind doesn't match its name"
    if meeting_id(meta.get("title") or "", meta.get("date")) != mid:
        return "its video title isn't that meeting or hearing"
    if not YT.match(meta.get("source_page") or ""):
        return "its video address isn't a plain YouTube watch page"
    if not re.fullmatch(r"[0-9a-f]{64}", meta.get("audio_sha256") or ""):
        return "it has no audio fingerprint"
    segs = tr.get("segments")
    if not isinstance(segs, list):
        return "it has no transcript lines"
    for s in segs:
        if not (isinstance(s, dict) and isinstance(s.get("start"), (int, float))
                and isinstance(s.get("end"), (int, float)) and isinstance(s.get("text"), str)):
            return "a transcript line is malformed"
    return None


def add_speakers(mid: str, meta: dict, tr: dict, segs: list[dict]) -> int:
    """Put a name on the lines of a turn that tools/speaker_names.py backs for Records: only
    Commissioners, Commission Staff and lawyers, only where something said in the room shows who
    it is (Paul, Dec 30, 2026). Only "speaker" and "speaker_role" are stored: no speaker letters,
    no confidence, and never a member of the public."""
    import importlib.util
    path = Path(__file__).resolve().parent.parent / "tools" / "speaker_names.py"
    if not path.exists() or not any("speaker" in s for s in tr.get("segments") or []):
        return 0
    spec = importlib.util.spec_from_file_location("speaker_names", path)
    sn = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sn)
    agendas_file = DATA / "index" / "agendas.json"
    agendas = json.loads(agendas_file.read_text()) if agendas_file.exists() else {}
    public = sn.public_turns(sn.name_turns(tr, str(meta.get("date") or mid[:10]), agendas))
    n = 0
    for s in segs:
        for p in public:
            if p["start"] - 0.05 <= s["start"] < p["end"]:
                s["speaker"], s["speaker_role"] = p["speaker"], p["speaker_role"]
                n += 1
                break
    return n


def take(zpath: Path, replace: bool = False) -> list[str]:
    """Copy checked meetings from a zip made by tools/transcribe_meetings.py."""
    import zipfile

    got: dict[str, dict] = {}
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            parts = Path(info.filename).parts
            if len(parts) < 2 or parts[-1] not in ("meta.json", "transcript.json") or info.file_size > 20_000_000:
                continue
            try:
                got.setdefault(parts[-2], {})[parts[-1]] = json.loads(zf.read(info))
            except (json.JSONDecodeError, UnicodeDecodeError):
                print(f"skip {parts[-2]}: {parts[-1]} isn't readable")
    taken = []
    for mid, files in sorted(got.items()):
        meta, tr = files.get("meta.json"), files.get("transcript.json")
        why = "a file is missing" if not (isinstance(meta, dict) and isinstance(tr, dict)) else _check(mid, meta, tr)
        if why:
            print(f"skip {mid}: {why}")
            continue
        if done(mid) and not replace:
            print(f"skip {mid}: already on Records")
            continue
        if (meta.get("kind") == "hearing" and not replace
                and any(HOLD_WORDS.search(s["text"]) for s in tr["segments"] if s["text"] != HOLD_TEXT)):
            print(f"skip {mid}: a passage near confidential words wasn't held for review")
            continue
        clean_meta = {k: meta[k] for k in META_KEYS if k in meta}
        clean_tr = {k: tr[k] for k in TR_KEYS if k in tr}
        clean_tr["note"] = NOTE
        clean_tr["segments"] = [{"start": round(float(s["start"]), 1), "end": round(float(s["end"]), 1),
                                 "text": s["text"].strip()} for s in tr["segments"] if s["text"].strip()]
        add_speakers(mid, meta, tr, clean_tr["segments"])
        save_json(MEETINGS / mid / "meta.json", clean_meta)
        save_json(MEETINGS / mid / "transcript.json", clean_tr)
        taken.append(mid)
        print(f"took {mid}: {len(clean_tr['segments'])} lines")
    return taken


def all_meetings() -> list[dict]:
    """Every transcribed meeting, newest first: meta plus segments."""
    out = []
    for d in sorted(MEETINGS.glob("*/transcript.json")):
        try:
            meta = json.loads((d.parent / "meta.json").read_text())
            tr = json.loads(d.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        out.append({**meta, "segments": tr.get("segments") or [], "model": tr.get("model"),
                    "made": tr.get("made")})
    out.sort(key=lambda m: (m["date"], m["kind"]), reverse=True)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find"); f.add_argument("--since", default="2026-07-01")
    f.add_argument("--limit", type=int, default=3)
    p = sub.add_parser("pull"); p.add_argument("url"); p.add_argument("--date", required=True)
    p.add_argument("--kind", choices=["session", "committee", "forum", "special"], required=True)
    p.add_argument("--work", default="_audio")
    t = sub.add_parser("transcribe"); t.add_argument("--id", required=True)
    t.add_argument("--work", default="_audio"); t.add_argument("--model", default="small.en")
    k = sub.add_parser("take"); k.add_argument("zip"); k.add_argument("--replace", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "find":
        print(json.dumps(find(a.since, a.limit)))
    elif a.cmd == "pull":
        print(json.dumps(pull(a.url, a.date, a.kind, Path(a.work)), indent=1))
    elif a.cmd == "transcribe":
        print(f'{len(transcribe(a.id, Path(a.work), a.model)["segments"])} segments')
    elif a.cmd == "take":
        print(f"{len(take(Path(a.zip), a.replace))} taken")
    return 0


if __name__ == "__main__":
    sys.exit(main())
