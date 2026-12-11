"""Collect the Commission calendar: hearings, sessions and committee meetings.

    python -m harvester.calendar

The calendar page at psc.ga.gov lists every event as a link whose address ends
in ?date=<unix time>. We keep the title, the Eastern date and time, the kind of
event and any docket numbers in the title, in data/index/calendar.json.

That list stops at the end of the current month. Later meetings show only in
the month grid (?c=1&m=MM&y=YYYY), as links with no ?date=; for the next two
months we read the grid and take the date from the end of the event's address
(administrative-session-1-5-2027) and the time from the grid.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import re

from .psc import Fetcher
from .run import DATA, save_json

BASE = "https://psc.ga.gov"
CALENDAR_URL = BASE + "/agendas-calendars/commission-calendar/"
OUT = DATA / "index" / "calendar.json"

try:
    from zoneinfo import ZoneInfo
    EASTERN = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - runner without tz data
    EASTERN = dt.timezone(dt.timedelta(hours=-5))

_LINK = re.compile(
    r'<a\b[^>]*href="((?:https://psc\.ga\.gov)?/agendas-calendars/commission-calendar/'
    r'([a-z0-9.\-]+)/\?date=(\d{9,11}))"[^>]*>(.*?)</a>', re.S | re.I)
_DOCKET = re.compile(r"(?<!\d)(\d{5})(?!\d)")
_GRID_LINK = re.compile(
    r'<a\b[^>]*href="((?:https://psc\.ga\.gov)?/agendas-calendars/commission-calendar/'
    r'([a-z0-9.\-]+)/)"[^>]*>(.*?)</a>', re.S | re.I)
_SLUG_DATE = re.compile(r"-(\d{1,2})-(\d{1,2})-(\d{4}|\d{2})$")
_TIME = re.compile(r"(\d{1,2}):(\d{2})\s*([ap])\.?m", re.I)
MONTHS_AHEAD = 2


def kind_of(title: str) -> str:
    t = title.lower()
    if "hearing" in t or "rule nisi" in t:
        return "hearing"
    if "administrative session" in t:
        return "session"
    if "committee" in t:
        return "committee"
    if _DOCKET.search(t):
        return "docket"
    if "forum" in t:
        return "forum"
    if "working group" in t or "dsm" in t:
        return "working group"
    return "other"


def title_from_slug(slug: str) -> str:
    s = re.sub(r"-\d{1,2}-\d{1,2}-\d{2,4}$", "", slug)
    s = re.sub(r"-\d{1,2}$", "", s)
    return s.replace("-", " ").strip().capitalize()


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def parse(page: str) -> list[dict]:
    """Every event on the calendar page, one record per address."""
    events: dict[str, dict] = {}
    for href, slug, stamp, text in _LINK.findall(page):
        url = href if href.startswith("http") else BASE + href
        when = dt.datetime.fromtimestamp(int(stamp), dt.timezone.utc).astimezone(EASTERN)
        text = _clean(text)
        rec = events.get(url)
        if rec is None:
            rec = events[url] = {
                "url": url,
                "date": when.date().isoformat(),
                "time": when.strftime("%-I:%M %p"),
                "title": title_from_slug(slug),
            }
        if len(text) > 8 and (rec.get("_from_text") is None or len(text) > len(rec["title"])):
            rec["title"], rec["_from_text"] = text, True
    out = []
    for rec in events.values():
        rec.pop("_from_text", None)
        rec["kind"] = kind_of(rec["title"] + " " + rec["url"])
        rec["dockets"] = sorted({int(d) for d in _DOCKET.findall(rec["title"] + " " + rec["url"])
                                 if 10000 <= int(d) <= 99999})
        out.append(rec)
    return sorted(out, key=lambda r: (r["date"], r["time"], r["title"]))


def month_url(year: int, month: int) -> str:
    return f"{CALENDAR_URL}?c=1&m={month:02d}&y={year}"


def next_months(today: dt.date, n: int = MONTHS_AHEAD) -> list[tuple[int, int]]:
    out, y, m = [], today.year, today.month
    for _ in range(n):
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        out.append((y, m))
    return out


_CELL_DAY = re.compile(r"^\s*(\d{1,2})(?![\d:])")
_TEXT_DATE = re.compile(r"(?<![\d-])(\d{1,2})-(\d{1,2})-(\d{4}|\d{2})(?![\d-])")


def _label_date(slug: str, text: str):
    """The date the PSC wrote into the address or the link text, if any."""
    d = _SLUG_DATE.search(slug) or _TEXT_DATE.search(_clean(text))
    if not d:
        return None
    mo, day, yr = int(d.group(1)), int(d.group(2)), int(d.group(3))
    yr = yr + 2000 if yr < 100 else yr
    try:
        return dt.date(yr, mo, day)
    except ValueError:
        return None


def _cell_day(page: str, pos: int):
    """The day number at the top of the grid cell that holds position pos."""
    start = page.rfind("<td", max(0, pos - 4000), pos)
    if start < 0 or page.rfind("</td>", start, pos) >= 0:
        return None
    m = _CELL_DAY.match(_clean(page[start:pos].split(">", 1)[-1]))
    return int(m.group(1)) if m else None


def parse_grid(page: str, year: int, month: int) -> list[dict]:
    """Events in one month's grid: links with no ?date=.

    The day comes from the grid cell the link sits in, because the PSC's own
    labels are not reliable (some have no date, one says 2026 in a 2027 cell).
    Where there is no cell, the date written in the address or text is used,
    and only if it falls in this month."""
    events: dict[str, dict] = {}
    for m in _GRID_LINK.finditer(page):
        href, slug, text = m.groups()
        label = _label_date(slug, text)
        day = _cell_day(page, m.start())
        date = None
        if day:
            try:
                date = dt.date(year, month, day)
            except ValueError:
                date = None
        elif label and (label.year, label.month) == (year, month):
            date = label
        if not date:
            continue
        url = href if href.startswith("http") else BASE + href
        if url in events:
            continue
        before = _clean(page[max(0, m.start() - 400):m.start()])
        times = _TIME.findall(before)
        time = ""
        if times:
            h, mi, ap = times[-1]
            time = f"{int(h)}:{mi} {'AM' if ap.lower() == 'a' else 'PM'}"
        text = _clean(text)
        events[url] = {"url": url, "date": date.isoformat(), "time": time,
                       "title": text if len(text) > 8 else title_from_slug(slug)}
        if label and label != date:
            events[url]["psc_label_date"] = label.isoformat()
    out = []
    for rec in events.values():
        rec["kind"] = kind_of(rec["title"] + " " + rec["url"])
        rec["dockets"] = sorted({int(x) for x in _DOCKET.findall(rec["title"] + " " + rec["url"])
                                 if 10000 <= int(x) <= 99999})
        out.append(rec)
    return out


def merge(listed: list[dict], grid: list[dict]) -> list[dict]:
    """Add grid events whose page isn't already in the list (same address without ?date=)."""
    have = {e["url"].split("?", 1)[0] for e in listed}
    added = [e for e in grid if e["url"].split("?", 1)[0] not in have]
    return sorted(listed + added, key=lambda r: (r["date"], r["time"], r["title"]))


def upcoming(events: list[dict], today: str, kinds=("hearing", "docket"), limit: int = 12) -> list[dict]:
    return [e for e in events if e["date"] >= today and e["kind"] in kinds][:limit]


def main(argv=None) -> int:
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    fetcher = Fetcher()
    page = fetcher.get(CALENDAR_URL).decode("utf-8", "replace")
    events = parse(page)
    if not events:
        print("No events found on the calendar page; keeping the last copy.")
        return 0
    for year, month in next_months(dt.datetime.now(EASTERN).date()):
        try:
            grid = parse_grid(fetcher.get(month_url(year, month)).decode("utf-8", "replace"), year, month)
        except Exception as exc:  # a missing month view shouldn't lose the main list
            print(f"could not read the {year}-{month:02d} grid: {exc}")
            continue
        before = len(events)
        events = merge(events, grid)
        print(f"{year}-{month:02d} grid: {len(grid)} events, {len(events) - before} new")
    save_json(OUT, {"source": CALENDAR_URL,
                    "checked": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                    "events": events})
    today = dt.datetime.now(EASTERN).date().isoformat()
    print(f"{len(events)} calendar events; upcoming hearings: {len(upcoming(events, today))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
