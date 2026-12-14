#!/usr/bin/env python3
"""Unofficial transcripts of Georgia PSC administrative sessions, committee
meetings, public forums, special sessions and hearings, made on your own computer.

YouTube turns away the cloud computers that build Public Service Records, so
this script does the one step they can't: it reads the Commission's YouTube
channel from your computer, downloads only the sound of each new session or
committee meeting, turns the speech into text, and packs the results into one
zip file. Upload that zip in the chat and it goes onto Records.

Run it from a terminal:

    python3 transcribe_meetings.py

The first run sets itself up in ~/.psc-transcripts (it downloads the
speech-to-text model and the tools it needs, about 1 GB) and then works through
every meeting since July 1, 2026 that Records doesn't have yet, newest first
(meetings from the last two weeks, then the hearings in PRIORITY, then the rest).
Each finished meeting gets its own zip on your Desktop right away. Later runs
only do the new ones.

To make it automatic on a Mac:

    python3 transcribe_meetings.py --install

That saves a GitHub key you make (it goes into your Mac's Keychain, never into
the chat), and sets the Mac to run this every hour from 11 AM to 8 PM on weekdays,
when the Commission meets, and at 1 PM, 3 PM and 7 PM on weekends, while it is on.
Each run fetches the newest copy of this script from the Records repository,
transcribes any new meeting, and sends each transcript to the Records inbox on GitHub, where it is checked and published. A notice pops up
when one is sent. Undo it all with --uninstall.

Options:
    --limit 2          do at most this many meetings this run
    --since 2026-10-01 skip meetings before this day
    --model small.en   speech-to-text model (medium.en is more accurate, slower)
    --redo ID          make one meeting's transcript again and replace the copy on Records
    --assemblyai-key   save an AssemblyAI key in the Keychain (see below)
    --held             show passages held back from hearing transcripts
    --release ID       put one hearing's held passages back on Records, after reading them

Hearing transcripts hold back any passage near words like "trade secret", "closed
session" or "clear the room". The held text stays on this computer; Records gets
"[Passage held for review]" in its place until it is released.

With an AssemblyAI key saved (--assemblyai-key), every meeting and hearing is sent
to AssemblyAI, which tells voices apart (Speaker A, B, ...) and makes far fewer
mistakes, in minutes rather than hours. Its word list (TERMS) gets that day's agenda
names too: Staff presenters, utilities, companies and places (agenda_terms). It is
asked to keep at least six voices apart in a session or committee meeting (SPEAKERS), because left alone it gave one letter to
several people; tools/speaker_names.py puts names to the letters for checking. Hearings go whole (Paul, Dec 11, 2026:
"Everything, sound whole"), so AssemblyAI hears any trade-secret passage; the
passage is still held back from Records as below. If AssemblyAI fails or the credit
runs out, the meeting is done here as before. The transcript is deleted from
AssemblyAI once it is back. With the key, runs that find nothing new also redo the
transcripts Records already has, a few per run, newest first, each once.

It reads YouTube and the public Records repository on GitHub. Without the key
it uploads nothing and writes files only in ~/.psc-transcripts and the zips it
names. With the key it also sends the finished transcripts to the Records
inbox. The sound file is deleted once it's transcribed.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HOME = Path.home() / ".psc-transcripts"
ENV = HOME / "venv"
OUT = HOME / "meetings"
CHANNEL = "https://www.youtube.com/@GeorgiaPSC/streams"
REPO = "gapublicservice/records"
DONE_URL = f"https://api.github.com/repos/{REPO}/contents/data/meetings"
INBOX_URL = f"https://api.github.com/repos/{REPO}/contents/inbox/transcripts"
SCRIPT_URL = f"https://raw.githubusercontent.com/{REPO}/main/tools/transcribe_meetings.py"
KEY_SERVICE, KEY_ACCOUNT = "psc-transcripts-github", "records"
AAI_SERVICE, AAI_ACCOUNT = "psc-transcripts-assemblyai", "records"
AAI_URL = "https://api.assemblyai.com"
AAI_MODEL = "assemblyai-stt-3-7"
REDO_BATCH = 200  # all of them in one run (Paul, Dec 11: "All in one run")
# Names and words the speech-to-text often gets wrong, given to it as hints. Public officials,
# Commission Staff, companies and program words only: never private parties or their counsel.
TERMS = ["Georgia Public Service Commission", "Chairman Shaw", "Commissioner McDonald",
         "Commissioner Hubbard", "Commissioner Johnson", "Commissioner Wise", "Shelia Edwards",
         "Commissioner Pridemore", "Commissioner Echols", "Reece McAlister", "Sallie Tanner",
         "Tom Bond", "Rob Trokey", "Ben Deitchman", "John Kaduk", "Nancy Tyer", "Tony Wackerly",
         "Michelle Thebert", "Irma Ormeno", "Ruth Somuah", "Tonika Starks", "Georgia Power",
         "Atlanta Gas Light", "Southern Company Gas", "Sequent", "SCANA", "Liberty Utilities",
         "VoltaGrid", "Plant Vogtle", "Oglethorpe Power", "MEAG", "IRP", "GUFPA", "Rule NISI",
         "docket", "intervenor", "stipulation", "tariff", "megawatts", "dekatherms", "CIAC",
         "Universal Service Fund"]
LABEL = "org.gapublicservice.psc-transcripts"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG = HOME / "log.txt"
PACKAGES = ["yt-dlp[default]", "deno", "faster-whisper"]
NOTE = ("Unofficial machine transcript, made by speech-to-text from the Commission's "
        "video. It will contain mistakes, and speakers are not identified. Check any "
        "quote against the video at its time mark.")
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


def say(msg: str) -> None:
    print(msg, flush=True)


def env_bin() -> Path:
    return ENV / ("Scripts" if os.name == "nt" else "bin")


def env_python() -> Path:
    return env_bin() / ("python.exe" if os.name == "nt" else "python")


def in_env() -> bool:
    try:
        return Path(sys.prefix).resolve() == ENV.resolve()
    except OSError:
        return False


# The speech-to-text parts are published ready-made only for these versions
# (Python 3.14 has none yet on Intel Macs, so pip tries to build them and fails).
OK_VERSIONS = ("3.13", "3.12", "3.11", "3.10")


def _version(py: str) -> str | None:
    try:
        r = subprocess.run([py, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                           capture_output=True, text=True, timeout=30)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def pick_python() -> str | None:
    """A Python on this computer that the speech-to-text parts support."""
    if "%d.%d" % sys.version_info[:2] in OK_VERSIONS:
        return sys.executable
    places = ["/opt/homebrew/bin", "/usr/local/bin", "/Library/Frameworks/Python.framework/Versions/Current/bin"]
    for v in OK_VERSIONS:
        for cand in [shutil.which(f"python{v}")] + [f"{d}/python{v}" for d in places]:
            if cand and Path(cand).exists() and _version(cand) == v:
                return cand
    return None


def env_version() -> str | None:
    cfg = ENV / "pyvenv.cfg"
    if not cfg.exists():
        return None
    for line in cfg.read_text().splitlines():
        k, _, val = line.partition("=")
        if k.strip() in ("version", "version_info"):
            return ".".join(val.strip().split(".")[:2])
    return None


def setup() -> None:
    """Make the private Python environment the first time, then rerun inside it."""
    if env_python().exists() and env_version() not in OK_VERSIONS:
        say("Removing an earlier setup that used an unsupported Python.")
        shutil.rmtree(ENV)
    if not env_python().exists():
        py = pick_python()
        if not py:
            have = "%d.%d" % sys.version_info[:2]
            hint = ("Run this, then run the script again:\n\n    brew install python@3.12\n"
                    if shutil.which("brew") else
                    "Install Python 3.12 from python.org, then run the script again.")
            sys.exit(f"This computer's python3 is {have}, and the speech-to-text tools need "
                     f"Python 3.10 to 3.13. {hint}")
        say(f"Setting up for the first time in ~/.psc-transcripts with Python {_version(py)}. "
            "This takes a few minutes.")
        HOME.mkdir(parents=True, exist_ok=True)
        subprocess.run([py, "-m", "venv", str(ENV)], check=True)
    say("Checking the tools are up to date.")
    try:
        subprocess.run([str(env_python()), "-m", "pip", "install", "-q", "--upgrade", "pip"], check=True)
        subprocess.run([str(env_python()), "-m", "pip", "install", "-q", "--upgrade", "--only-binary=av,ctranslate2,onnxruntime,tokenizers", *PACKAGES], check=True)
    except subprocess.CalledProcessError:
        sys.exit("Installing the tools failed (above). Copy what this window says and paste it in the chat.")
    os.environ["PATH"] = str(env_bin()) + os.pathsep + os.environ.get("PATH", "")
    os.environ["PSC_TRANSCRIPTS_READY"] = "1"
    args = [str(env_python()), str(Path(__file__).resolve()), *sys.argv[1:]]
    if os.name == "nt":
        sys.exit(subprocess.run(args).returncode)
    os.execv(args[0], args)


def meeting_of(title: str):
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


def on_records() -> set[str]:
    """Meetings Records already has, from the public repository."""
    try:
        req = urllib.request.Request(DONE_URL, headers={"Accept": "application/vnd.github+json",
                                                        "User-Agent": "psc-transcripts"})
        ctx = None
        try:
            import certifi, ssl
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            pass
        with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
            return {x["name"] for x in json.load(r) if x.get("type") == "dir"}
    except Exception as err:  # 404 before the first transcript, or offline
        if getattr(err, "code", None) != 404:
            say(f"(Couldn't check which meetings Records already has: {err}. Doing all of them.)")
        return set()


class DownloadFailed(Exception):
    """One meeting's download failed. The run skips that meeting and goes on."""


