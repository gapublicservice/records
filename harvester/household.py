"""Bills and disconnections: what households pay and how many lose service.

    python -m harvester.household collect    # parse stored Docket 42516 reports
    python -m harvester.household fetch      # rate survey and gas pricing index from psc.ga.gov
    python -m harvester.household site       # write the page (or a preview, until it is live)

Every figure comes from a Commission filing or a Commission page and carries
where it came from. Sources:

- Georgia Power's monthly bad debt report, filed in Docket 42516. The public
  version of each report is read by the nightly harvest; this module turns its
  text into numbers per month. When two reports give a month different
  figures, the later report is used and the change is recorded.
- The Commission's Residential Rate Survey (electric), at 1,000 kWh.
- The Commission's Marketers Pricing Index (natural gas, Atlanta Gas Light area).
- Bill changes the Commission approved, from its orders, in
  data/reference/bill-changes.json (entered by hand, each with its quote).

The page states figures and where they come from. It does not say why they
are high or low or who is responsible: any such line is Paul's to write.
Until data/reference/household.json says "live": true, the page is written
to _preview/ and is not published.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import re
import sys
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

from .run import DATA, ROOT, save_json

e = html.escape
OUT_DIR = DATA / "household"
REFERENCE = ROOT / "data" / "reference"
REPORT_DOCKET = 42516
PAGE_BILLS = "bills.html"
PAGE_DISC = "disconnections.html"

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]

# Row labels in the report, as the company words them, and the key each one
# is stored under. Count and dollar rows share the age-bucket labels; a row
# with dollar signs gets "_usd" added. Longest label wins.
ROWS = {
    "number of customers": "customers",
    "dollar amount billed": "billed",
    "total receipts": "receipts",
    "number of customers charged a security deposit": "deposits_new",
    "dollar value of security deposits charged for a new account": "deposits_new",
    "number accounts that transferred a security deposit to a new premise": "deposits_transferred",
    "dollar value of security deposits transferred to a new premise": "deposits_transferred",
    "total number of accounts past due": "past_due",
    "30 - 60 days past due": "past_due_30_60",
    "60 - 90 days past due": "past_due_60_90",
    "90 - 120 days past due": "past_due_90_120",
    "120+ days past due": "past_due_120_plus",
    "more than 120 days past due": "past_due_120_plus",
    "total dollar value of accounts past due": "past_due",
    "number of customers charged a late payment fee": "late_fees",
    "dollar value of late payment fees charged": "late_fees",
    "number of disconnection notices issued": "notices",
    "number of installment payment plans established": "plans_established",
    "dollars associated with installment payment plans established": "plans_established",
    "number of installment payment plans successfully completed": "plans_completed",
    "number of failed installment payment plans": "plans_failed",
    "number of disconnections for nonpayment": "disconnections",
    "number of service reconnections after disconnection for nonpayment": "reconnections",
    "gross number of all accounts written off as uncollectible": "written_off",
    "gross number of accounts written off as uncollectible": "written_off",
    "net dollar value of accounts written off as uncollectible": "written_off",
    "number of accounts from prepay to post pay": "prepay_to_postpay",
    "number of accounts from post pay to prepay": "postpay_to_prepay",
}
# Rows whose own label says dollars, even where a figure is written "-".
DOLLAR_LABELS = ("dollar", "receipts", "net dollar")
SECTIONS = (("all customer classes", "all"), ("residential class only", "residential"))
SECTION_END = re.compile(r"bad debt budget|risk factor|incremental bad debt\s*$", re.I)

_NUM = re.compile(r"^\(?-?\$?[\d,]+(?:\.\d+)?\)?%?$")


def _norm(s: str) -> str:
    s = s.lower().replace("–", "-").replace("—", "-")
    s = re.sub(r"\s*-\s*", " - ", s)
    return re.sub(r"\s+", " ", s).strip()


def _value(tok: str):
    if tok == "-":
        return 0
    if tok.upper() == "REDACTED":
        return None
    neg = tok.startswith("(") and tok.endswith(")") or tok.startswith("-") and len(tok) > 1
    t = tok.strip("()$%").lstrip("-").replace(",", "")
    v = float(t) if "." in t else int(t)
    return -v if neg else v


def split_row(line: str) -> tuple[str, list, bool]:
    """'Label words  1,234  $ 5,678  -' -> ('Label words', [1234, 5678, 0], has_dollars)."""
    toks = line.split()
    vals, dollars = [], False
    while toks:
        t = toks[-1]
        if t == "$":
            dollars = True
        elif t in ("-", "REDACTED", "Redacted", "redacted") or _NUM.match(t):
            if "$" in t:
                dollars = True
            vals.append(_value(t))
        else:
            break
        toks.pop()
    return " ".join(toks), list(reversed(vals)), dollars


def match_label(text: str) -> str | None:
    n = _norm(text)
    best = None
    for label in ROWS:
        if n.startswith(label) and (best is None or len(label) > len(best)):
            best = label
    if best is None and len(n) >= 24:
        # A label cut short where the page wrapped it: take it only if one label fits.
        fits = {ROWS[label] for label in ROWS if label.startswith(n)}
        if len(fits) == 1:
            best = next(label for label in ROWS if label.startswith(n))
    return best


def _months_in(line: str) -> list[tuple[int, int | None]]:
    """Month columns in a header line: [(month, year or None), ...]."""
    out = []
    for tok in re.findall(r"[A-Za-z]+(?:[-\s'’]\d{2,4})?", line):
        m = re.match(r"([A-Za-z]+)(?:[-\s'’](\d{2,4}))?$", tok)
        word = m.group(1).lower()
        if word[:3] in MONTHS and (len(word) <= 3 or word in [n.lower() for n in MONTH_NAMES] or word == "sept"):
            y = m.group(2)
            year = None if not y else (int(y) + 2000 if len(y) == 2 else int(y))
            out.append((MONTHS[word[:3]], year))
    return out


def _years_in(line: str) -> list[int]:
    toks = line.split()
    if toks and all(re.fullmatch(r"20\d\d|2,0\d\d", t) for t in toks):
        return [int(t.replace(",", "")) for t in toks]
    return []


def _backward(months: list[int], last: tuple[int, int]) -> list[tuple[int, int]]:
    """Give years to a run of months that ends at the report's own month."""
    y, out = last[0], []
    prev = None
    for m in reversed(months):
        if prev is not None and m >= prev:
            y -= 1
        out.append((y, m))
        prev = m
    return list(reversed(out))


def report_month(*names: str) -> tuple[int, int] | None:
    """(year, month) a report covers, from its file name or its title."""
    for s in names:
        s = (s or "").lower()
        m = re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s_.-]+(20\d\d)", s)
        if m:
            return int(m.group(2)), MONTHS[m.group(1)]
    return None


def parse_bad_debt(text: str, month: tuple[int, int] | None) -> dict:
    """Numbers by section, month and row from one report's text.

    Returns {"sections": {"all"|"residential": {"YYYY-MM": {key: value}}}, "problems": [...]}.
    A value of None means the figure is redacted in the public version.
    Rows whose count of figures doesn't match the month columns are left out
    and listed in problems, so a misread never becomes a number on the page.
    """
    lines = text.replace("\r", "").split("\n")
    sections: dict[str, dict[str, dict]] = {}
    problems: list[str] = []
    sec, cols, pending = None, None, ""
    seen: set[str] = set()
    years_line: list[int] = []
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            continue
        low = _norm(line)
        hit = next((k for t, k in SECTIONS if t in low), None)
        if hit:
            sec, pending = hit, ""
            title = next(t for t, k in SECTIONS if k == hit)
            months = _months_in(re.split(re.escape(title), line, maxsplit=1, flags=re.I)[-1])
            j = i + 1
            while not months and j < len(lines) and j <= i + 3:
                months = _months_in(lines[j])
                j += 1
            if not months:
                problems.append(f"{hit}: no month columns found")
                sec = None
                continue
            if all(y for _, y in months):
                cols = [(y, m) for m, y in months]
            elif years_line and len(years_line) == len(months):
                cols = [(y, m) for (m, _), y in zip(months, years_line)]
            elif month and months[-1][0] == month[1]:
                # No years printed: count back from the report's own month,
                # but only when the last column is that month.
                cols = _backward([m for m, _ in months], month)
            else:
                problems.append(f"{hit}: no years for the month columns")
                sec = None
                continue
            sections.setdefault(hit, {})
            seen = set()
            continue
        yrs = _years_in(line)
        if yrs:
            years_line = yrs
            continue
        if sec and SECTION_END.search(line):
            sec = None
            continue
        if not sec:
            continue
        label, vals, dollars = split_row(line)
        if not vals:
            pending = (pending + " " + label).strip() if label and not re.match(r"page \d", low) else ""
            continue
        key = match_label(label) or (match_label(pending + " " + label) if pending else None)
        pending = ""
        if not key:
            continue
        name = ROWS[key]
        if dollars or any(w in key for w in DOLLAR_LABELS) or name in seen:
            # The age buckets come twice, counts then dollars; a spreadsheet
            # copy has no dollar signs, so the second time means dollars.
            name += "_usd"
        seen.add(name)
        if len(vals) != len(cols):
            problems.append(f"{sec}: {key}: {len(vals)} figures for {len(cols)} months")
            continue
        for (y, m), v in zip(cols, vals):
            sections[sec].setdefault(f"{y}-{m:02d}", {})[name] = v
    return {"sections": sections, "problems": problems}


