"""Get ready for a Commission meeting: read the filings its agenda lists.

    python -m harvester.meetingprep text [--days 3]
    python -m harvester.meetingprep packet --date 2026-12-01 [--out FILE]

"text" runs on GitHub (the Commission's site turns most other machines away).
For every administrative session and committee meeting from today through
--days ahead whose agenda is on record, it finds the filings on each listed
docket that a day-before summary needs (Staff's filings, Commission orders,
and anything titled a recommendation, memo, report, stipulation or order, plus
the latest few filings from anyone) and reads any of them whose text the
record doesn't have yet: filings stored without text, older Word files, and
scanned PDFs read before OCR existed. The same trade-secret checks apply.

"packet" needs no network. It writes one plain-text packet for a meeting date:
the agenda as filed, then each listed docket with its chosen filings, where
each file's text is stored, and how it was read or why it wasn't. The
day-before summary is written from that packet. The packet and the summary are
not part of Records.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

from .run import DATA, ROOT, needs_text, reread

AGENDAS = DATA / "index" / "agendas.json"
DOCKETS = DATA / "dockets"

# Filers whose papers say what Staff recommends or what the Commission ordered.
STAFF_FILERS = {"staff", "gpsc", "georgia public service commission", "public service commission"}
RELEVANT_RE = re.compile(
    r"recommend|staff\s+(memo|report|analysis|comments|testimony|brief)|memorandum|"
    r"\border\b|stipulat|proposed\s+order|summary\s+report|settlement|"
    # the filing an agenda item is about: a company's petition, application or agreement
    r"petition|application|agreement|tariff", re.I)
STAFF_REC_RE = re.compile(r"recommend|memo|report|analysis|proposed\s+order|comments|summary", re.I)
ORDER_RE = re.compile(r"\border\b", re.I)

SINCE_DAYS = 180        # how far back to look on a listed docket
LATEST_ANY = 3          # newest filings from anyone, for context
MAX_PER_DOCKET = 12     # chosen filings per docket, newest first


def eastern_today() -> dt.date:
    from .calendar import EASTERN
    return dt.datetime.now(EASTERN).date()


def load_events() -> dict:
    if not AGENDAS.exists():
        return {}
    return json.loads(AGENDAS.read_text()).get("events", {})


def events_between(events: dict, first: str, last: str) -> list[tuple[str, dict]]:
    """Meetings in the window that have an agenda file, earliest first."""
    out = [(url, ev) for url, ev in events.items()
           if first <= ev["date"] <= last and ev.get("files")]
    return sorted(out, key=lambda kv: (kv[1]["date"], kv[1].get("time") or ""))


def filings_by_docket(dockets: set[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {d: [] for d in dockets}
    for path in (DATA / "filings").glob("*/*.json"):
        rec = json.loads(path.read_text())
        for d in set(rec.get("dockets", [])) & dockets:
            out[d].append(rec)
    for recs in out.values():
        recs.sort(key=lambda r: (r.get("filed_date") or "", r["document_id"]), reverse=True)
    return out


def is_staff(rec: dict) -> bool:
    return (rec.get("company") or "").strip().lower() in STAFF_FILERS


def kind_of(rec: dict) -> str:
    """'order', 'staff' or '' (a filing from anyone else)."""
    desc = rec.get("description") or ""
    company = (rec.get("company") or "").strip().lower()
    if company in ("gpsc", "georgia public service commission") and ORDER_RE.search(desc):
        return "order"
    if is_staff(rec):
        return "staff"
    return ""


def choose(recs: list[dict], since: str) -> list[dict]:
    """The filings a summary needs from one docket, newest first."""
    picked, seen = [], set()
    for r in recs:
        if (r.get("filed_date") or "") < since:
            break
        if is_staff(r) or RELEVANT_RE.search(r.get("description") or ""):
            picked.append(r)
            seen.add(r["document_id"])
    for r in recs[:LATEST_ANY]:
        if r["document_id"] not in seen:
            picked.append(r)
            seen.add(r["document_id"])
    picked.sort(key=lambda r: (r.get("filed_date") or "", r["document_id"]), reverse=True)
    return picked[:MAX_PER_DOCKET]


def text_cmd(args) -> int:
    from .psc import Fetcher
    today = eastern_today()
    first, last = today.isoformat(), (today + dt.timedelta(days=args.days)).isoformat()
    meetings = [ev for _, ev in events_between(load_events(), first, last)
                if ev.get("kind") in ("session", "committee")]
    dockets = {d for ev in meetings for d in ev.get("dockets", [])}
    if not dockets:
        print(f"meetingprep: no agenda on record lists a docket between {first} and {last}")
        return 0
    since = (today - dt.timedelta(days=args.since_days)).isoformat()
    by = filings_by_docket(dockets)
    fetcher = Fetcher(pause=args.pause)
    read = failed = 0
    for d in sorted(dockets):
        for rec in choose(by[d], since):
            if not any(needs_text(a) for a in rec["attachments"]):
                continue
            try:
                reread(fetcher, rec)
                read += 1
            except Exception as err:  # one bad filing should not stop the rest
                print(f"filing {rec['document_id']}: {type(err).__name__}: {err}")
                failed += 1
    print(f"meetingprep: {len(meetings)} meetings, {len(dockets)} dockets; "
          f"{read} filings read again, {failed} failed")
    return 0


def _docket_title(d: int) -> str:
    p = DOCKETS / f"{d}.json"
    if p.exists():
        return json.loads(p.read_text()).get("title") or ""
    return ""


def _att_line(att: dict) -> str:
    how = att.get("text") or "not read yet"
    tf = att.get("text_file")
    if tf and (ROOT / tf).exists():
        n = len((ROOT / tf).read_text(errors="replace"))
        where = f"text: {tf} ({n:,} characters)"
    elif tf:
        where = f"text: {tf}"  # a sparse checkout without data/text: read it with git show
    else:
        where = "no stored text"
    review = f"; flagged: {att['review']}" if att.get("review") else ""
    return f"    - file {att['attachment_id']} \"{att['name']}\": read by {how}; {where}{review}"


def packet(date: str, since_days: int = SINCE_DAYS) -> tuple[str, int]:
    """(packet text, exit code). 3 means no agenda is on record for that date."""
    meetings = [(u, ev) for u, ev in events_between(load_events(), date, date)
                if ev.get("kind") in ("session", "committee")]
    checked = json.loads(AGENDAS.read_text()).get("checked") if AGENDAS.exists() else None
    lines = [f"MEETING PACKET for {date}",
             f"Agendas last read from the Commission's site: {checked or 'never'}",
             "Built from the public record in gapublicservice/records. Private working file: not for Records.",
             ""]
    if not meetings:
        lines.append("No agenda for a session or committee meeting on this date is on record yet.")
        return "\n".join(lines) + "\n", 3
    since = (dt.date.fromisoformat(date) - dt.timedelta(days=since_days)).isoformat()
    dockets = {d for _, ev in meetings for d in ev.get("dockets", [])}
    by = filings_by_docket(dockets)
    for url, ev in meetings:
        lines += ["=" * 78, f"{ev['title']}  ({ev['date']} {ev.get('time') or ''})", f"Event page: {url}",
                  f"Agenda read: {ev.get('read') or 'unknown'}", ""]
        for f in ev["files"]:
            lines += [f"--- Agenda file: {f.get('label') or 'Agenda'}: {f['name']}", f"    {f['url']}", ""]
            lines += [f"    {t}" for t in f.get("text") or ["(agenda text not read)"]]
            lines.append("")
        lines += ["-" * 78, "DOCKETS ON THIS AGENDA", ""]
        for f in ev["files"]:
            for item in f.get("items", []):
                d = item["docket"]
                lines += [f"### Docket {d}: {_docket_title(d) or '(title not on record)'}",
                          f"Agenda line ({f.get('label') or 'Agenda'}): {item['line']}"]
                chosen = choose(by.get(d, []), since)
                if not chosen:
                    lines += [f"No filings on this docket since {since} are on record "
                              f"(the record starts in April 2022).", ""]
                    continue
                for r in chosen:
                    tag = {"order": " [COMMISSION ORDER]", "staff": " [STAFF]"}.get(kind_of(r), "")
                    if tag == " [STAFF]" and STAFF_REC_RE.search(r.get("description") or ""):
                        tag = " [STAFF: likely recommendation or report]"
                    lines.append(f"  - Document {r['document_id']}, filed {r.get('filed_date')}, "
                                 f"{r.get('company') or 'filer not shown'}{tag}: {r.get('description') or ''}")
                    lines.append(f"    {r['url']}")
                    lines += [_att_line(a) for a in r["attachments"]]
                lines.append("")
    return "\n".join(lines) + "\n", 0


def packet_cmd(args) -> int:
    text, code = packet(args.date, args.since_days)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text)
        print(f"wrote {args.out}")
    else:
        sys.stdout.write(text)
    return code


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="meetingprep", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("text", help="read filings that upcoming agendas list (needs the Commission's site)")
    t.add_argument("--days", type=int, default=3)
    t.add_argument("--since-days", type=int, default=SINCE_DAYS)
    t.add_argument("--pause", type=float, default=1.0)
    t.set_defaults(func=text_cmd)
    p = sub.add_parser("packet", help="write the packet for one meeting date (no network)")
    p.add_argument("--date", default=None, help="YYYY-MM-DD, Eastern; default tomorrow")
    p.add_argument("--since-days", type=int, default=SINCE_DAYS)
    p.add_argument("--out")
    p.set_defaults(func=packet_cmd)
    args = ap.parse_args(argv)
    if getattr(args, "cmd", None) == "packet" and not args.date:
        args.date = (eastern_today() + dt.timedelta(days=1)).isoformat()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