def yt_dlp(*args: str, capture: bool = False, stop_on_fail: bool = True) -> str:
    exe = shutil.which("yt-dlp", path=str(env_bin())) or "yt-dlp"
    r = subprocess.run([exe, *args], capture_output=capture, text=True)
    if r.returncode != 0:
        if capture and r.stderr:
            say(r.stderr.strip()[-2000:])
        if not stop_on_fail:
            raise DownloadFailed("YouTube didn't answer as expected (above)")
        raise SystemExit("YouTube didn't answer as expected (above). Copy what this window says "
                         "and paste it in the chat, and I'll fix the script.")
    return r.stdout if capture else ""


DATES = HOME / "video-dates.json"


def stream_dates(ids: list[str]) -> dict:
    """The day each video was streamed, for hearings whose title has no date. Looked up once
    per video and kept in ~/.psc-transcripts/video-dates.json."""
    try:
        known = json.loads(DATES.read_text())
    except (OSError, ValueError):
        known = {}
    need = [v for v in ids if v not in known]
    if need:
        say(f"Looking up the date of {len(need)} hearing video(s) whose title has no date.")
        exe = shutil.which("yt-dlp", path=str(env_bin())) or "yt-dlp"
        r = subprocess.run([exe, "--skip-download", "--no-warnings", "--ignore-errors", "--print",
                            "%(id)s %(release_date,upload_date)s",
                            *[f"https://www.youtube.com/watch?v={v}" for v in need]],
                           capture_output=True, text=True)
        for line in r.stdout.splitlines():
            vid, _, day = line.strip().partition(" ")
            if re.fullmatch(r"\d{8}", day):
                known[vid] = f"{day[:4]}-{day[4:6]}-{day[6:]}"
        try:
            HOME.mkdir(parents=True, exist_ok=True)
            DATES.write_text(json.dumps(known, indent=1, sort_keys=True) + "\n")
        except OSError:
            pass
    return known


# Hearings Paul asked to have first (Dec 1, 2026), after anything from the last two weeks:
# the 2022 rate case, the 2025 energy plan (IRP) and the May 13, 2026 storm hearing.
PRIORITY = [
    re.compile(r"^2022-\d\d-\d\d-hearing-(?:[a-z0-9]+-)*44280(?:-|$)"),
    re.compile(r"^2025-\d\d-\d\d-hearing-(?:[a-z0-9]+-)*5600[23](?:-|$)"),
    re.compile(r"^2026-05-13-hearing-(?:[a-z0-9]+-)*44280(?:-|$)"),
]
RECENT_DAYS = 14


def is_priority(mid: str) -> bool:
    return any(rx.search(mid) for rx in PRIORITY)


