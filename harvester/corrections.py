"""The Corrections page: the corrections policy and a public correction log.

Policy text: data/reference/corrections-policy.md, written by the editor.
    Plain paragraphs separated by blank lines. A line starting "## " is a
    heading. A paragraph may open with a bold lead, **like this:**, and an
    email address becomes a mail link. The first paragraph is the page's lede.
    The page stays unbuilt while this file is empty or missing.
Correction log: data/reference/corrections.json, a list of entries, newest
    shown first:
    {"date": "2026-12-03",            # when the correction went up
     "page": "positions.html#d57171", # the page on this site, or a full URL
     "wrong": "What the page got wrong, in plain words.",
     "changed": "What was changed, and when."}
    All four fields are required.

ON controls whether the page, its nav link and its footer link are built.
Switch it on only once the editor's policy text is in.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re

from .run import DATA

ON = True
ADDRESS = "corrections@gapublicservice.org"
POLICY = DATA / "reference" / "corrections-policy.md"
LOG = DATA / "reference" / "corrections.json"
FIELDS = ("date", "page", "wrong", "changed")


def policy_text() -> str:
    return POLICY.read_text().strip() if POLICY.exists() else ""


def enabled() -> bool:
    return ON and bool(policy_text())


def load_log() -> list[dict]:
    if not LOG.exists():
        return []
    rows = json.loads(LOG.read_text())
    for i, r in enumerate(rows):
        missing = [f for f in FIELDS if not str(r.get(f, "")).strip()]
        if missing:
            raise SystemExit(f"corrections.json entry {i + 1} is missing {', '.join(missing)}")
        dt.date.fromisoformat(r["date"])
    return sorted(rows, key=lambda r: r["date"], reverse=True)


EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _inline(text: str) -> str:
    """Escape a paragraph, then turn **bold** into strong and addresses into mail links."""
    t = html.escape(" ".join(text.split()))
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    return EMAIL.sub(lambda m: f'<a href="mailto:{m.group(0)}">{m.group(0)}</a>', t)


def _policy_html(text: str) -> str:
    out = []
    for block in re.split(r"\n\s*\n", text):
        b = block.strip()
        if b.startswith("## "):
            out.append(f"<h3>{html.escape(b[3:].strip())}</h3>")
        elif b:
            cls = ' class="lede"' if not out else ""
            out.append(f"<p{cls}>{_inline(b)}</p>")
    return "\n".join(out)


def _when(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x:%b} {x.day}, {x.year}"


def _page_link(p: str) -> str:
    e = html.escape
    href = p if p.startswith("https://") else p.lstrip("/")
    return f'<a href="{e(href, quote=True)}">{e(p)}</a>'


def body(rows: list[dict] | None = None, policy: str | None = None) -> str:
    e = html.escape
    rows = load_log() if rows is None else rows
    policy = policy_text() if policy is None else policy
    if rows:
        trs = "".join(f'<tr><td class="mono">{e(_when(r["date"]))}</td><td>{_page_link(r["page"])}</td>'
                      f'<td>{e(r["wrong"])}</td><td>{e(r["changed"])}</td></tr>' for r in rows)
        log = (f'<table class="wide"><thead><tr><th>Date fixed</th><th>Page</th><th>What was wrong</th>'
               f'<th>What it says now</th></tr></thead><tbody>{trs}</tbody></table>')
    else:
        log = (f'<p class="muted">No corrections yet. If you spot a mistake, tell us at '
               f'<a href="mailto:{ADDRESS}">{ADDRESS}</a>.</p>')
    return f"""<div class="kicker">Corrections</div>
<h1>Corrections</h1>
<section id="policy">
{_policy_html(policy)}
</section>
<section id="log">
{log}
</section>"""
