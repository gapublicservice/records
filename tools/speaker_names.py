#!/usr/bin/env python3
"""Put names to AssemblyAI's speaker letters, with a confidence for each.

    python3 tools/speaker_names.py TRANSCRIPT [--agendas data/index/agendas.json] [--json OUT]

TRANSCRIPT is a transcript.json with a "speaker" letter on each line (as
transcribe_meetings.py makes it with AssemblyAI), or a release zip holding one.
Records doesn't show speakers yet; this is for checking how well the letters can
be named before Paul decides whether they go on the site.

AssemblyAI tells voices apart but doesn't know who anyone is, and in a long
Commission meeting it often gives two or more people the same letter. So names
are worked out turn by turn (a turn is a run of lines with one letter), from what
is said in the room, never from the letter alone:

  - said their own name: "Robert Highsmith with Holland & Knight on behalf of
    Atlanta Gas Light", "My name is Maritza Rivera"                       (strong)
  - thanked by name right after: "Thank you, Miss Tyer."                  (good)
  - called by name right before: "... Commissioner Hubbard."  "Morning, Nancy."
                                                                          (good)
  - the Staff member the agenda lists for an item they start presenting:
    "R1 is docket 28944 ..." with "(Janey Chauvet)" on the agenda          (weak)

Two clues that agree make a match "high"; one strong clue is "high"; one good
clue is "medium"; the agenda alone, or a name carried from an earlier turn with
the same letter, is "low"; clues that disagree, or a turn that holds a hand-off
in its middle (more than one person under one letter), is "unsure".

Names are written as the Commission's filings write them where the person is on
the roster below (public officials and Commission Staff). Anyone else keeps the
name as it was heard, marked "as heard", because the transcript's spelling is a
guess.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import zipfile
from pathlib import Path

# Commissioners, with the days they sat (inclusive, ISO dates; None = open).
COMMISSIONERS = [
    ("Jason Shaw", "Shaw", None, None),
    ("Lauren \"Bubba\" McDonald", "McDonald", None, None),
    ("Tim Echols", "Echols", None, "2026-01-13"),
    ("Fitz Johnson", "Johnson", None, "2026-01-13"),
    ("Peter Hubbard", "Hubbard", "2026-01-01", None),
    ("Alicia M. Johnson", "Johnson", "2026-01-01", None),
    ("Tricia Pridemore", "Pridemore", None, "2026-09-09"),
    ("Stan Wise", "Wise", "2026-09-10", None),
    ("Shelia Edwards", "Edwards", "2027-01-01", None),
]
CHAIRMAN = [("Jason Shaw", None, None)]
# Commission Staff and leadership as Commission filings name them. "heard" is how
# transcripts have caught a name, a lead only.
STAFF = {
    "Reece McAlister": [], "Sallie Tanner": [], "Tom Bond": [], "Rob Trokey": [],
    "Ben Deitchman": ["Benjamin Deitchman"], "John Kaduk": [], "Jason Forsythe": [],
    "Justin Pawluk": [], "Chris Collado": [], "Keimani Harvey": [], "Nancy Tyer": ["Tyre"],
    "Tony Wackerly": [], "Janey Chauvet": ["Janie"], "Irma Ormeno": [], "Erica Wilson": [],
    "Michelle Thebert": [], "Maritza Rivera": [], "Tonika Starks": [], "Ruth Somuah": [],
    "Steve Roetger": [], "Antonio Alera": [], "Alicia McBride": [], "William Threatt": [],
    "Tom Newsome": [], "Shemetha Jones": [], "Arni Parikh": [], "Jamie Barber": [],
}

WEIGHT = {"self": 3, "thanked": 2, "called": 2, "agenda": 1}
_WORD = r"[A-Z](?:'[A-Z])?[a-z]+(?:[A-Z][a-z]+)?"  # McDonald, O'Neal
_NAME = rf"{_WORD}(?:[- ]{_WORD}){{0,2}}"
_SELF = [
    re.compile(rf"\b(?:[Mm]y name is|[Tt]his is|I'm|I am)\s+({_NAME})"),
    re.compile(rf"(?:^|(?<!Mr)(?<!Ms)(?<!Mrs)(?<!Dr)[.!?]\s+)({_NAME} {_WORD}) (?:with|from|here (?:for|on behalf of)|on behalf of)\b"),
]
_TITLE = r"(?:Commissioner|Chairman|Vice[- ]Chairman|Director|Mr\.|Ms\.|Mrs\.|Miss|Dr\.)"
_THANKS = re.compile(rf"^\W*(?:(?:All right|Okay|OK|Well)[.,]?\s+)?[Tt]hank(?:s| you),?\s+((?:{_TITLE}\s+)?{_NAME})\b")
_CALL_END = re.compile(rf"(?:^|(?<!Mr)(?<!Ms)(?<!Mrs)(?<!Dr)[.!?,]\s+|\b(?:and|morning|afternoon|ahead|please),?\s+)((?:{_TITLE}\s+)?{_NAME})"
                       rf"(?:,\s*[a-z ]{{2,30}}(?:,\s*please)?)?[.?!]?\s*$")
_GREETING = re.compile(r"^\W*(?:(?:Good )?(?:morning|afternoon)|Hello|Hi)\b[^.!?]{0,40}[.!?]?\s*", re.I)
_ITEM_START = re.compile(r"^\W*(?:(?:Good )?(?:morning|afternoon)[^.!?]{0,30}[.!?,]\s*)?"
                         r"(?:(?:Item|Agenda item)\s+)?([CR])[- ]?(\d{1,2})\b(?:\s+is|\s*,)", re.I)
_HANDOFF = re.compile(rf"[.!?]\s+(?:(?:All right|Okay),?\s+)?[Tt]hank you,?\s+(?:{_TITLE}\s+)?{_NAME}\.\s+\S"
                      r"|[.!?]\s+Good (?:morning|afternoon),? Commissioners\b")
_AGENDA_PRESENTER = re.compile(r"^([CR])-(\d{1,2})\..*\(([A-Z][a-zA-Z.', -]+)\)\s*$", re.S)
# Words that mean a heard "name" is an office or an organization, not a person.
NOT_PEOPLE = {"Georgia", "Power", "Hearing", "Officer", "City", "Council", "Chair", "Vice", "Company", "County",
              "Staff", "Commission", "Unit", "Department", "Committee", "Public", "Service", "Electric", "Gas",
              "EMC", "Light", "Atlanta", "Southern", "Energy", "Advocacy", "Interest", "Attorney", "General"}
NOT_NAMES = {"Commissioners", "Commission", "Staff", "Chairman", "Everyone", "Good", "Morning", "All",
             "Okay", "Item", "Docket", "Questions", "Yes", "No", "Thank", "Sorry"}


def commissioners_on(date: str) -> dict[str, str]:
    """Surname -> full name for Commissioners sitting on that day."""
    out = {}
    for full, last, start, end in COMMISSIONERS:
        if (start is None or date >= start) and (end is None or date <= end):
            out[last] = full
    return out


def load(path: str) -> dict:
    p = Path(path)
    if p.suffix == ".zip":
        with zipfile.ZipFile(p) as z:
            name = next(n for n in z.namelist() if n.endswith("transcript.json"))
            return json.loads(z.read(name))
    return json.loads(p.read_text())


def agenda_presenters(agendas: dict, date: str) -> dict[str, list[str]]:
    """'R1' -> Staff names the agenda lists in parentheses for that item, that day."""
    out: dict[str, list[str]] = {}
    for ev in (agendas.get("events") or {}).values():
        if ev.get("date") != date:
            continue
        for f in ev.get("files") or []:
            text = f.get("text") or ""
            if isinstance(text, list):
                text = "\n".join(text)
            for para in re.split(r"\n\s*\n", text):
                m = _AGENDA_PRESENTER.match(" ".join(para.split()))
                if m:
                    for who in re.split(r",\s*|\s+and\s+", m.group(3)):
                        if re.fullmatch(r"[A-Z][a-zA-Z.'-]+(?: [A-Z][a-zA-Z.'-]+){1,3}", who.strip()):
                            out.setdefault(f"{m.group(1).upper()}{int(m.group(2))}", []).append(who.strip())
    return out


def turns_of(segs: list[dict]) -> list[dict]:
    out: list[dict] = []
    for s in segs:
        who = s.get("speaker")
        if out and out[-1]["letter"] == who:
            out[-1]["text"] += " " + s["text"]
            out[-1]["end"] = s["end"]
            out[-1]["lines"] += 1
        else:
            out.append({"letter": who, "start": s["start"], "end": s["end"], "text": s["text"], "lines": 1})
    return out


class Roster:
    def __init__(self, date: str):
        self.date = date
        self.comm = commissioners_on(date)
        self.staff = dict(STAFF)
        self.first: dict[str, list[str]] = {}
        for full, heard in self.staff.items():
            for f in [full.split()[0]] + [h for h in heard if " " not in h and h[0].isupper()]:
                self.first.setdefault(f, []).append(full)

    def add_staff(self, full: str) -> None:
        self.staff.setdefault(full, [])
        self.first.setdefault(full.split()[0], []).append(full)

    def resolve(self, raw: str) -> tuple[str | None, str]:
        """A heard name or title+name -> (name as filings write it or as heard, how)."""
        raw = raw.strip()
        words = raw.split()
        title = words[0] if re.fullmatch(_TITLE, words[0]) else None
        rest = words[1:] if title else words
        if not rest or rest[0] in NOT_NAMES:
            return None, ""  # "Mr. Chairman" may be a committee's chair, not the Chairman
        name = " ".join(rest)
        if title in ("Commissioner", "Chairman", "Vice-Chairman", "Vice Chairman") or (title is None and len(rest) == 1 and rest[0] in self.comm):
            last = rest[-1]
            if last in self.comm:
                return self.comm[last], "roster"
            close = difflib.get_close_matches(last, list(self.comm), n=1, cutoff=0.8)
            return (self.comm[close[0]], "roster") if close else (None, "")
        # Staff: full name, then surname, then a first name that only one person has.
        for full, heard in self.staff.items():
            if name == full or name in heard:
                return full, "roster"
            if len(rest) == 1 and rest[0] == full.split()[-1]:
                return full, "surname"
            if len(rest) > 1 and difflib.SequenceMatcher(None, name.lower(), full.lower()).ratio() > 0.85:
                return full, "roster"
        if len(rest) == 1:
            cands = self.first.get(rest[0], [])
            if len(cands) == 1:
                return cands[0], "first name"
            if title in ("Miss", "Ms.", "Mrs.", "Mr.", "Dr.", "Director"):
                close = [f for f in self.staff if difflib.SequenceMatcher(None, rest[0], f.split()[-1]).ratio() > 0.8]
                if len(close) == 1:
                    return close[0], "surname"
            return None, ""
        if len(rest) >= 2 and not set(rest) & NOT_PEOPLE:
            return name, "as heard"
        return None, ""


def _sentences(text: str) -> list[str]:
    return [x for x in re.split(r"(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bDr\.)(?<=[.!?])\s+", text.strip()) if x]


_ORG = re.compile(r"\b(?:on behalf of|represent(?:ing|s)?|with|from)\s+(?:the\s+)?([A-Z][\w&.'-]*(?:\s+(?:[A-Z][\w&.'-]*|of|and|&))*)")
_FILLER = re.compile(r"^(?:Uh|Um|So|And|Yes|Okay|Hi|Hello)\s+")


def _role(name: str, how: str, sentence: str, roster: "Roster") -> str:
    if name in roster.comm.values():
        return "Commissioner"
    if name in roster.staff:
        return "Commission Staff"
    m = _ORG.search(sentence)
    if m and re.search(r"\b(?:Unit|Staff|Division)\b", m.group(1)):
        return "Commission Staff (as heard)"
    if m and not re.match(r"(?:Georgia|Decatur|Atlanta)\b\s*$", m.group(1)):
        return "for " + m.group(1).strip()
    return "member of the public"


def name_turns(tr: dict, date: str, agendas: dict | None = None) -> list[dict]:
    roster = Roster(date)
    presenters = agenda_presenters(agendas or {}, date)
    for names in presenters.values():  # the agenda lists Commission Staff presenters
        for n in names:
            if roster.resolve(n)[1] != "roster":
                roster.add_staff(n)
    turns = turns_of(tr.get("segments") or [])
    votes: list[dict[str, list[str]]] = [dict() for _ in turns]
    how: list[dict[str, str]] = [dict() for _ in turns]
    roles: list[dict[str, str]] = [dict() for _ in turns]

    def vote(i: int, raw: str | None, kind: str, sentence: str = "") -> str | None:
        if not (0 <= i < len(turns)):
            return None
        name, h = roster.resolve(_FILLER.sub("", raw or ""))
        if name:
            votes[i].setdefault(name, []).append(kind)
            how[i].setdefault(name, h)
            roles[i].setdefault(name, _role(name, h, sentence, roster))
        return name

    for i, t in enumerate(turns):
        text = t["text"]
        sents = _sentences(text)
        t["fresh"] = bool(_GREETING.match(text))
        t["mixed"] = False
        # Said their own name: only counts in the turn's first sentences (after a greeting).
        for k, sent in enumerate(sents[:6]):
            m = next((m for rx in _SELF if (m := rx.search(sent))), None)
            if not m or _FILLER.sub("", m.group(1)).split()[0] in NOT_NAMES:
                continue
            before = " ".join(sents[:k])
            if k and not _GREETING.fullmatch(before + " "):
                t["mixed"] = True  # someone else spoke first under the same letter
            if vote(i, m.group(1), "self", sent):
                t["fresh"] = True
            break
        for sent in sents[:2]:  # "Any others? Thank you, Janie."
            m = _THANKS.search(sent)
            if m:
                vote(i - 1, m.group(1), "thanked")
                break
        last = sents[-1] if sents else ""
        m = _CALL_END.search(last)
        if m and len(last.split()) <= 7 and not re.match(r"\W*[Tt]hank", last):
            vote(i + 1, m.group(1), "called")
        m = _ITEM_START.match(text)
        if m:
            listed = [n for n in (roster.resolve(p)[0] for p in
                                  presenters.get(f"{m.group(1).upper()}{int(m.group(2))}", [])) if n]
            if len(listed) == 1 and vote(i, listed[0], "agenda"):
                t["fresh"] = True
            elif len(listed) > 1:
                t["fresh"] = True
                t["either"] = listed
        if _HANDOFF.search(text[40:]):
            t["mixed"] = True

    out = []
    last_by_letter: dict[str, tuple[str, float, str]] = {}
    for i, t in enumerate(turns):
        v = votes[i]
        rec = {"start": t["start"], "end": t["end"], "letter": t["letter"], "lines": t["lines"], "fresh": t["fresh"],
               "name": None, "role": None, "confidence": "unsure", "why": [], "text": t["text"]}
        if t["fresh"]:
            last_by_letter.pop(t["letter"], None)  # a new person starts under this letter
        either = t.get("either") or []
        if either and not any(n in v for n in either):
            v = dict(v)
            v[" or ".join(either)] = ["agenda"]
            roles[i][" or ".join(either)] = "Commission Staff"
        elif either:
            for n in either:
                if n in v:
                    v = dict(v)
                    v[n] = v[n] + ["agenda"]
        if v:
            scored = sorted(v.items(), key=lambda kv: -sum(WEIGHT[k] for k in kv[1]))
            best, kinds = scored[0]
            score = sum(WEIGHT[k] for k in kinds)
            rival = sum(WEIGHT[k] for k in scored[1][1]) if len(scored) > 1 else 0
            rec["name"], rec["role"], rec["why"] = best, roles[i].get(best), sorted(set(kinds))
            if rival and rival >= score - 1:
                rec["confidence"] = "unsure"
                rec["why"].append("clues disagree: " + ", ".join(n for n, _ in scored[1:3]))
            elif "self" in kinds or len(set(kinds)) >= 2:
                rec["confidence"] = "high"
            elif set(kinds) & {"thanked", "called"}:
                rec["confidence"] = "medium"
            else:
                rec["confidence"] = "low"
            h = how[i].get(best)
            if h == "as heard":
                rec["why"].append("as heard")
            elif h in ("first name", "surname"):
                rec["why"].append(f"{h} only")
                if len(set(kinds)) < 2:
                    rec["confidence"] = {"high": "medium", "medium": "low"}.get(rec["confidence"], rec["confidence"])
        elif t["letter"] in last_by_letter:
            name, when, role = last_by_letter[t["letter"]]
            if t["start"] - when < 300:
                rec["name"], rec["role"], rec["confidence"], rec["why"] = name, role, "low", ["carried from the same letter"]
        if t["mixed"]:
            rec["confidence"] = "unsure"
            rec["why"].append("more than one voice under this letter")
        if rec["name"] and rec["confidence"] in ("high", "medium"):
            last_by_letter[t["letter"]] = (rec["name"], t["end"], rec["role"])
        out.append(rec)
    return _by_voice(out)


def _by_voice(out: list[dict]) -> list[dict]:
    """Where every named turn under one letter agrees on the name, the letter is that voice.

    In most meetings AssemblyAI gives each voice its own letter, so a name found once
    holds for the letter's other turns. A letter whose turns point to different people
    holds more than one voice and is left turn by turn."""
    found: dict[str, dict[str, list[str]]] = {}
    marks: dict[str, list[float]] = {}  # when each letter was named by a clue
    for t in out:
        if t["name"] and t["confidence"] in ("high", "medium") and " or " not in t["name"]:
            found.setdefault(t["letter"], {}).setdefault(t["name"], []).append(t["confidence"])
            marks.setdefault(t["letter"], []).append(t["start"])
    voice = {}
    for letter, names in found.items():
        if len(names) == 1:
            (name, confs), = names.items()
            strength = "medium" if ("high" in confs or len(confs) >= 2) else "low"
            voice[letter] = (name, strength, len(confs))
    roles = {t["name"]: t["role"] for t in out if t["name"]}
    for t in out:
        v = voice.get(t["letter"])
        if not v or "more than one voice under this letter" in t["why"]:
            continue
        name, strength, n = v
        # Letters still get reused for other people in a long meeting (checked by ear on
        # Nov 12: a lawyer under a Staff analyst's letter an hour on), so a name from the
        # voice alone is only ever "low", and only within 15 minutes of a turn named by a clue.
        near = any(abs(t["start"] - w) <= 900 for w in marks.get(t["letter"], []))
        if near and (t["name"] is None or (t["name"] == name and t["confidence"] == "low")):
            t["name"], t["role"], t["confidence"] = name, roles.get(name), "low"
            t["why"] = [w for w in t["why"] if w != "carried from the same letter"] + \
                [f"same voice as {n} named turn{'s' if n > 1 else ''}"]
    for t in out:
        t.pop("fresh", None)
    return out


def summary(named: list[dict]) -> dict:
    total = sum(t["end"] - t["start"] for t in named) or 1
    by_conf: dict[str, float] = {}
    letters: dict[str, dict[str, int]] = {}
    for t in named:
        by_conf[t["confidence"]] = by_conf.get(t["confidence"], 0) + t["end"] - t["start"]
        if t["name"] and t["confidence"] in ("high", "medium"):
            letters.setdefault(t["letter"], {}).setdefault(t["name"], 0)
            letters[t["letter"]][t["name"]] += 1
    return {"turns": len(named), "share_of_time": {k: round(v / total, 2) for k, v in by_conf.items()},
            "names_per_letter": letters}


def _clock(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def sample_md(mid: str, named: list[dict]) -> str:
    sm = summary(named)
    share = sm["share_of_time"]
    lines = [f"# Speaker names, trial: {mid}", "",
             "Not on Records. Names are worked out from what is said in the room; check any line by ear "
             "at its time mark before relying on it.", "",
             "Share of the meeting's speaking time: " + ", ".join(
                 f"{k} {round(100 * share.get(k, 0))}%" for k in ("high", "medium", "low", "unsure")), "",
             "| Time | Letter | Name | Role | Confidence | Why | Opening words |", "|---|---|---|---|---|---|---|"]
    for t in named:
        words = " ".join(t["text"].split()[:16]).replace("|", "/")
        lines.append(f"| {_clock(t['start'])} | {t['letter']} | {t['name'] or ''} | {t['role'] or ''} | "
                     f"{t['confidence']} | {', '.join(t['why'])} | {words} |")
    return "\n".join(lines) + "\n"


# What may go on Records (Paul, Dec 30: names only for Commissioners, Commission Staff and
# lawyers that something said in the room backs up; no names for members of the public).
PUBLIC_MIN_WORDS = 12
_LAWYER = re.compile(r"\b(?:counsel|attorney|attorneys|LLP|PLLC|law firm|Law Center|Law Group|Law Office|"
                     r"Holland (?:and|&) Knight|Troutman|Alston (?:and|&) Bird|Eversheds|Gambrell|Balch)\b")
_LAWYER_FOR = re.compile(r"\b(?:on behalf of|counsel for|representing)\s+(?:the\s+)?"
                         r"([A-Z][\w&'-]*(?:\s+(?:[A-Z][\w&'-]*|of|and|&))*)")


def public_label(t: dict) -> dict | None:
    """The name and role a turn may carry on Records, or None. Only a name that something said in
    the room backs up: high confidence (the person gives their own name, or two different clues
    agree), or medium (thanked or called on by name) on a turn of at least PUBLIC_MIN_WORDS words.
    Never a name carried by voice, an agenda listing alone, or an either-or."""
    name, role, conf = t.get("name"), t.get("role") or "", t.get("confidence")
    why = t.get("why", [])
    if not name or " or " in name or "carried from the same letter" in why:
        return None
    # A thank-you alone often lands on the wrong voice, so a medium name needs to have been
    # called on by name, on a turn long enough to be that person's own words.
    if not (conf == "high" or (conf == "medium" and "called" in why
                               and len(t["text"].split()) >= PUBLIC_MIN_WORDS)):
        return None
    if ({"surname only", "first name only"} & set(why)) and not ({"self", "agenda"} & set(why)):
        return None
    if role == "Commissioner":
        return {"speaker": name, "speaker_role": "Commissioner"}
    if role == "Commission Staff":
        return {"speaker": name, "speaker_role": "Commission Staff"}
    if "self" in t.get("why", []):
        head = re.sub(r",?\s+(?:uh|um|Uh|Um),?(?=\s)", "", " ".join(_sentences(t["text"])[:3]))
        if _LAWYER.search(head):
            m = _LAWYER_FOR.search(head)
            return {"speaker": name, "speaker_role": "lawyer for " + m.group(1).strip() if m else "lawyer"}
    return None


def public_turns(named: list[dict]) -> list[dict]:
    """Each turn that may carry a name on Records: start, end, speaker, speaker_role."""
    out = []
    for t in named:
        lab = public_label(t)
        if lab:
            out.append({"start": t["start"], "end": t["end"], **lab})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("transcript")
    ap.add_argument("--date")
    ap.add_argument("--agendas", default=str(Path(__file__).resolve().parent.parent / "data/index/agendas.json"))
    ap.add_argument("--json")
    ap.add_argument("--md", help="write a readable sample for checking by ear")
    a = ap.parse_args(argv)
    tr = load(a.transcript)
    date = a.date or str(tr.get("id", ""))[:10]
    agendas = json.loads(Path(a.agendas).read_text()) if Path(a.agendas).exists() else {}
    named = name_turns(tr, date, agendas)
    if a.json:
        Path(a.json).write_text(json.dumps({"id": tr.get("id"), "summary": summary(named), "turns": named},
                                           indent=1, ensure_ascii=False) + "\n")
    if a.md:
        Path(a.md).write_text(sample_md(tr.get("id") or date, named))
    print(json.dumps(summary(named), indent=1))
    for t in named[:60]:
        print(f"{int(t['start'])//60:>4}:{int(t['start'])%60:02d} {t['letter']} {t['confidence']:<7} "
              f"{(t['name'] or '?'):<22} {t['text'][:70]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