def order(todo: list[dict]) -> list[dict]:
    """Meetings from the last two weeks first, then the priority hearings, then the rest;
    newest first within each."""
    recent = (dt.date.today() - dt.timedelta(days=RECENT_DAYS)).isoformat()
    by_date = sorted(todo, key=lambda x: (x["date"], x["id"]), reverse=True)
    return sorted(by_date, key=lambda x: 0 if x["date"] >= recent else 1 if is_priority(x["id"]) else 2)


def find(since: str, skip: set[str], end: str | None = None, quiet: bool = False) -> list[dict]:
    if not quiet:
        say("Looking at the Commission's YouTube channel.")
    # The channel's Live tab is newest first. 120 videos reach back about 18 months; going
    # further back reads the whole list (a few thousand videos, a minute or two).
    if end is None:
        end = "120" if since >= (dt.date.today() - dt.timedelta(days=365)).isoformat() else "5000"
    out = yt_dlp("--flat-playlist", "--dump-json", "--playlist-end", end, CHANNEL, capture=True)
    vids = []
    for line in out.splitlines():
        try:
            vids.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    undated = [v["id"] for v in vids if v.get("id") and not meeting_of(v.get("title") or "")
               and kind_of(v.get("title") or "") == "hearing"]
    days = stream_dates(undated) if undated else {}
    todo, seen, odd = [], {}, []
    for v in vids:
        title = v.get("title") or ""
        mid = meeting_id(title, days.get(v.get("id")))
        if not mid:
            odd.append(title)
            continue
        if v.get("live_status") in ("is_live", "is_upcoming"):
            continue
        date, kind = mid[:10], mid[11:].split("-")[0]
        if date < since or mid in skip:
            continue
        # A meeting can have more than one video with the same title, when a stream stopped
        # and started again (April 7 and May 5, 2026 each have a one- or two-minute false
        # start). Take the longest one.
        item = {"id": mid, "date": date, "kind": kind, "title": title, "length": v.get("duration") or 0,
                "url": f"https://www.youtube.com/watch?v={v['id']}", "others": []}
        if mid in seen:
            have = seen[mid]
            if item["length"] > have["length"]:
                item["others"] = have["others"] + [have["url"]]
                todo[todo.index(have)] = item
                seen[mid] = item
            else:
                have["others"].append(item["url"])
            continue
        seen[mid] = item
        todo.append(item)
    for t in todo:
        if t["others"] and not quiet:
            say(f"{t['id']} has {len(t['others']) + 1} videos with that title; using the longest "
                f"({clock(t['length'])}). The others: " + ", ".join(t["others"]))
    if odd and end == "5000" and not quiet:
        say(f"{len(odd)} video(s) on the channel don't look like a meeting or hearing by title "
            "and were skipped. A few of them:")
        for t in odd[:15]:
            say("   " + t)
    # Newest first, so the latest meetings are ready to use soonest, with the priority
    # hearings ahead of older meetings.
    return order(todo)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clock(sec: float) -> str:
    s = int(sec)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def decode(path: Path):
    """The sound as 16 kHz mono samples. faster-whisper's own reader passes an
    option newer PyAV versions dropped, so the script reads the file itself."""
    import av
    import numpy as np

    rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
    parts = []
    with av.open(str(path)) as c:
        for frame in c.decode(audio=0):
            frame.pts = None
            parts.extend(f.to_ndarray() for f in rs.resample(frame))
    parts.extend(f.to_ndarray() for f in rs.resample(None))
    if not parts:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(parts, axis=1).reshape(-1).astype(np.float32) / 32768.0


# Hearing transcripts hold back any passage near words that can mean confidential material
# (a trade secret, a closed session, clearing the room), from two minutes before to three
# minutes after. The held text stays on this Mac in held.json, next to the transcript, and
# Records gets a marker in its place. Paul reads them with --held and puts them back with
# --release.
HOLD_WORDS = re.compile(r"trade[\s-]*secrets?|closed\s+(?:session|portion|hearing)|executive\s+session"
                        r"|clear(?:ed|ing)?\s+the\s+(?:room|courtroom|hearing\s+room)|confidential"
                        r"|under\s+seal|proprietary|protective\s+(?:order|agreement)|off\s+the\s+record"
                        r"|in\s+camera|non[\s-]*disclosure", re.I)
HOLD_TEXT = "[Passage held for review]"


def hold(segs: list[dict]) -> tuple[list[dict], list[dict]]:
    """(segments with held runs replaced by a marker, the held runs)."""
    hits = [(s["start"], s["end"], m.group(0).lower()) for s in segs for m in [HOLD_WORDS.search(s["text"])] if m]
    if not hits:
        return segs, []
    out, runs, run = [], [], None
    for s in segs:
        why = [w for a, b, w in hits if a - 120 <= s["start"] <= b + 180]
        if why:
            if run is None:
                run = {"start": s["start"], "end": s["end"], "why": [], "segments": []}
            run["end"] = s["end"]
            run["segments"].append(s)
            run["why"] = sorted(set(run["why"]) | set(why))
            continue
        if run:
            runs.append(run)
            out.append({"start": run["start"], "end": run["end"], "text": HOLD_TEXT})
            run = None
        out.append(s)
    if run:
        runs.append(run)
        out.append({"start": run["start"], "end": run["end"], "text": HOLD_TEXT})
    return out, runs


def collapse_loops(segs: list[dict]) -> list[dict]:
    """Speech-to-text sometimes gets stuck and writes one line over and over ("Yeah." 18
    times, one a second). Keep the first of a run of identical lines when the run is six or
    more, or three or more of a line four words or longer. A real vote's "Aye." repeats at
    most five times, so it stays."""
    out, i = [], 0
    while i < len(segs):
        key = segs[i]["text"].strip().lower()
        j = i
        while j + 1 < len(segs) and segs[j + 1]["text"].strip().lower() == key:
            j += 1
        n = j - i + 1
        if n >= 6 or (n >= 3 and len(key.split()) >= 4):
            out.append(segs[i])
        else:
            out.extend(segs[i:j + 1])
        i = j + 1
    return out