def prefer_workbook(text: str) -> str:
    """Where a filing's zip holds the report both as a workbook and as a PDF,
    read only the workbook: the PDF splits the months across pages, three to
    a page, and the workbook has every month in one row."""
    parts = re.split(r"^===== (.+?) =====$", text, flags=re.M)
    if len(parts) < 3:
        return text
    blocks = list(zip(parts[1::2], parts[2::2]))
    books = [(n, b) for n, b in blocks if n.lower().endswith((".xlsx", ".xlsm"))]
    if not books:
        return text
    return "\n".join(f"===== {n} =====\n{b}" for n, b in books)


def footnotes(text: str) -> list[str]:
    """The company's own notes under its tables (lines that start with *)."""
    out = []
    for line in text.split("\n"):
        t = line.strip()
        if re.match(r"^\*+\s*\S", t) and len(t) < 400:
            out.append(re.sub(r"\s+", " ", t))
    return out


def _reports() -> list[dict]:
    """Stored Docket 42516 bad debt reports with text, oldest first."""
    out = []
    for path in sorted((DATA / "filings").glob("*/*.json")):
        try:
            rec = json.loads(path.read_text())
        except ValueError:
            continue
        if not rec or REPORT_DOCKET not in (rec.get("dockets") or []):
            continue
        if "bad debt" not in (rec.get("description") or "").lower():
            continue
        out.append(rec)
    return sorted(out, key=lambda r: (r.get("filed_date") or "", r["document_id"]))


def collect() -> dict:
    """Build data/household/disconnections.json from every stored report."""
    months: dict[str, dict[str, dict]] = {"all": {}, "residential": {}}
    reports, changes = [], []
    for rec in _reports():
        ym = report_month(*(a["name"] for a in rec["attachments"]), rec.get("description", ""))
        entry = {"document_id": rec["document_id"], "filed_date": rec.get("filed_date"),
                 "description": rec.get("description"),
                 "report_month": f"{ym[0]}-{ym[1]:02d}" if ym else None, "read": [], "problems": []}
        for att in rec["attachments"]:
            if att.get("trade_secret_marked") or not att.get("text_file"):
                if not att.get("trade_secret_marked") and att.get("text") not in (None,):
                    entry["read"].append({"attachment_id": att["attachment_id"], "text": att.get("text")})
                continue
            text = prefer_workbook((ROOT / att["text_file"]).read_text())
            entry["notes"] = sorted(set(entry.get("notes", []) + footnotes(text)))
            parsed = parse_bad_debt(text, ym)
            got = sum(len(v) for v in parsed["sections"].values())
            entry["read"].append({"attachment_id": att["attachment_id"], "text": att.get("text"),
                                  "months": got})
            entry["problems"] += parsed["problems"]
            for sec, by_month in parsed["sections"].items():
                for mon, row in by_month.items():
                    src = {"document_id": rec["document_id"], "attachment_id": att["attachment_id"],
                           "filed_date": rec.get("filed_date")}
                    old = months[sec].get(mon)
                    if old:
                        diff = {k: [old["values"].get(k), v] for k, v in row.items()
                                if k in old["values"] and old["values"][k] != v and v is not None}
                        if diff:
                            changes.append({"section": sec, "month": mon, "from": old["source"],
                                            "to": src, "changed": diff})
                        merged = dict(old["values"])
                        merged.update({k: v for k, v in row.items() if v is not None or k not in merged})
                        months[sec][mon] = {"values": merged, "source": src,
                                            "also_in": old.get("also_in", []) + [old["source"]["document_id"]]}
                    else:
                        months[sec][mon] = {"values": row, "source": src}
        reports.append(entry)
    out = {"built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "docket": REPORT_DOCKET,
           "reports": reports,
           "months": {s: dict(sorted(v.items())) for s, v in months.items()},
           "restated": changes}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    save_json(OUT_DIR / "disconnections.json", out)
    n = sum(len(v) for v in out["months"].values())
    unread = sum(1 for r in reports if not any("months" in a for a in r["read"]))
    print(f"household: {len(reports)} reports, {n} section-months, {unread} reports with no text read yet, "
          f"{len(changes)} restated months, {sum(len(r['problems']) for r in reports)} rows not used")
    return out


# --- Commission web pages: rate survey and gas pricing index -----------------

SURVEY_URL = "https://psc.ga.gov/utilities/electric/residential-rate-survey/"
SURVEY_KWH = 1000
GAS_INDEX_URL = "https://psc.ga.gov/utilities/natural-gas/marketers-pricing-index/"


class _Tags(HTMLParser):
    """Collects tables (as rows of cell text), links, selects and forms."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.links, self.selects, self.forms = [], [], [], []
        self._row = self._cell = self._a = self._sel = self._opt = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "a" and a.get("href"):
            self._a = [a["href"], []]
        elif tag == "form":
            self.forms.append({"action": a.get("action") or "", "method": (a.get("method") or "get").lower(),
                               "id": a.get("id") or "", "fields": {}})
        elif tag == "input" and self.forms and a.get("name"):
            self.forms[-1]["fields"][a["name"]] = a.get("value") or ""
        elif tag == "select":
            self._sel = {"name": a.get("name") or a.get("id") or "", "options": []}
        elif tag == "option" and self._sel is not None:
            self._opt = {"value": a.get("value"), "selected": "selected" in a, "text": []}

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.tables[-1].append(self._row)
            self._row = None
        elif tag == "a" and self._a:
            self.links.append((self._a[0], re.sub(r"\s+", " ", "".join(self._a[1])).strip()))
            self._a = None
        elif tag == "option" and self._opt is not None:
            self._opt["text"] = re.sub(r"\s+", " ", "".join(self._opt["text"])).strip()
            if self._opt["value"] is None:
                self._opt["value"] = self._opt["text"]
            self._sel["options"].append(self._opt)
            self._opt = None
        elif tag == "select" and self._sel is not None:
            self.selects.append(self._sel)
            if self.forms:
                self.forms[-1].setdefault("selects", []).append(self._sel)
            self._sel = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        if self._a is not None:
            self._a[1].append(data)
        if self._opt is not None:
            self._opt["text"].append(data)


def parse_html(data: bytes | str) -> _Tags:
    p = _Tags()
    p.feed(data.decode("utf-8", "replace") if isinstance(data, bytes) else data)
    return p


def _money(s: str) -> float | None:
    m = re.search(r"\$\s*([\d,]+\.\d{2})", s or "")
    return float(m.group(1).replace(",", "")) if m else None


def parse_survey(page: bytes | str) -> dict | None:
    """The survey shown on one rate-survey page: its name, Georgia Power's row and the average."""
    p = parse_html(page)
    name = None
    for s in p.selects:
        chosen = [o for o in s["options"] if o["selected"]]
        if chosen and re.search(r"(summer|winter)\s+20\d\d", chosen[0]["text"], re.I):
            name = chosen[0]["text"]
    for t in p.tables:
        gp = next((r for r in t if r and r[0].lower().startswith("georgia power")), None)
        if not gp:
            continue
        avg = next((r for r in t if r and r[0].lower().startswith("average")), None)
        # The page prints the average in the Provider cell ("Average: $137.40")
        # and the cents-per-kWh figure further along; a month's charge is never
        # under $10, so take the first figure above that from any cell.
        avg_v = next((v for v in (_money(c) for c in (avg or [])) if v is not None and v >= 10), None)
        return {"survey": name, "georgia_power": _money(" ".join(gp[1:2]) or " ".join(gp)),
                "average": avg_v,
                "providers": sum(1 for r in t if r and _money(" ".join(r[1:2])) is not None
                                 and not r[0].lower().startswith("average"))}
    return None


def survey_options(page: bytes | str) -> tuple[dict | None, list[dict]]:
    """The survey picker on the page: its form and the surveys it offers."""
    p = parse_html(page)
    for f in p.forms:
        for s in f.get("selects", []):
            opts = [o for o in s["options"] if re.search(r"(summer|winter)\s+20\d\d", o["text"], re.I)]
            if opts:
                return {**f, "select": s["name"]}, opts
    return None, []


def gas_month_links(page: bytes | str) -> list[tuple[str, str]]:
    """(month label, absolute url) for each monthly pricing page the index links to."""
    out, seen = [], set()
    for href, text in parse_html(page).links:
        m = re.fullmatch(r"(January|February|March|April|May|June|July|August|September|October|"
                         r"November|December)\s+(20\d\d)", text.strip())
        if not m:
            continue
        url = urllib.parse.urljoin(GAS_INDEX_URL, href)
        if url not in seen:
            seen.add(url)
            out.append((f"{m.group(2)}-{MONTH_NAMES.index(m.group(1)) + 1:02d}", url))
    return out