def local_segments(audio: Path, model, dur: float) -> tuple[list[dict], str]:
    """(lines, language) from the speech-to-text model on this computer."""
    opts = dict(vad_filter=True, beam_size=5, condition_on_previous_text=False)
    try:
        segments, info = model.transcribe(decode(audio), hotwords=", ".join(TERMS), **opts)
    except TypeError:  # an older faster-whisper without hotwords
        segments, info = model.transcribe(decode(audio), **opts)
    segs, last = [], -300.0
    for s in segments:
        if s.text.strip():
            segs.append({"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()})
        if s.start - last >= 300:
            last = s.start
            say(f"  {clock(s.start)} of {clock(dur)}")
    return segs, info.language


class CloudFailed(Exception):
    """AssemblyAI didn't make the transcript. The meeting is done on this computer instead."""


def aai(method: str, path: str, key: str, body=None, raw=None, size: int = 0) -> dict:
    headers = {"authorization": key, "User-Agent": "psc-transcripts"}
    data = None
    if raw is not None:
        data, headers["Content-Type"], headers["Content-Length"] = raw, "application/octet-stream", str(size)
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(AAI_URL + path, method=method, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=600, context=_ctx()) as r:
            txt = r.read()
            return json.loads(txt) if txt else {}
    except urllib.error.HTTPError as err:
        try:
            msg = json.load(err).get("error") or ""
        except Exception:
            msg = ""
        raise CloudFailed(f"AssemblyAI said {err.code} {msg}".strip())
    except (urllib.error.URLError, OSError, ValueError) as err:
        raise CloudFailed(f"couldn't reach AssemblyAI ({err})")


def split_utterance(u: dict) -> list[dict]:
    """One speaker's turn as lines of about a sentence, at most 30 seconds each."""
    who = str(u.get("speaker") or "")
    words = u.get("words") or []
    if not words:
        return [{"start": round(u["start"] / 1000, 1), "end": round(u["end"] / 1000, 1),
                 "text": (u.get("text") or "").strip(), "speaker": who}]
    out, cur = [], []
    for w in words:
        cur.append(w)
        long = (w["end"] - cur[0]["start"]) / 1000
        if (w["text"].endswith((".", "?", "!")) and long >= 6) or long >= 30:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return [{"start": round(c[0]["start"] / 1000, 1), "end": round(c[-1]["end"] / 1000, 1),
             "text": " ".join(w["text"] for w in c).strip(), "speaker": who} for c in out]


# How many voices AssemblyAI should keep apart, by kind of meeting. Left to itself it gave a
# three-hour committee meeting four letters for five Commissioners, Staff, lawyers and the public,
# so one letter held several people. A floor and a ceiling keep more voices apart; the ceiling
# isn't set very high, because too high splits one person across letters.
SPEAKERS = {"committee": (6, 16), "session": (6, 16), "special": (5, 16), "hearing": (4, 20), "forum": (3, 24)}


AGENDAS_URL = f"https://raw.githubusercontent.com/{REPO}/main/data/index/agendas.json"
_ITEM = re.compile(r"^(?:[CR]-\d{1,2}|ITEM \d+)\b")
_PRESENTERS = re.compile(r"\(([A-Z][a-zA-Z.'-]+(?: [A-Z][a-zA-Z.'-]+){1,3}(?:(?:, | and )[A-Z][a-zA-Z.'-]+(?: [A-Z][a-zA-Z.'-]+){1,3})*)\)\s*$")
_OPENER = re.compile(r"^(?:Petition|Application|Complaint|Request|Joint Petition)s? (?:of|by|for) (?:the )?", re.I)


def agenda_terms(date: str, agendas: dict | None = None) -> list[str]:
    """Names from that day's Commission agendas, for AssemblyAI's word list: the Staff member
    each item lists in parentheses, and the utilities, companies and places in each docket's
    title. Facilities Protection and Administrative Affairs agendas, and any item about
    digging violations (GUFPA), are left out: they list small contractors and vendors, not
    public figures. Agendas
    don't name lawyers, so none come from here."""
    if agendas is None:
        try:
            req = urllib.request.Request(AGENDAS_URL, headers={"User-Agent": "psc-transcripts"})
            with urllib.request.urlopen(req, timeout=30, context=_ctx()) as r:
                agendas = json.load(r)
        except (urllib.error.URLError, OSError, ValueError):
            return []
    out: list[str] = []

    def add(term: str) -> None:
        term = " ".join(term.replace("\u2019", "'").split()).strip(" ,.;")
        if term and term[0].isalpha() and term[0].isupper() and 1 <= len(term.split()) <= 6 \
                and not term.startswith(("Consideration", "Approval", "Request")) \
                and term not in out and term not in TERMS:
            out.append(term)

    for ev in (agendas.get("events") or {}).values():
        if ev.get("date") != date:
            continue
        for f in ev.get("files") or []:
            name = (f.get("name") or "").lower()
            if "facilit" in name or "affairs" in name:
                continue
            text = f.get("text") or ""
            if isinstance(text, list):
                text = "\n".join(text)
            for para in re.split(r"\n\s*\n", text):
                para = " ".join(para.split())
                if not _ITEM.match(para) or "GUFPA" in para:
                    continue
                m = _PRESENTERS.search(para)
                if m:
                    for who in re.split(r", | and ", m.group(1)):
                        add(who)
                for title in re.findall(r"DOCKET NOS?\.?\s*[\d/ ,]+:\s*([^:]+)", para):
                    title = _OPENER.sub("", title.split(" and DOCKET")[0])
                    for part in re.split(r" v\. |, and |; ", title):
                        part = re.split(r"['\u2019]s\b|\(|,| for | to ", part)[0]
                        add(part)
    return out[:150]


def cloud_segments(audio: Path, key: str, kind: str | None = None, terms: list[str] | None = None) -> list[dict]:
    """Lines with speaker letters from AssemblyAI. Raises CloudFailed."""
    import time
    say("Sending the sound to AssemblyAI.")
    with audio.open("rb") as f:
        url = aai("POST", "/v2/upload", key, raw=f, size=audio.stat().st_size).get("upload_url")
    if not url:
        raise CloudFailed("AssemblyAI didn't take the upload")
    body = {"audio_url": url, "speech_models": [AAI_MODEL], "speaker_labels": True,
            "keyterms_prompt": terms or TERMS}
    if kind in SPEAKERS:
        lo, hi = SPEAKERS[kind]
        body["speaker_options"] = {"min_speakers_expected": lo, "max_speakers_expected": hi}
    try:
        job = aai("POST", "/v2/transcript", key, body=body)
    except CloudFailed as err:
        if "speaker_options" not in body or " 400" not in f" {err}":
            raise
        say(f"{err}. Trying again without the voice settings.")
        body.pop("speaker_options")
        job = aai("POST", "/v2/transcript", key, body=body)
    tid = job.get("id")
    if not tid:
        raise CloudFailed("AssemblyAI didn't start the transcript")
    try:
        start = time.time()
        while True:
            time.sleep(10)
            r = aai("GET", f"/v2/transcript/{tid}", key)
            if r.get("status") == "completed":
                break
            if r.get("status") == "error":
                raise CloudFailed(f"AssemblyAI said: {r.get('error') or 'error'}")
            if time.time() - start > 3 * 3600:
                raise CloudFailed("AssemblyAI took more than three hours")
        segs = [s for u in (r.get("utterances") or []) for s in split_utterance(u) if s["text"]]
        if not segs:
            raise CloudFailed("AssemblyAI sent back no text")
        say(f"AssemblyAI finished: {len(segs)} lines, "
            f"{len({s['speaker'] for s in segs})} speaker(s).")
        return segs
    finally:
        try:  # don't leave a copy of the transcript with AssemblyAI
            aai("DELETE", f"/v2/transcript/{tid}", key)
        except CloudFailed:
            say("(Couldn't delete the transcript from AssemblyAI; it may stay there.)")


def do_one(m: dict, model, model_name: str, cloud_key: str | None = None, cloud_only: bool = False) -> None:
    with tempfile.TemporaryDirectory(prefix="psc-audio-") as tmp:
        work = Path(tmp)
        say(f"Downloading the sound of {m['title']}.")
        # A slow YouTube answer shouldn't end a long backfill: wait longer, retry more, and if
        # it still fails, the meeting is skipped (two in a row still stops the run).
        yt_dlp("--no-playlist", "-q", "--progress", "-f", "bestaudio[ext=m4a]/bestaudio",
               "--socket-timeout", "60", "--retries", "10", "--extractor-retries", "6",
               "--retry-sleep", "extractor:15", "--retry-sleep", "http:10",
               "--write-info-json", "-o", str(work / f"{m['id']}.%(ext)s"), m["url"],
               stop_on_fail=False)
        audio = next(p for p in work.glob(f"{m['id']}.*") if not p.name.endswith(".json"))
        info = json.loads((work / f"{m['id']}.info.json").read_text())
        dur = info.get("duration") or 0
        meta = {"id": m["id"], "date": m["date"], "kind": m["kind"],
                "source_page": info.get("webpage_url") or m["url"], "title": info.get("title"),
                "duration": info.get("duration"), "audio_file": audio.name,
                "audio_sha256": sha256(audio), "pulled": now(), "made_with": "tools/transcribe_meetings.py"}
        segs, made_by, lang = None, f"faster-whisper {model_name}", "en"
        if cloud_key:
            try:
                terms = TERMS + agenda_terms(m["date"])
                if len(terms) > len(TERMS):
                    say(f"Adding {len(terms) - len(TERMS)} name(s) from that day's agendas to the word list.")
                segs, made_by = cloud_segments(audio, cloud_key, m["kind"], terms), f"AssemblyAI {AAI_MODEL}"
            except CloudFailed as err:
                if cloud_only:
                    raise
                say(f"{err}. Doing it on this computer instead.")
                notify(f"AssemblyAI failed for {m['id']} ({err}); doing it on this Mac.")
        if segs is None:
            say(f"Transcribing {clock(dur)} of sound. It prints a time mark every few minutes.")
            segs, lang = local_segments(audio, model(), dur)
        segs = collapse_loops(segs)
        held = []
        d = OUT / m["id"]
        # A hearing whose held passages Paul already read and released isn't held again.
        if m["kind"] == "hearing" and not (d / "held.released.json").exists():
            segs, held = hold(segs)
        rec = {"id": m["id"], "model": made_by, "language": lang,
               "made": now(), "note": NOTE, "segments": segs}
        d.mkdir(parents=True, exist_ok=True)
        if not held and (d / "held.json").exists():
            (d / "held.json").unlink()  # left from an earlier copy; nothing is held in this one
        if held:
            (d / "held.json").write_text(json.dumps({"id": m["id"], "title": meta["title"],
                                                     "video": meta["source_page"], "runs": held},
                                                    indent=1, ensure_ascii=False) + "\n")
            say(f"Held {len(held)} passage(s) for review; they stay on this Mac. See them with --held.")
        (d / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n")
        (d / "transcript.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
        say(f"Done: {m['id']}, {len(segs)} lines. The sound file is deleted.")


def _ctx():
    try:
        import certifi, ssl
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return None


def github_key() -> str | None:
    """The key saved by --install, from the Mac's Keychain (or PSC_GITHUB_TOKEN)."""
    if os.environ.get("PSC_GITHUB_TOKEN"):
        return os.environ["PSC_GITHUB_TOKEN"].strip()
    if sys.platform != "darwin":
        return None
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", KEY_SERVICE, "-a", KEY_ACCOUNT, "-w"],
                       capture_output=True, text=True)
    return r.stdout.strip() or None


def gh(method: str, url: str, key: str, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "psc-transcripts",
                                          "Authorization": f"Bearer {key}", "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=60, context=_ctx()) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as err:
        try:
            return err.code, json.load(err)
        except Exception:
            return err.code, {}


def zip_bytes(mid: str) -> bytes:
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in ("meta.json", "transcript.json"):
            zf.write(OUT / mid / name, f"meetings/{mid}/{name}")
    return buf.getvalue()


def send(mid: str, key: str, release: bool = False, what: str = "") -> bool:
    """Put one meeting's zip in the Records inbox. True if it is there. A release zip
    replaces the transcript Records already has (used to put held passages back, and
    for --redo)."""
    name = f"{mid}.release.zip" if release else f"{mid}.zip"
    what = what or ("Released passages for" if release else "Transcript")
    code, body = gh("PUT", f"{INBOX_URL}/{name}", key,
                    {"message": f"{what} {mid} from Paul's computer (unofficial)",
                     "content": base64.b64encode(zip_bytes(mid)).decode()})
    if code in (200, 201):
        say(f"Sent {mid} to Records. It goes live once GitHub checks it.")
        return True
    if code == 422:  # already waiting in the inbox
        return True
    say(f"Couldn't send {mid} to Records (GitHub said {code}: {body.get('message', '')}).")
    return False


def notify(msg: str) -> None:
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/osascript", "-e",
                        f'display notification {json.dumps(msg)} with title "PSC transcripts"'],
                       capture_output=True)


def pack(ids: list[str], name: str | None = None) -> Path:
    desk = Path.home() / "Desktop"
    where = desk if desk.is_dir() else Path.home()
    z = where / (name or f"psc-transcripts-{dt.date.today().isoformat()}.zip")
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for mid in ids:
            for name in ("meta.json", "transcript.json"):
                zf.write(OUT / mid / name, f"meetings/{mid}/{name}")
    return z


RUNNER = """#!/bin/bash
# Run by launchd. Fetch the newest script, check it parses, then run it.
cd "$HOME/.psc-transcripts" || exit 1
if /usr/bin/curl -fsSL "{url}" -o transcribe_meetings.py.new &&
   "{py}" -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" transcribe_meetings.py.new; then
  mv transcribe_meetings.py.new transcribe_meetings.py
else
  rm -f transcribe_meetings.py.new
fi
echo "=== $(date)"
exec "{py}" transcribe_meetings.py --auto
"""

PLIST_TEXT = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>{runner}</string></array>
  <key>StartCalendarInterval</key>
  <array>
{times}
  </array>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
  <key>ProcessType</key><string>Background</string>
  <key>Nice</key><integer>10</integer>
</dict>
</plist>
"""


# Every hour from 11 AM to 8 PM Monday to Friday, when the Commission meets, so a
# meeting is picked up soon after its video is posted; 1 PM, 3 PM and 7 PM on weekends.
# A run that finds nothing new takes a few seconds.
SCHEDULE = [(day, hour) for day in range(1, 6) for hour in range(11, 21)] + \
           [(day, hour) for day in (0, 6) for hour in (13, 15, 19)]
WHEN = "every hour from 11 AM to 8 PM on weekdays and at 1 PM, 3 PM and 7 PM on weekends"


def plist_times() -> str:
    return "\n".join(f"    <dict><key>Weekday</key><integer>{d}</integer><key>Hour</key><integer>{h}</integer>"
                     f"<key>Minute</key><integer>0</integer></dict>" for d, h in SCHEDULE)


def aai_key() -> str | None:
    """The AssemblyAI key saved by --assemblyai-key (or PSC_ASSEMBLYAI_KEY)."""
    if os.environ.get("PSC_ASSEMBLYAI_KEY"):
        return os.environ["PSC_ASSEMBLYAI_KEY"].strip()
    if sys.platform != "darwin":
        return None
    r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", AAI_SERVICE, "-a", AAI_ACCOUNT, "-w"],
                       capture_output=True, text=True)
    return r.stdout.strip() or None


def aai_works(key: str) -> bool:
    try:
        aai("GET", "/v2/transcript?limit=1", key)
        return True
    except CloudFailed as err:
        say(f"({err})")
        return False


def save_aai_key() -> int:
    if sys.platform != "darwin":
        sys.exit("--assemblyai-key saves into a Mac's Keychain. Elsewhere, set PSC_ASSEMBLYAI_KEY.")
    say("""
Save your AssemblyAI key on this Mac.

  1. Sign in at https://www.assemblyai.com/dashboard and copy your API key.
  2. Never paste it in the chat. When the next line asks for "password data",
     paste it here instead (nothing shows as you paste), press Return, and paste
     it again if asked. It is saved in your Mac's Keychain.
""")
    subprocess.run(["/usr/bin/security", "add-generic-password", "-U", "-s", AAI_SERVICE,
                    "-a", AAI_ACCOUNT, "-w"])
    key = aai_key()
    if not key:
        sys.exit("The key wasn't saved. Run this again with --assemblyai-key.")
    if not aai_works(key):
        sys.exit("AssemblyAI didn't accept that key. Copy it again from the dashboard and run "
                 "this again with --assemblyai-key.")
    say("The key works. From the next run, meetings and hearings go to AssemblyAI. "
        "To stop that: security delete-generic-password -s " + AAI_SERVICE)
    return 0


def install() -> int:
    if sys.platform != "darwin":
        sys.exit("--install sets up a Mac. On another computer, run the script by hand.")
    key = github_key()
    if key and gh("GET", f"https://api.github.com/repos/{REPO}", key)[1].get("permissions", {}).get("push"):
        say("Your GitHub key is already saved and works.")
    else:
        say("""
Step 1 of 2: make a GitHub key that can only add files to the Records repository.

  1. Open https://github.com/settings/personal-access-tokens/new in your browser.
  2. Token name: PSC transcripts. Expiration: 1 year (or what you like).
  3. Resource owner: gapublicservice.
  4. Repository access: Only select repositories, then pick gapublicservice/records.
  5. Permissions: Repository permissions, Contents, set to Read and write.
  6. Generate the token and copy it.

Never paste it in the chat. When the next line asks for "password data", paste
it here instead (nothing shows as you paste), press Return, and paste it again
if asked. It is saved in your Mac's Keychain.
""")
        subprocess.run(["/usr/bin/security", "add-generic-password", "-U", "-s", KEY_SERVICE,
                        "-a", KEY_ACCOUNT, "-w"])
        key = github_key()
        if not key:
            sys.exit("The key wasn't saved. Run this again with --install.")
        code, body = gh("GET", f"https://api.github.com/repos/{REPO}", key)
        if not body.get("permissions", {}).get("push"):
            sys.exit(f"GitHub didn't accept that key for {REPO} (it said {code}). Check steps 3 to 5, "
                     "then run this again with --install.")
        say("The key works.")
    say(f"Step 2 of 2: setting the Mac to run this {WHEN}.")
    HOME.mkdir(parents=True, exist_ok=True)
    shutil.copy(Path(__file__).resolve(), HOME / "transcribe_meetings.py")
    runner = HOME / "run.sh"
    runner.write_text(RUNNER.format(url=SCRIPT_URL, py=env_python()))
    runner.chmod(0o755)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_text(PLIST_TEXT.format(label=LABEL, runner=runner, log=LOG, times=plist_times()))
    uid = str(os.getuid())
    subprocess.run(["/bin/launchctl", "bootout", f"gui/{uid}", str(PLIST)], capture_output=True)
    r = subprocess.run(["/bin/launchctl", "bootstrap", f"gui/{uid}", str(PLIST)], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"The Mac didn't take the schedule: {r.stderr.strip()}. Paste this in the chat.")
    say(f"""
All set. {WHEN[0].upper() + WHEN[1:]}, while this Mac is on and awake, it checks
for new meetings and sends their transcripts to Records. If the Mac is asleep
then, it runs when it wakes. What it did is written to {LOG}.
To stop it: python3 ~/.psc-transcripts/transcribe_meetings.py --uninstall""")
    return 0


def uninstall() -> int:
    if PLIST.exists():
        subprocess.run(["/bin/launchctl", "bootout", f"gui/{os.getuid()}", str(PLIST)], capture_output=True)
        PLIST.unlink()
    subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", KEY_SERVICE, "-a", KEY_ACCOUNT],
                   capture_output=True)
    say("Stopped. The schedule and the saved key are removed from this Mac. To cancel the key "
        "itself, delete \"PSC transcripts\" at https://github.com/settings/personal-access-tokens.")
    return 0


def show_held() -> int:
    """Print every passage held back from Records, for Paul to read."""
    files = sorted(OUT.glob("*/held.json"), reverse=True)
    if not files:
        say("Nothing is held. Every transcript went to Records whole.")
        return 0
    for f in files:
        h = json.loads(f.read_text())
        say(f"\n=== {h['id']}  {h.get('title') or ''}")
        for r in h["runs"]:
            link = f"{h.get('video') or ''}&t={int(r['start'])}s" if h.get("video") else ""
            say(f"--- {clock(r['start'])} to {clock(r['end'])}  (words: {', '.join(r['why'])})  {link}")
            for seg in r["segments"]:
                say("  " + seg["text"])
    say("\nTo put a meeting's held passages back on Records: "
        "python3 transcribe_meetings.py --release <id>")
    return 0


def release(mid: str) -> int:
    """Put a meeting's held passages back into its transcript and send it to Records."""
    f = OUT / mid / "held.json"
    if not f.exists():
        say(f"Nothing is held for {mid}. (Ids with held passages: "
            + (", ".join(p.parent.name for p in OUT.glob("*/held.json")) or "none") + ")")
        return 1
    runs = {(r["start"], r["end"]): r["segments"] for r in json.loads(f.read_text())["runs"]}
    tf = OUT / mid / "transcript.json"
    tr = json.loads(tf.read_text())
    segs = []
    for seg in tr["segments"]:
        back = runs.get((seg["start"], seg["end"])) if seg["text"] == HOLD_TEXT else None
        segs.extend(back if back else [seg])
    tr["segments"] = segs
    tf.write_text(json.dumps(tr, indent=1, ensure_ascii=False) + "\n")
    key = github_key()
    if not key:
        say("No saved GitHub key on this Mac, so it couldn't be sent. Run with --install first.")
        return 1
    if send(mid, key, release=True):
        f.rename(f.with_name("held.released.json"))
        say(f"{mid} goes back to Records whole once GitHub checks it.")
        return 0
    return 1


# Meetings first made from a short false-start video, to make again once from the full one
# (Paul, Dec 11, 2026: "Redo both"). A scheduled run does one of these only when no new
# meeting is waiting, and marks it done on this Mac so it never repeats.
REDO = ["2026-04-07-session", "2026-05-05-session"]
REDO_MIN = 600  # the full video must be at least ten minutes, or it is left alone


def stay_awake() -> None:
    """Keep the Mac from going to sleep partway through, and only while this run lasts.
    caffeinate exits by itself when this process ends, so the Mac can sleep again after."""
    if sys.platform == "darwin" and os.path.exists("/usr/bin/caffeinate") and not getattr(stay_awake, "on", False):
        try:
            subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            stay_awake.on = True
        except OSError:
            pass


def redo_pending(key: str | None, model, model_name: str, cloud: str | None, have: set[str]) -> None:
    """In a run with nothing new: with an AssemblyAI key, redo up to REDO_BATCH of the
    transcripts Records has through AssemblyAI, newest first, each once (Paul, Dec 11,
    2026: everything through AssemblyAI). Without one, redo the REDO list on this computer."""
    if not key:
        return
    if not cloud:
        for mid in REDO:
            mark = OUT / mid / ".redone"
            if mark.exists():
                continue
            m = next((t for t in find(mid[:10], set(), quiet=True) if t["id"] == mid), None)
            if not m or m["length"] < REDO_MIN:
                say(f"Not redoing {mid}: no video of ten minutes or more found.")
                continue
            say(f"Making {mid} again from its full video ({clock(m['length'])}).")
            do_one(m, model, model_name)
            if send(mid, key, release=True, what="Redone transcript of"):
                mark.write_text(now() + "\n")
                notify(f"Redone transcript of {m['title']} sent to Records.")
        return
    want = sorted((mid for mid in have if not (OUT / mid / ".assemblyai").exists()), reverse=True)
    if not want:
        return
    stay_awake()
    say(f"{len(want)} transcript(s) on Records still to redo through AssemblyAI; doing up to {REDO_BATCH}.")
    vids = {t["id"]: t for t in find(min(mid[:10] for mid in want), set(), quiet=True)}
    done = 0
    for mid in want:
        if done >= REDO_BATCH:
            break
        m = vids.get(mid)
        if not m or (mid in REDO and m["length"] < REDO_MIN):
            say(f"Not redoing {mid}: no matching video found on the channel.")
            (OUT / mid).mkdir(parents=True, exist_ok=True)
            (OUT / mid / ".assemblyai").write_text("no video " + now() + "\n")
            continue
        try:
            do_one(m, model, model_name, cloud, cloud_only=True)
        except CloudFailed as err:
            say(f"Stopped redoing for this run: {err}.")
            notify(f"AssemblyAI redo stopped ({err}).")
            return
        if send(mid, key, release=True, what="AssemblyAI transcript of"):
            (OUT / mid / ".assemblyai").write_text(now() + "\n")
            done += 1


def redo(mid: str, key: str | None, model, model_name: str, cloud_for) -> int:
    """Make one meeting's transcript again from its longest video and send it to Records in
    place of the copy there (for a meeting first done from a short false-start video)."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[a-z0-9-]+", mid):
        say(f"{mid} isn't a meeting id like 2026-04-07-session.")
        return 1
    m = next((t for t in find(mid[:10], set()) if t["id"] == mid), None)
    if not m:
        say(f"Couldn't find a video for {mid} on the channel.")
        return 1
    say(f"Making {mid} again from {m['url']} ({clock(m['length'])}).")
    do_one(m, model, model_name, cloud_for(m))
    if not key:
        z = pack([mid], f"psc-transcript-{mid}.zip")
        say(f"No saved GitHub key, so it wasn't sent. The zip is here: {z}")
        return 1
    return 0 if send(mid, key, release=True, what="Redone transcript of") else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", default="2026-07-01")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--model", default="small.en")
    ap.add_argument("--install", action="store_true", help="run it automatically on this Mac")
    ap.add_argument("--uninstall", action="store_true", help="stop running it automatically")
    ap.add_argument("--held", action="store_true", help="show passages held back from hearing transcripts")
    ap.add_argument("--release", metavar="ID", help="put one meeting's held passages back on Records")
    ap.add_argument("--redo", metavar="ID", help="make one meeting's transcript again and replace it on Records")
    ap.add_argument("--assemblyai-key", action="store_true", help="save an AssemblyAI key in the Keychain")
    ap.add_argument("--auto", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.uninstall:
        return uninstall()
    if a.held:
        return show_held()
    if a.release:
        return release(a.release.strip())
    if not in_env() or not os.environ.get("PSC_TRANSCRIPTS_READY"):
        setup()
        return 0
    if a.assemblyai_key:  # after setup, so the check uses the private Python's certificates
        return save_aai_key()
    if a.install:
        install()
        say("\nStarting the first run now. Leave this window open, or close it and the "
            "next scheduled run will pick up where it stopped.\n")
    import fcntl
    HOME.mkdir(parents=True, exist_ok=True)
    lock = open(HOME / "run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        say("Another run is already going on this computer. Leaving it to finish.")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    key = github_key()
    cloud = aai_key()
    loaded = {}

    def model():
        if "m" not in loaded:
            from faster_whisper import WhisperModel
            say("Loading the speech-to-text model (the first time, this downloads it).")
            loaded["m"] = WhisperModel(a.model, device="cpu", compute_type="int8")
        return loaded["m"]

    def cloud_for(m: dict) -> str | None:
        """Every meeting and hearing goes to AssemblyAI when its key is saved."""
        return cloud

    if a.redo:
        return redo(a.redo.strip(), key, model, a.model, cloud_for)
    have = on_records()
    made_here = {p.parent.name for p in OUT.glob("*/transcript.json")}
    sent: list[str] = []
    if key:
        for mid in sorted(made_here - have, reverse=True):
            if send(mid, key):
                sent.append(mid)
    todo = find(a.since, have | made_here)
    waiting = sorted(made_here - have)
    if a.limit:
        todo = todo[:a.limit]
    if not todo:
        try:
            redo_pending(key, model, a.model, cloud, have)
        except (Exception, SystemExit) as err:
            say(f"Couldn't redo the older meetings this run ({err}).")
    if not todo and not waiting:
        say("Records already has every meeting and hearing. Nothing to do.")
        return 0
    if todo:
        say(f"{len(todo)} meeting(s) to transcribe: " + ", ".join(m["id"] for m in todo))
        stay_awake()
        fails, tried, done_n = 0, set(), 0
        while todo:
            m = todo[0]
            tried.add(m["id"])
            try:
                do_one(m, model, a.model, cloud_for(m))
                if key and send(m["id"], key):
                    sent.append(m["id"])
                    notify(f"Transcript of {m['title']} sent to Records.")
                else:
                    one = pack([m["id"]], f"psc-transcript-{m['id']}.zip")
                    say(f"Ready to upload now, while the rest keep going: {one}")
                fails = 0
            except SystemExit:
                raise
            except Exception as err:
                fails += 1
                say(f"Skipped {m['id']}: {err}")
                if fails >= 2:
                    say("Two meetings in a row failed the same way, so I stopped. Copy what this "
                        "window says and paste it in the chat.")
                    notify("Transcripts stopped on an error. Details are in ~/.psc-transcripts/log.txt.")
                    break
            done_n += 1
            if a.limit and done_n >= a.limit:
                break
            # Look again after each meeting, so one posted while older ones are being
            # worked through goes next instead of waiting behind them. Only the newest 30
            # videos: anything older is already on the list.
            todo = [t for t in todo if t["id"] not in tried]
            try:
                skip = have | {p.parent.name for p in OUT.glob("*/transcript.json")} | tried
                fresh = [t for t in find(a.since, skip, end="30", quiet=True)
                         if t["id"] not in {x["id"] for x in todo}]
                if fresh:
                    say("New on the channel since this run started: " + ", ".join(t["id"] for t in fresh))
                todo = order(fresh + todo)
            except (Exception, SystemExit) as err:
                say(f"Couldn't look at the channel again ({err}); going on with the list I have.")
    held = sorted(p.parent.name for p in OUT.glob("*/held.json"))
    if held:
        say(f"{len(held)} hearing transcript(s) have passages held back for your review: "
            + ", ".join(held) + ". Read them with: python3 transcribe_meetings.py --held")
    ids = sorted({p.parent.name for p in OUT.glob("*/transcript.json")} - have - set(sent))
    if key and not ids:
        say(f"All done. {len(sent)} transcript(s) sent to Records this run." if sent else "Nothing new this run.")
        return 0
    if not ids:
        say("Nothing new was made this time.")
        return 1
    z = pack(ids)
    say("")
    say(f"All done. {len(ids)} transcript(s) are in this file:")
    say(f"  {z}")
    say("Upload it in the chat and I'll put them on Records.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