def gas_table_files(links, murl: str, ym: str, site_files: set) -> list[str]:
    """A month page's .pdf and .xlsx links, leaving out files the whole site links
    to, with the ones that name the month or the index first."""
    year, mon = ym.split("-")
    name = MONTH_NAMES[int(mon) - 1].lower()
    out = []
    for h, text in links:
        raw = urllib.parse.urljoin(murl, h.strip())
        if not raw.lower().split("?")[0].endswith((".pdf", ".xlsx")) or raw in site_files:
            continue
        u = urllib.parse.quote(raw, safe=":/?=&%#~+")
        if u not in out:
            out.append(u)
    def rank(u):
        low = urllib.parse.unquote(u).lower()
        if "senior" in low or re.search(r"[_/-]sr[_.-]", low):
            return 3  # the senior pricing sheet, not the marketers index
        return (0 if (name in low or name[:3] in low) and year in low else 1 if ("pric" in low or "index" in low) else 2)
    return sorted(out, key=rank)


GAS_PARSER = 5  # Dec 7, 2026: rows marked closed to new customers. Earlier: 4, Dec 6, 2026: charts whose stated therms disagree with their own prices; bump to re-read every month

_MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}


def parse_gas_pdf_text(text: str) -> dict:
    """Typical-customer bills by plan, and AGL's base charge, from one month's pricing chart.

    The chart (one PDF a month) has three sections: "Standard Plans", "Other
    Plans" (introductory and reward plans) and "Existing Customer Plans" (closed
    to new customers, listed under each marketer's name). A row reads: plan,
    total monthly bill for the typical customer, the "apples-to-apples" price
    per therm, the filed rate, the customer service charge, notes and an
    effective date. A row counts only when its total divided by the typical
    therms comes back to its own price per therm, so notes and footers can't
    pass for a bill. Footnote 3 gives the base charge and names the month it
    is for, which is not always the chart's month; both are kept.
    """
    t = (text or "").replace("\r", "")
    lines = t.split("\n")
    # Typical therms: footnote 5's formula ("x 52 therms"); else whichever stated
    # figure makes the most rows check out.
    cands = [int(x) for x in re.findall(r"x\s*(\d{1,3})\s*therms", t, re.I)]
    cands += [int(x) for x in re.findall(r"(\d{1,3})\s*therms", t, re.I) if int(x) not in cands]

    closed = re.compile(r"existing customers? only|no new customers|not available for new|no longer offered", re.I)

    def rows_for(therms, implied=None):
        out, section, owner = [], "standard", ""
        for line in lines:
            st = line.strip()
            low = st.lower()
            if low.startswith("standard plans"):
                section, owner = "standard", ""
                continue
            if low.startswith("other plans"):
                section, owner = "other", ""
                continue
            if low.startswith("existing customer plans"):
                section, owner = "existing", ""
                continue
            name = line.split("$")[0].strip()
            vals = [float(x.replace(",", "")) for x in re.findall(r"\$\s*([\d,]+\.\d{2,4})", line)]
            if section == "existing" and st and "$" not in st and len(st) < 60 and not re.search(r"\d", st) \
                    and line.startswith("   ") and not low.startswith("represents"):
                owner = st  # marketer heading over its closed plans
                continue
            if len(vals) < 2 or len(name) < 3 or name[0].isdigit():
                continue
            total, per_therm = vals[0], vals[1]
            if implied:
                if per_therm <= 0 or abs(total / per_therm - implied) / implied > 0.03:
                    continue
            elif not therms or abs(total / therms - per_therm) > 0.02:
                continue
            plan = f"{owner}: {name}" if section == "existing" and owner else name
            out.append({"name": plan, "bill": total, "section": section,
                        "regulated_provider": name.lower().startswith("regulated provider"),
                        "closed": section == "existing" or bool(closed.search(line))})
        return out

    therms, rows = None, []
    for c in cands:
        r = rows_for(c)
        if len(r) > len(rows):
            therms, rows = c, r
    stated = cands[0] if cands else None
    therms_note = None
    if not rows:
        # Some charts state one usage in footnote 5 but price the rows at another
        # (Sept 2025: "x 23 therms", rows at about 13). Then accept rows that agree
        # with each other, and leave the usage marked as not confirmed.
        ratios = []
        for line in lines:
            vals = [float(x.replace(",", "")) for x in re.findall(r"\$\s*([\d,]+\.\d{2,4})", line)]
            if len(vals) >= 2 and vals[1] > 0 and len(line.split("$")[0].strip()) >= 3:
                ratios.append(vals[0] / vals[1])
        if len(ratios) >= 3:
            mid = sorted(ratios)[len(ratios) // 2]
            got = rows_for(None, implied=mid)
            if len(got) >= 3:
                rows, therms = got, None
                therms_note = (f"The chart states {stated} therms, but its bills divide out to about "
                               f"{round(mid)} therms.") if stated else None
    base = base_month = None
    m = re.search(r"The\s+([A-Z][a-z]+)\s+(\d{4})\s+base charge is\s+\$?\s*([\d,]+\.\d{2})", t)
    if m and m.group(1).lower() in _MONTHS:
        base = float(m.group(3).replace(",", ""))
        base_month = f"{m.group(2)}-{_MONTHS[m.group(1).lower()]:02d}"
    out = {"agl_base_charge": base, "base_charge_month": base_month, "therms": therms, "therms_note": therms_note,
           "marketers": len(rows), "parser": GAS_PARSER}
    if rows:
        out["rows"] = rows
        std = [r for r in rows if r["section"] == "standard" and not r["regulated_provider"]]
        if std:
            lo, hi = min(std, key=lambda r: r["bill"]), max(std, key=lambda r: r["bill"])
            out.update({"lowest": {"marketer": lo["name"], "bill": lo["bill"]},
                        "highest": {"marketer": hi["name"], "bill": hi["bill"]}})
    return out


def fetch() -> int:
    """Read the rate survey and the gas pricing index into data/household/."""
    from . import extract
    from .psc import Fetcher
    f = Fetcher(pause=1.0)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Rate survey: the page shows the latest survey; the picker offers the others.
    path = OUT_DIR / "rate-survey.json"
    old = json.loads(path.read_text()) if path.exists() else {"surveys": {}}
    surveys, problems = old.get("surveys", {}), []
    url = f"{SURVEY_URL}?c={SURVEY_KWH}"
    try:
        page = f.get(url)
        got = parse_survey(page)
        if got and got["survey"]:
            surveys[got["survey"]] = {**got, "url": url, "read": now}
        else:
            problems.append("latest survey: table or survey name not found")
        form, opts = survey_options(page)
        if form and form["method"] == "get":
            for o in opts:
                have = surveys.get(o["text"]) or {}
                if o["selected"] or (have.get("georgia_power") and (have.get("average") or 0) >= 10):
                    continue
                params = {**form["fields"], form["select"]: o["value"], "c": str(SURVEY_KWH)}
                u = urllib.parse.urljoin(SURVEY_URL, form["action"] or SURVEY_URL) + "?" + urllib.parse.urlencode(params)
                try:
                    got = parse_survey(f.get(u))
                except Exception as ex:
                    problems.append(f"{o['text']}: {type(ex).__name__}")
                    continue
                # Keep it only if the page says it is showing the survey asked for.
                if got and got["survey"] == o["text"]:
                    surveys[o["text"]] = {**got, "url": u, "read": now}
                else:
                    problems.append(f"{o['text']}: page did not show that survey")
        elif opts:
            problems.append(f"earlier surveys: picker form is {form['method'] if form else 'missing'}, not read")
    except Exception as ex:
        problems.append(f"survey page: {type(ex).__name__}")
    save_json(path, {"read": now, "kwh": SURVEY_KWH, "page": SURVEY_URL, "surveys": surveys, "problems": problems})
    print(f"household: {len(surveys)} rate surveys, {len(problems)} problems")

    # Gas pricing index: one page a month, each with the month's table as a PDF.
    path = OUT_DIR / "gas-index.json"
    old = json.loads(path.read_text()) if path.exists() else {"months": {}}
    months, problems = old.get("months", {}), []
    site_files = set()
    try:
        index_html = f.get(GAS_INDEX_URL)
        links = gas_month_links(index_html)
        # Files linked from the index page too (header, footer, sidebar) are the
        # site's own forms, not a month's table.
        site_files = {urllib.parse.urljoin(GAS_INDEX_URL, h.strip()) for h, _ in parse_html(index_html).links}
    except Exception as ex:
        links = []
        problems.append(f"index page: {type(ex).__name__}")
    for ym, murl in links:
        if months.get(ym, {}).get("marketers") and months[ym].get("parser") == GAS_PARSER:
            continue  # a month's table doesn't change once posted; read it once per parser
        stage = "month page"
        try:
            files = gas_table_files(parse_html(f.get(murl)).links, murl, ym, site_files)
            if not files:
                problems.append(f"{ym}: no table file on the page")
                continue
            stage = "table file"
            tried, kept = [], None
            for u in files:
                try:
                    data = f.get(u, max_bytes=20_000_000)
                except Exception as ex:
                    tried.append(f"{u} ({type(ex).__name__} {getattr(ex, 'code', '')})".replace(" )", ")"))
                    continue
                text, how = extract.text_for(u.split("/")[-1].split("?")[0], data)
                got = parse_gas_pdf_text(text or "")
                if got["marketers"]:
                    # The full table text is kept beside the index so the read can be
                    # checked by hand against the table (Dec 4, 2026).
                    tdir = OUT_DIR / "gas-text"
                    tdir.mkdir(parents=True, exist_ok=True)
                    (tdir / f"{ym}.txt").write_text(text or "")
                    kept = {**got, "page": murl, "pdf": u, "read": now, "text_file": f"data/household/gas-text/{ym}.txt",
                            "sha256": hashlib.sha256(data).hexdigest()}
                    break
                tried.append(f"{u} (no marketer bills found)")
                if "variable" in u.lower():
                    tdir = OUT_DIR / "gas-text"
                    tdir.mkdir(parents=True, exist_ok=True)
                    (tdir / f"{ym}.unread.txt").write_text(text or "")
            if kept:
                months[ym] = kept
            else:
                months.pop(ym, None)
                problems.append(f"{ym}: table file: " + "; ".join(tried))
        except Exception as ex:
            problems.append(f"{ym}: {stage}: {type(ex).__name__} {getattr(ex, 'code', '')}".strip())
    save_json(path, {"read": now, "page": GAS_INDEX_URL, "months": dict(sorted(months.items())),
                     "problems": problems})
    print(f"household: {len(months)} gas months, {len(problems)} problems")
    return 0


# --- The pages ----------------------------------------------------------------
# Two pages (Paul, Nov 30): bills.html and disconnections.html. Each chart point
# is a button that shows its figure, what kind of figure it is and its source
# when pointed at, focused or tapped. The tables underneath carry every figure,
# so nothing depends on the script.

STYLE = (
    '<style>.hh h2{margin-top:44px}.hh td.num,.hh th.num{text-align:right;font-variant-numeric:tabular-nums}'
    '.hh .tc{color:var(--muted)}.hh .pair{font:500 12px/1 "IBM Plex Mono",monospace;letter-spacing:.08em;'
    'text-transform:uppercase;margin:0 0 18px;display:flex;gap:14px;flex-wrap:wrap}'
    '.hh .pair a[aria-current]{text-decoration-thickness:3px}'
    '.hh-chart{position:relative;max-width:860px;margin:18px 0 6px}.hh-chart svg{display:block;width:100%;height:auto;overflow:visible}'
    '.hh-chart .grid{stroke:var(--line);stroke-width:1}.hh-chart .ax{fill:var(--muted);font:11px "IBM Plex Mono",monospace}'
    '.hh-chart .s-sum{stroke:var(--amber);stroke-width:2.5;fill:none}.hh-chart .s-win{stroke:var(--ink);stroke-width:1.5;'
    'stroke-dasharray:4 3;fill:none}.hh-chart .p-sum{fill:var(--amber);stroke:var(--ink);stroke-width:1}'
    '.hh-chart .p-win{fill:var(--paper);stroke:var(--ink);stroke-width:1.5}.hh-chart .p-ord{fill:var(--ink)}'
    '.hh-chart .ord-line{stroke:var(--ink);stroke-width:1;stroke-dasharray:2 3}.hh-chart .ord-t{fill:var(--ink);'
    'font:600 11px "IBM Plex Mono",monospace}.hh-chart .bar{fill:var(--amber)}'
    '.hh-chart .hv{cursor:pointer;outline:none}.hh-chart .hv:hover,.hh-chart .hv:focus-visible,.hh-chart .hv.on{stroke:var(--ink);stroke-width:2.5}'
    '.hh-chart .bar.hv:hover,.hh-chart .bar.hv:focus-visible,.hh-chart .bar.on{fill:var(--ink);stroke:none}'
    '.hh-pop{position:absolute;z-index:5;max-width:300px;background:var(--paper);border:1px solid var(--ink);'
    'box-shadow:4px 4px 0 var(--amber);padding:10px 12px;font-size:14px;line-height:1.4}'
    '.hh-pop b{display:block;font-size:15px}.hh-pop .v{font:600 20px/1.2 "Space Grotesk",system-ui,sans-serif;margin:4px 0}'
    '.hh-pop .tag{margin:4px 0 6px}.hh-pop .src{display:block;margin-top:6px;font-size:13px}'
    '.hh .key{display:flex;gap:6px 18px;flex-wrap:wrap;font-size:14px;color:var(--muted);margin:0 0 6px}'
    '.hh .key i{display:inline-block;width:11px;height:11px;margin-right:6px;vertical-align:-1px}'
    '.hh .key .k-sum{background:var(--amber);border:1px solid var(--ink);border-radius:50%}'
    '.hh .key .k-win{background:var(--paper);border:1.5px solid var(--ink);border-radius:50%}'
    '.hh .key .k-ord{background:var(--ink);transform:rotate(45deg) scale(.85)}.hh .key .k-bar{background:var(--amber)}'
    '.hh .kind{font:500 11px/1 "IBM Plex Mono",monospace;padding:4px 6px;border:1px solid var(--ink);white-space:nowrap}'
    '.hh .kind.ord{background:var(--ink);color:var(--paper)}.hh .kind.promo{background:var(--amber);color:var(--ink)}'
    '.hh-chart .g-rng{stroke:var(--muted);stroke-width:3;opacity:.55}.hh-chart .g-std{stroke:var(--ink);stroke-width:1.5;fill:none}'
    '.hh-chart .p-promo{fill:var(--amber);stroke:var(--ink);stroke-width:1}.hh-chart .p-plan{fill:var(--paper);stroke:var(--ink);stroke-width:1.2}'
    '.hh-chart .grid,.hh-chart .ax,.hh-chart .g-rng,.hh-chart .g-std,.hh-chart .p-promo,.hh-chart .p-plan{pointer-events:none}.hh-chart .col{fill:transparent}.hh-chart .col.hv:hover,.hh-chart .col.on{fill:var(--line);stroke:none;opacity:.6}'
    '.hh .key .k-rng{width:4px;height:14px;background:var(--muted);opacity:.55;vertical-align:-3px}'
    '.hh .key .k-std{height:0;border-top:1.5px solid var(--ink);width:16px;vertical-align:3px}'
    '.hh .key .k-promo{background:var(--amber);border:1px solid var(--ink);border-radius:50%}'
    '.hh .key .k-plan{background:var(--paper);border:1.2px solid var(--ink);border-radius:50%}.hh .tbl{overflow-x:auto}</style>')
TO_CONFIRM = '<span class="tc">[to confirm]</span>'

# One small script for both pages: show the pointed-at, focused or tapped
# point's details beside it; a tap pins it; Escape or a tap elsewhere closes it.
HOVER_JS = r"""(function(){var c=document.currentScript.previousElementSibling;if(!c||!c.classList.contains('hh-chart'))return;
var pop=c.querySelector('.hh-pop'),cur=null,pin=false,t=null;
function esc(x){return String(x).replace(/[&<>"]/g,function(k){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[k]})}
function show(g,p){clearTimeout(t);if(cur)cur.classList.remove('on');cur=g;pin=!!p;g.classList.add('on');var d=g.dataset,h='<b>'+esc(d.t)+'</b>';
 if(d.v)h+='<div class="v">'+esc(d.v)+'</div>';if(d.k)h+='<span class="kind'+(d.ko?' ord':'')+'">'+esc(d.k)+'</span>';
 (d.l||'').split('|').forEach(function(x){if(x)h+='<div>'+esc(x)+'</div>'});
 if(d.href)h+='<a class="src" target="_blank" rel="noopener" href="'+esc(d.href)+'">'+esc(d.s||'Source')+'</a>';
 pop.innerHTML=h;pop.hidden=false;var r=g.getBoundingClientRect(),b=c.getBoundingClientRect(),w=pop.offsetWidth,x=r.left-b.left+r.width/2-w/2,y=r.top-b.top-pop.offsetHeight-10;
 pop.style.left=Math.max(0,Math.min(x,b.width-w))+'px';pop.style.top=(y<0?r.bottom-b.top+10:y)+'px'}
function hide(){if(cur)cur.classList.remove('on');cur=null;pin=false;pop.hidden=true}
function later(){clearTimeout(t);if(!pin)t=setTimeout(hide,300)}
c.addEventListener('mouseover',function(v){var g=v.target.closest('.hv');if(g&&g!==cur&&!pin)show(g,false)});
c.addEventListener('mouseleave',later);pop.addEventListener('mouseenter',function(){clearTimeout(t)});
c.addEventListener('focusin',function(v){var g=v.target.closest('.hv');if(g)show(g,pin)});
c.addEventListener('click',function(v){var g=v.target.closest('.hv');if(!g)return;if(g===cur&&pin)hide();else show(g,true)});
c.addEventListener('keydown',function(v){var g=v.target.closest('.hv');if(!g)return;if(v.key==='Enter'||v.key===' '){v.preventDefault();show(g,true)}
 else if(v.key==='ArrowRight'||v.key==='ArrowLeft'){v.preventDefault();var a=[].slice.call(c.querySelectorAll('.hv')),i=a.indexOf(g)+(v.key==='ArrowRight'?1:-1);if(a[i])a[i].focus()}});
document.addEventListener('click',function(v){if(cur&&!c.contains(v.target))hide()});
document.addEventListener('keydown',function(v){if(v.key==='Escape'&&cur)hide()});})();"""


def _load(name: str) -> dict:
    p = OUT_DIR / name
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def _n(v) -> str:
    if v is None:
        return "redacted"
    return f"{v:,.0f}" if isinstance(v, (int, float)) else e(str(v))


def _mon(ym: str) -> str:
    y, m = ym.split("-")
    return f"{MONTH_NAMES[int(m) - 1][:3]} {y}"


def _doc(site, doc: int, label: str | None = None) -> str:
    return f'<a href="{site.PSC_DOC}{doc}">{e(label or f"Document {doc}")}</a>'


def _day(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d:%b} {d.day}, {d.year}"


def _attrs(title, value=None, kind=None, order=False, lines=(), href=None, src=None) -> str:
    """data- attributes the hover script reads; all plain text, escaped here."""
    a = {"t": title, "v": value, "k": kind, "ko": "1" if order else None,
         "l": "|".join(x.replace("|", "/") for x in lines if x), "href": href, "s": src}
    return " ".join(f'data-{k}="{e(str(v))}"' for k, v in a.items() if v)


def _chart(svg: str, label: str) -> str:
    return (f'<div class="hh-chart"><svg {svg[0]} role="group" aria-label="{e(label)}">{svg[1]}</svg>'
            '<div class="hh-pop" role="status" aria-live="polite" hidden></div></div>'
            f'<script>{HOVER_JS}</script>')


def _survey_key(name: str) -> tuple:
    m = re.search(r"(summer|winter)\s+(20\d\d)", name or "", re.I)
    return (int(m.group(2)), 1 if m.group(1).lower() == "summer" else 0) if m else (0, 0)


def _survey_date(name: str) -> dt.date:
    """Summer surveys price July rates and winter surveys January rates."""
    y, summer = _survey_key(name)
    return dt.date(y, 7 if summer else 1, 1)


def load_bill_changes() -> list[dict]:
    try:
        return json.loads((REFERENCE / "bill-changes.json").read_text()).get("changes", [])
    except (OSError, ValueError):
        return []


KIND_SURVEY = "Rate survey: total bill"
KIND_ORDER = "Commission order: change to the bill"


def bill_items(site, survey: dict, changes: list[dict]) -> list[dict]:
    """The survey totals and the order-stated changes as one dated list, each marked by kind."""
    items = []
    for s in (survey.get("surveys") or {}).values():
        if s.get("georgia_power") is None:
            continue
        avg = s.get("average") if (s.get("average") or 0) >= 10 else None
        items.append({"date": _survey_date(s["survey"]), "kind": "survey", "season": _survey_key(s["survey"])[1],
                      "title": f'{s["survey"]} rate survey', "amount": s["georgia_power"],
                      "figure": f'${s["georgia_power"]:.2f}', "what": f"Georgia Power, {SURVEY_KWH:,} kWh a month",
                      "lines": [f"Georgia Power's charge for {SURVEY_KWH:,} kWh, "
                                f'{"July" if _survey_key(s["survey"])[1] else "January"} rates',
                                f"Average of providers surveyed: ${avg:.2f}" if avg else ""],
                      "href": s["url"], "src": "The Commission's rate survey page",
                      "sources_html": f'<a href="{e(s["url"])}">Rate survey page</a>'})
    for c in changes:
        amt = c.get("change_1000kwh")
        fig = (("+" if amt > 0 else "−") + f"${abs(amt):.2f}" + (" (approx.)" if c.get("approx") else "")) if amt is not None else None
        first = c["sources"][0]
        items.append({"date": dt.date.fromisoformat(c["effective"]), "kind": "order", "season": None,
                      "title": f'Bills from {_day(c["effective"])}', "amount": amt, "figure": fig,
                      "what": c["what"], "lines": [c["what"], "A month, at 1,000 kWh, as the order states it"],
                      "href": f'{site.PSC_DOC}{first["document_id"]}', "src": f'Order, Docket {first["docket"]}',
                      "sources_html": ", ".join(_doc(site, s["document_id"], f'Order, Docket {s["docket"]}')
                                                for s in c["sources"])})
    return sorted(items, key=lambda i: i["date"])


def bills_chart(items: list[dict]) -> str:
    pts = [i for i in items if i["kind"] == "survey"]
    if not pts:
        return ""
    W, H, L, R, T, B = 820, 330, 52, 18, 16, 64
    d0 = dt.date(min(i["date"] for i in items).year, 1, 1)
    d1 = dt.date(max(i["date"] for i in items).year + 1, 1, 1)
    lo = 20 * int(min(p["amount"] for p in pts) // 20) - 20
    hi = 20 * int(max(p["amount"] for p in pts) // 20 + 1) + 20
    plot_b = H - B
    def x(d): return L + (W - L - R) * (d - d0).days / (d1 - d0).days
    def y(v): return T + (plot_b - T) * (hi - v) / (hi - lo)
    g = []
    for v in range(lo, hi + 1, 20):
        g.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                 f'<text class="ax" x="{L - 8}" y="{y(v) + 4:.1f}" text-anchor="end">${v}</text>')
    for yr in range(d0.year, d1.year):
        xm = x(dt.date(yr, 7, 1))
        g.append(f'<text class="ax" x="{xm:.1f}" y="{plot_b + 18}" text-anchor="middle">{yr}</text>'
                 f'<line class="grid" x1="{x(dt.date(yr, 1, 1)):.1f}" x2="{x(dt.date(yr, 1, 1)):.1f}" y1="{plot_b}" y2="{plot_b + 6}"/>')
    for season, cls in ((1, "s-sum"), (0, "s-win")):
        ser = [p for p in pts if p["season"] == season]
        if len(ser) > 1:
            g.append(f'<polyline class="{cls}" points="' + " ".join(f'{x(p["date"]):.1f},{y(p["amount"]):.1f}' for p in ser) + '"/>')
    marks = []
    band = plot_b + 40
    g.append(f'<text class="ax" x="{L - 8}" y="{band + 4}" text-anchor="end">orders</text>')
    for i in items:
        a = _attrs(i["title"], i["figure"], KIND_SURVEY if i["kind"] == "survey" else KIND_ORDER,
                   i["kind"] == "order", i["lines"], i["href"], i["src"])
        if i["kind"] == "survey":
            marks.append(f'<circle class="hv {"p-sum" if i["season"] else "p-win"}" cx="{x(i["date"]):.1f}" '
                         f'cy="{y(i["amount"]):.1f}" r="6" tabindex="0" role="button" '
                         f'aria-label="{e(i["title"])}: {e(i["figure"])}" {a}/>')
        else:
            cx = x(i["date"])
            g.append(f'<line class="ord-line" x1="{cx:.1f}" x2="{cx:.1f}" y1="{T}" y2="{band - 8}"/>')
            if i["figure"]:
                g.append(f'<text class="ord-t" x="{cx + 10:.1f}" y="{band + 4}">{e(i["figure"].split(" ")[0])}</text>')
            marks.append(f'<rect class="hv p-ord" x="{cx - 6:.1f}" y="{band - 6}" width="12" height="12" '
                         f'transform="rotate(45 {cx:.1f} {band})" tabindex="0" role="button" '
                         f'aria-label="{e(i["title"])}: {e(i["figure"] or "")}" {a}/>')
    svg = (f'viewBox="0 0 {W} {H}"', "".join(g) + "".join(marks))
    return _chart(svg, f"Georgia Power's bill at {SURVEY_KWH:,} kWh in each Commission rate survey, "
                       "with the bill changes stated in Commission orders. Choose a point for its source.")


def section_bills(site, survey: dict, changes: list[dict], with_parts: bool = False) -> str:
    items = bill_items(site, survey, changes)
    head = ('<h2 id="bill">What a typical Georgia Power bill costs</h2>'
            f'<p>Two kinds of figures, kept apart and marked. <b>Rate survey</b> figures are the Commission\'s own total for '
            f'a {SURVEY_KWH:,} kWh month; summer surveys use July rates and winter surveys use January rates. '
            '<b>Commission order</b> figures are changes to that bill as an order states them, from the date the order '
            'says bills change. Point at, focus or tap a point to see its figure and source.</p>')
    if not items:
        return head + f'<p>The survey has not been read into the record yet. {TO_CONFIRM}</p>'
    key = ('<p class="key"><span><i class="k-sum"></i>Rate survey, summer</span><span><i class="k-win"></i>Rate survey, winter</span>'
           '<span><i class="k-ord"></i>Commission order: change to the bill</span></p>')
    trs = "".join(
        f'<tr><td>{e(i["title"].replace(" rate survey", "") if i["kind"] == "survey" else _day(i["date"].isoformat()))}</td>'
        f'<td><span class="kind{" ord" if i["kind"] == "order" else ""}">{"Rate survey" if i["kind"] == "survey" else "Commission order"}</span></td>'
        f'<td class="num">{e(i["figure"]) if i["figure"] else TO_CONFIRM}</td><td>{e(i["what"])}</td><td>{i["sources_html"]}</td></tr>'
        for i in reversed(items))
    table = ('<div class="tbl"><table class="wide"><thead><tr><th>When</th><th>Kind</th><th class="num">Figure</th>'
             f'<th>What it is</th><th>Source</th></tr></thead><tbody>{trs}</tbody></table></div>')
    parts = "" if with_parts else ('<p>The parts of the bill (base rates, fuel, storm recovery and the other riders) are not on this page yet: '
             f'they have to be rebuilt from Georgia Power\'s tariff sheets, and those are not in the record yet. {TO_CONFIRM}</p>')
    return (head + key + bills_chart(items) + table + parts
            + site.copied_note(f"Survey figures copied from the Commission's Residential Rate Survey page ({SURVEY_URL}).",
                               survey.get("read")))


# --- Parts of the bill, rebuilt from the tariff sheets --------------------------
# Rates and the sheets' own words live in data/reference/bill-parts.json; a test
# checks every quote against the stored filing text. Order of calculation is
# Georgia Power's own worked example (Docket 56765, document 226753).

PART_COLORS = {"base": "var(--ink)", "eccr": "var(--amber)", "dsm": "var(--muted)",
               "fuel": "var(--graphite, #4E5A66)", "mff": "var(--line)"}


def load_bill_parts() -> dict:
    try:
        return json.loads((REFERENCE / "bill-parts.json").read_text())
    except (OSError, ValueError):
        return {}


def gas_rows_checked() -> bool:
    try:
        return bool(json.loads((REFERENCE / "household.json").read_text()).get("gas_rows_checked"))
    except (OSError, ValueError):
        return False


def parts_live() -> bool:
    try:
        return bool(json.loads((REFERENCE / "household.json").read_text()).get("parts_live"))
    except (OSError, ValueError):
        return False


def bill_parts(sheet: dict, season: str, kwh: float, days: float, inside: bool = True) -> list[dict]:
    """Each part's dollars for one month, in the order Georgia Power calculates them."""
    by = {p["key"]: p for p in sheet["parts"]}
    b = by["base"]
    energy, left = 0.0, kwh
    for size, cents in b[season]:
        use = left if size is None else min(left, size)
        energy += use * cents / 100
        left -= use
        if left <= 0:
            break
    base = b["basic_per_day"] * days + energy
    out = [{"key": "base", "amount": base}]
    for k in ("eccr", "dsm"):
        out.append({"key": k, "amount": base * by[k]["pct_of_base"] / 100})
    out.append({"key": "fuel", "amount": kwh * by["fuel"][f"{season}_cents"] / 100})
    before = sum(x["amount"] for x in out)
    out.append({"key": "mff", "amount": before * by["mff"]["pct_inside" if inside else "pct_outside"] / 100})
    for x in out:
        x.update(part=by[x["key"]])
    return out


def _rate_text(part: dict, season: str) -> str:
    k = part["key"]
    if k == "base":
        blocks = part[season]
        if len(blocks) == 1:
            kwh = f"{blocks[0][1]:.4f}¢ a kWh"
        else:
            done, bits = 0, []
            for i, (n, c) in enumerate(blocks):
                bits.append(f"{c:.4f}¢ a kWh for the first {n:,}" if i == 0 else
                            f"{c:.4f}¢ for the next {n:,}" if n else f"{c:.4f}¢ over {done:,}")
                done += n or 0
            kwh = ", ".join(bits)
        return f"${part['basic_per_day']:.4f} a day, {kwh}"
    if "pct_of_base" in part:
        return f"{part['pct_of_base']:.4f}% of the base rate"
    if k == "fuel":
        return f"{part[season + '_cents']:.4f}¢ a kWh"
    return f"{part['pct_inside']:.4f}% inside city limits ({part['pct_outside']:.4f}% outside)"


def parts_chart(site, rows: dict) -> str:
    W, L, R, rowh = 820, 92, 18, 46
    H = 30 + rowh * len(rows)
    top = max(sum(x["amount"] for x in r) for r in rows.values())
    hi = 20 * int(top // 20 + 1)
    def x(v): return L + (W - L - R) * v / hi
    g, marks = [], []
    for v in range(0, hi + 1, 20):
        g.append(f'<line class="grid" x1="{x(v):.1f}" x2="{x(v):.1f}" y1="0" y2="{H - 24}"/>'
                 f'<text class="ax" x="{x(v):.1f}" y="{H - 8}" text-anchor="middle">${v}</text>')
    for i, (label, parts) in enumerate(rows.items()):
        y0 = 6 + i * rowh
        g.append(f'<text class="ax" x="{L - 8}" y="{y0 + 20}" text-anchor="end">{e(label)}</text>')
        run = 0.0
        total = sum(p["amount"] for p in parts)
        for p in parts:
            pt = p["part"]
            a = _attrs(f'{label}: {pt["name"]}', f'${p["amount"]:.2f}', "Rebuilt from a tariff sheet", False,
                       [pt["what"], _rate_text(pt, "summer" if label.startswith("Summer") else "winter"),
                        f'{p["amount"] / total * 100:.0f}% of this bill'],
                       f'{site.PSC_DOC}{pt["document_id"]}', f'Tariff filing, Docket {pt["docket"]}')
            marks.append(f'<rect class="hv" x="{x(run):.1f}" y="{y0}" width="{max(1.0, x(run + p["amount"]) - x(run)):.1f}" '
                         f'height="30" style="fill:{PART_COLORS[p["key"]]}" tabindex="0" role="button" '
                         f'aria-label="{e(label)}, {e(pt["name"])}: ${p["amount"]:.2f}" {a}/>')
            run += p["amount"]
        g.append(f'<text class="ord-t" x="{x(run) + 8:.1f}" y="{y0 + 20}">${run:.2f}</text>')
    return _chart((f'viewBox="0 0 {W} {H}"', "".join(g) + "".join(marks)),
                  "The parts of a 1,000 kWh Georgia Power bill, summer and winter, rebuilt from the tariff sheets. "
                  "Choose a part for its rate and source.")


def section_parts(site, ref: dict, survey: dict) -> str:
    sets = ref.get("sets") or []
    if not sets:
        return ""
    sh, kwh, days = sets[-1], ref["kwh"], ref["days"]
    summer, winter = bill_parts(sh, "summer", kwh, days), bill_parts(sh, "winter", kwh, days)
    tot_s, tot_w = sum(p["amount"] for p in summer), sum(p["amount"] for p in winter)
    out_s = sum(p["amount"] for p in bill_parts(sh, "summer", kwh, days, inside=False))
    out_w = sum(p["amount"] for p in bill_parts(sh, "winter", kwh, days, inside=False))
    when = _day(sh["from"])
    head = (f'<h2 id="parts">The parts of a {kwh:,} kWh bill</h2>'
            f'<p>What makes up a {kwh:,} kWh Georgia Power residential bill on the rates in use from bills of {when}, '
            'rebuilt from the tariff sheets Georgia Power filed with the Commission. Summer is June through September and '
            'winter is October through May. These are our arithmetic on the filed rates, not a figure the Commission or '
            'Georgia Power published. Sales tax, which depends on where you live, is left out, as the rate survey leaves it out.</p>')
    key = '<p class="key">' + "".join(
        f'<span><i style="background:{PART_COLORS[p["key"]]};border:1px solid var(--ink)"></i>{e(p["part"]["name"])}</span>'
        for p in summer) + "</p>"
    chart = parts_chart(site, {"Summer": summer, "Winter": winter})
    trs = "".join(
        f'<tr><td>{e(s["part"]["name"])}</td><td>{e(_rate_text(s["part"], "summer"))}'
        + (f'<br><span class="tc">winter: {e(_rate_text(s["part"], "winter"))}</span>' if s["key"] in ("base", "fuel") else "")
        + f'</td><td class="num">${s["amount"]:.2f}</td><td class="num">${w["amount"]:.2f}</td>'
        f'<td>{_doc(site, s["part"]["document_id"], "Filed " + _day(s["part"]["filed"]) + ", Docket " + str(s["part"]["docket"]))}</td></tr>'
        for s, w in zip(summer, winter))
    trs += (f'<tr><td><b>Total, inside city limits</b></td><td></td><td class="num"><b>${tot_s:.2f}</b></td>'
            f'<td class="num"><b>${tot_w:.2f}</b></td><td></td></tr>'
            f'<tr><td>Total, outside city limits</td><td></td><td class="num">${out_s:.2f}</td><td class="num">${out_w:.2f}</td><td></td></tr>')
    table = ('<div class="tbl"><table class="wide"><thead><tr><th>Part</th><th>Rate on the sheet</th>'
             '<th class="num">Summer month</th><th class="num">Winter month</th><th>Tariff sheet</th></tr></thead>'
             f'<tbody>{trs}</tbody></table></div>')
    chk = ""
    sv = (survey.get("surveys") or {}).get(sh.get("check_survey") or "")
    if sv and sv.get("georgia_power") is not None:
        same = abs(sv["georgia_power"] - tot_s) < 0.005
        chk = (f'<p>Check: the Commission\'s {e(sv["survey"])} rate survey gives ${sv["georgia_power"]:.2f} for the same '
               f'summer month; the rebuilt total is ${tot_s:.2f}'
               + (", the same to the cent." if same else f". {TO_CONFIRM}") + "</p>")
    how = (f'<p>How it is figured: the basic service charge for {days:g} days (a year\'s days over twelve), plus the kWh charges; '
           'environmental compliance and energy efficiency charges as a percentage of that base; fuel for each kWh; then '
           'the franchise fee on the total, in the order Georgia Power\'s own worked example uses '
           f'({_doc(site, sh["order_source"]["document_id"], "Docket " + str(sh["order_source"]["docket"]))}). '
           f'{e(sh["from_note"])} (' + ", ".join(_doc(site, x["document_id"], x["label"]) for x in sh["from_source"]) + ').</p>')
    return (head + key + chart + table + chk + how
            + site.copied_note("Rates copied from Georgia Power's tariff sheets on file with the Commission.", ref.get("checked")))


def _base_cell(ym: str, v: dict) -> str:
    """AGL base charge; when the chart gives the figure for another month, say which."""
    if v.get("agl_base_charge") is None:
        return TO_CONFIRM
    cell = "$%.2f" % v["agl_base_charge"]
    bm = v.get("base_charge_month")
    if bm and bm != ym:
        cell += f' <span class="tc">({_mon(bm)} figure, as the chart states)</span>'
    return cell


def _therms_mismatch_note(rows) -> str:
    """Months whose chart states one typical usage but prices its bills at another."""
    odd = [m for m, v in rows if v.get("therms_note")]
    if not odd:
        return ""
    return ('<p>In ' + ", ".join(_mon(m) for m in sorted(odd)) + ', the chart\'s stated typical usage does not match '
            'what its own bills divide out to, so the usage is marked ' + TO_CONFIRM + '. The bills are shown as the chart gives them.</p>')


GAS_FROM = "2020-01"  # Paul, Nov 30: history from 2020
GAS_KIND = "Marketers Pricing Index: typical bill"


def gas_open_plans(v: dict) -> dict | None:
    """Paul, Dec 7, 2026: the range covers every plan open to new customers, and
    the chart's introductory and reward plans ("Other Plans") are marked as promos.
    Left out: the Regulated Provider and plans the chart marks closed."""
    rows = [r for r in v.get("rows") or [] if r["section"] in ("standard", "other")
            and not r.get("regulated_provider") and not r.get("closed")]
    if not rows:
        return None
    std = [r for r in rows if r["section"] == "standard"]
    return {"low": min(rows, key=lambda r: r["bill"]), "high": max(rows, key=lambda r: r["bill"]),
            "std_low": min(std, key=lambda r: r["bill"]) if std else None, "count": len(rows)}


def _gas_bill(r: dict | None) -> str:
    if not r:
        return ""
    return f'${r["bill"]:.2f}' + (' <span class="kind promo">Promo</span>' if r["section"] == "other" else "")


def _plan_line(label: str, r: dict | None) -> str:
    if not r:
        return ""
    return f'{label}: {r["name"]}, ${r["bill"]:.2f}' + (" (promo)" if r["section"] == "other" else "")


def gas_chart(rows: list) -> str:
    pts = [(m, v, gas_open_plans(v)) for m, v in sorted(rows)]
    pts = [p for p in pts if p[2]]
    if len(pts) < 2:
        return ""
    W, H, L, R, T, B = 820, 320, 52, 8, 12, 36
    top = 50 * int(max(o["high"]["bill"] for _, _, o in pts) // 50 + 1)
    cw = (W - L - R) / len(pts)
    def y(v): return T + (H - B - T) * (1 - v / top)
    g, std, cols = [], [], []
    for v in range(0, top + 1, 50):
        g.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                 f'<text class="ax" x="{L - 8}" y="{y(v) + 4:.1f}" text-anchor="end">${v}</text>')
    for i, (m, v, o) in enumerate(pts):
        cx = L + (i + .5) * cw
        if m.endswith("-01") or i == 0:
            g.append(f'<text class="ax" x="{L + i * cw:.1f}" y="{H - B + 18}">{m[:4]}</text>')
        g.append(f'<line class="g-rng" x1="{cx:.1f}" x2="{cx:.1f}" y1="{y(o["low"]["bill"]):.1f}" y2="{y(o["high"]["bill"]):.1f}"/>')
        for end in ("low", "high"):
            r = o[end]
            g.append(f'<circle class="{"p-promo" if r["section"] == "other" else "p-plan"}" cx="{cx:.1f}" '
                     f'cy="{y(r["bill"]):.1f}" r="{min(3.5, cw * .42):.1f}"/>')
        if o["std_low"]:
            std.append(f'{cx:.1f},{y(o["std_low"]["bill"]):.1f}')
        lines = [_plan_line("Lowest", o["low"]), _plan_line("Highest", o["high"]),
                 _plan_line("Lowest standard plan", o["std_low"]),
                 f'Typical use: {v["therms"]} therms' if v.get("therms") else "Typical use: to confirm",
                 f'{o["count"]} plans open to new customers']
        a = _attrs(_mon(m), f'${o["low"]["bill"]:.2f} to ${o["high"]["bill"]:.2f}', GAS_KIND, False, lines,
                   v.get("page"), f"The Commission's pricing index, {_mon(m)}")
        cols.append(f'<rect class="hv col" x="{L + i * cw:.1f}" y="{T}" width="{cw:.1f}" height="{H - B - T}" '
                    f'tabindex="0" role="button" aria-label="{_mon(m)}: ${o["low"]["bill"]:.2f} to ${o["high"]["bill"]:.2f}" {a}/>')
    g.append('<polyline class="g-std" points="' + " ".join(std) + '"/>')
    return _chart((f'viewBox="0 0 {W} {H}"', "".join(cols) + "".join(g)),
                  f"Typical gas bill in the Atlanta Gas Light area each month, {_mon(pts[0][0])} to {_mon(pts[-1][0])}: "
                  "the range across plans open to new customers, with promo plans marked and the lowest standard plan "
                  "drawn as a line. Choose a month for its plans and source.")


def section_gas(site, data: dict) -> str:
    months = data.get("months") or {}
    head = ('<h2 id="gas">Natural gas bills in the Atlanta Gas Light area</h2>'
            '<p>Each month the Commission\'s Marketers Pricing Index lists what a typical customer in the Atlanta Gas Light '
            'area would pay each gas marketer, and the Atlanta Gas Light base charge.</p>')
    rows = [(m, v) for m, v in sorted(months.items(), reverse=True) if v.get("marketers") and m >= GAS_FROM]
    if not gas_rows_checked():
        # Dec 2, 2026: the first full read took the senior pricing sheets and the
        # parser misread them (base charge in the hundreds, "bills" under $5).
        # Rows stay off the page until a read is checked against the tables.
        rows = []
    if not rows:
        return head + f'<p>The pricing index has not been read into the record yet. {TO_CONFIRM}</p>'
    def cells(v):
        o = gas_open_plans(v)
        if o:
            return _gas_bill(o["low"]), _gas_bill(o["high"]), _gas_bill(o["std_low"]), o["count"]
        lo, hi = v.get("lowest"), v.get("highest")
        return ("$%.2f" % lo["bill"] if lo else ""), ("$%.2f" % hi["bill"] if hi else ""), "", v["marketers"]
    trs = ""
    for m, v in rows:
        lo, hi, sl, n = cells(v)
        trs += (f'<tr><td><a href="{e(v["page"])}">{_mon(m)}</a></td>'
                f'<td class="num">{_base_cell(m, v)}</td><td class="num">{lo}</td><td class="num">{hi}</td>'
                f'<td class="num">{sl}</td><td class="num">{v["therms"] if v.get("therms") else TO_CONFIRM}</td>'
                f'<td class="num">{n}</td></tr>')
    key = ('<p class="key"><span><i class="k-rng"></i>Range, plans open to new customers</span>'
           '<span><i class="k-promo"></i>Promo plan (introductory or reward)</span><span><i class="k-plan"></i>Standard plan</span>'
           '<span><i class="k-std"></i>Lowest standard plan</span></p>')
    return head + key + gas_chart(rows) + (
        '<div class="tbl"><table><thead><tr><th>Month</th><th class="num">AGL base charge</th><th class="num">Lowest typical bill</th>'
        '<th class="num">Highest typical bill</th><th class="num">Lowest standard plan</th><th class="num">Typical use, therms</th>'
        f'<th class="num">Plans open to new customers</th></tr></thead><tbody>{trs}</tbody></table></div>'
        + '<p>Lowest and highest cover every plan the chart lists for new customers, in its Standard Plans and Other Plans '
        'sections. They leave out the Regulated Provider, which serves low-income customers qualified by the state and '
        'customers who cannot get service from a marketer, and plans the chart marks as closed to new customers. '
        '<b>Promo</b> marks a plan from the chart\'s Other Plans section, its introductory and reward plans; the chart\'s '
        'notes give each plan\'s terms. The lowest standard plan is shown beside them.</p>'
        + _therms_mismatch_note(rows)
        + '<p>The typical use changes with the season, so the months are not alike: compare a month with the same month a year earlier.</p>'
        + site.copied_note(f"Copied from the Commission's Marketers Pricing Index ({GAS_INDEX_URL}).", data.get("read")))


SHOW = (("disconnections", "Disconnections for nonpayment"),
        ("reconnections", "Reconnections after disconnection"),
        ("notices", "Disconnection notices"),
        ("past_due", "Accounts 30+ days past due"))


def disconnections_chart(site, months: dict, restated: set) -> str:
    keys = [m for m in sorted(months) if months[m]["values"].get("disconnections") is not None]
    vals = [months[m]["values"]["disconnections"] for m in keys]
    if not vals or max(vals) <= 0:
        return ""
    W, H, L, R, T, B = 820, 300, 58, 8, 12, 36
    step = 10_000
    top = step * (max(vals) // step + 1)
    bw = (W - L - R) / len(keys)
    def y(v): return T + (H - B - T) * (1 - v / top)
    g = []
    for v in range(0, top + 1, step):
        g.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                 f'<text class="ax" x="{L - 8}" y="{y(v) + 4:.1f}" text-anchor="end">{v // 1000}k</text>')
    bars = []
    for i, (m, v) in enumerate(zip(keys, vals)):
        x = L + i * bw
        if m.endswith("-01") or i == 0:
            g.append(f'<text class="ax" x="{x:.1f}" y="{H - B + 18}">{m[:4]}</text>')
        vv, src = months[m]["values"], months[m]["source"]
        lines = [f"{t}: {_n(vv[k])}" for k, t in SHOW[1:] if k in vv]
        if m in restated:
            lines.append("A later report changed a figure for this month; this is the later one.")
        a = _attrs(_mon(m), f"{v:,} disconnections", "Georgia Power monthly report", False, lines,
                   f"{site.PSC_DOC}{src['document_id']}",
                   f"Report filed {_day(src['filed_date'])}" if src.get("filed_date") else "Report")
        h = max(1.0, (H - B) - y(v))
        bars.append(f'<rect class="hv bar" x="{x + bw * .12:.1f}" y="{y(v):.1f}" width="{bw * .76:.1f}" height="{h:.1f}" '
                    f'tabindex="0" role="button" aria-label="{_mon(m)}: {v:,} disconnections" {a}/>')
    return _chart((f'viewBox="0 0 {W} {H}"', "".join(g) + "".join(bars)),
                  f"Georgia Power residential disconnections for nonpayment each month, {_mon(keys[0])} to {_mon(keys[-1])}. "
                  "Choose a month for its other figures and source.")


def section_disconnections(site, data: dict) -> str:
    months = (data.get("months") or {}).get("residential") or {}
    head = ('<p>Georgia Power files a bad debt report with the Commission each month in '
            f'<a href="{site.PSC_DOCKET}{REPORT_DOCKET}">Docket {REPORT_DOCKET}</a>. These are its residential figures, '
            'month by month. The company\'s reports say figures can change between monthly filings; where a later report '
            'gives a month a different figure, this page uses the later one.</p>')
    if not months:
        n = len(data.get("reports") or [])
        return head + (f'<p>The reports have not been read into the record yet{f" ({n} found)" if n else ""}. {TO_CONFIRM}</p>')
    restated = [c for c in data.get("restated") or [] if c["section"] == "residential"
                and any(k in c["changed"] for k, _ in SHOW)]
    rmonths = {c["month"] for c in restated}
    trs = []
    for m in sorted(months, reverse=True):
        v, src = months[m]["values"], months[m]["source"]
        cells = "".join(f'<td class="num">{_n(v.get(k)) if k in v else ""}</td>' for k, _ in SHOW)
        label = f"Report filed {_day(src['filed_date'])}" if src.get("filed_date") else None
        trs.append(f'<tr><td>{_mon(m)}</td>{cells}<td>{_doc(site, src["document_id"], label)}</td></tr>')
    latest = next((r for r in reversed(data.get("reports") or []) if r.get("notes")), None)
    notes = ""
    if latest:
        items = "".join(f"<li>{e(n.lstrip('* '))}</li>" for n in latest["notes"])
        notes = (f'<p>Georgia Power\'s latest report ({_doc(site, latest["document_id"], "filed " + _day(latest["filed_date"]))}) '
                 f'adds these notes to its tables:</p><ul>{items}</ul>')
    rnote = (f'<p>{len(rmonths)} month{"s" if len(rmonths) != 1 else ""} had one of these figures changed by a later report.</p>'
             if rmonths else "")
    key = ('<p class="key"><span><i class="k-bar"></i>Residential disconnections for nonpayment, each month</span>'
           '<span>Point at, focus or tap a month for its other figures and source.</span></p>')
    return (head + key + disconnections_chart(site, months, rmonths)
            + '<div class="tbl"><table class="wide"><thead><tr><th>Month</th>'
            + "".join(f'<th class="num">{e(t)}</th>' for _, t in SHOW)
            + f'<th>Source</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div>' + notes + rnote
            + site.copied_note("Figures copied from Georgia Power's monthly bad debt reports in Docket 42516.",
                               data.get("built")))


def _pair(on: str) -> str:
    a = [(PAGE_BILLS, "Bills"), (PAGE_DISC, "Disconnections")]
    return '<div class="pair kicker">' + "".join(
        f'<a target="_self" href="{p}"{" aria-current=\"page\"" if p == on else ""}>{t}</a>' for p, t in a) + "</div>"


def body_bills(site, with_parts: bool | None = None) -> str:
    if with_parts is None:
        with_parts = parts_live()
    return ('<div class="hh">' + _pair(PAGE_BILLS)
            + '<h1>What Georgia households pay for power and gas</h1>'
            '<p class="lede">Georgia Power\'s typical residential bill in each Commission rate survey, the bill changes the '
            'Commission\'s orders state, and what natural gas customers pay in the Atlanta Gas Light area. Every figure links '
            'to the Commission page or filing it comes from.</p>'
            + section_bills(site, _load("rate-survey.json"), load_bill_changes(), with_parts)
            + (section_parts(site, load_bill_parts(), _load("rate-survey.json")) if with_parts else "")
            + section_gas(site, _load("gas-index.json")) + '</div>')


def body_disconnections(site) -> str:
    return ('<div class="hh">' + _pair(PAGE_DISC)
            + '<h1>Georgia Power residential disconnections</h1>'
            '<p class="lede">How many Georgia Power residential customers were disconnected for nonpayment each month since '
            'April 2020, with reconnections, disconnection notices and accounts past due, from the company\'s own monthly '
            'reports to the Commission.</p>'
            + section_disconnections(site, _load("disconnections.json")) + '</div>')


def body(site) -> str:
    """Both pages' bodies, for tests."""
    return body_bills(site) + body_disconnections(site)


def is_live() -> bool:
    try:
        return bool(json.loads((REFERENCE / "household.json").read_text()).get("live"))
    except (OSError, ValueError):
        return False


def write_site() -> list[Path]:
    from . import site
    state = json.loads((DATA / "state.json").read_text()) if (DATA / "state.json").exists() else {}
    site.NIGHTLY_AT, site.STALE = site.copy_status(state)
    out = site.OUT if is_live() else ROOT / "_preview"
    out.mkdir(parents=True, exist_ok=True)
    done = []
    for name, title, fn, on in ((PAGE_BILLS, "Bills", body_bills, "bills"),
                                (PAGE_DISC, "Disconnections", body_disconnections, "disconnections")):
        (out / name).write_text(site.page(title, fn(site), on, extra_head=STYLE))
        done.append(out / name)
        if name == PAGE_BILLS and not parts_live():
            prev = ROOT / "_preview"
            prev.mkdir(parents=True, exist_ok=True)
            (prev / name).write_text(site.page(title, body_bills(site, True), on, extra_head=STYLE))
            print(f"household: bill parts preview written to {(prev / name).relative_to(ROOT)} (not live)")
        print(f"household: page written to {(out / name).relative_to(ROOT)}"
              + ("" if is_live() else " (preview only: not live until data/reference/household.json says so)"))
    return done


def main(argv=None) -> int:
    cmd = (argv or sys.argv[1:] or ["site"])[0]
    if cmd == "collect":
        collect()
    elif cmd == "fetch":
        return fetch()
    elif cmd == "site":
        write_site()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
