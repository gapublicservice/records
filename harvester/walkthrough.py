""""How to read this page": a walkthrough of one docket page, built from that page's own facts.

It follows the general guide on the Public Service site (How to read a docket page), with each
note filled in from the same data the docket page shows. It adds nothing of its own: every number
and date in it is on the page already. No model writes it; it is built with the rest of the site.
Shown only when WALK_ON is True, which waits on a person's yes to the wording.
"""

from __future__ import annotations

import datetime as dt
import html

e = html.escape
WALK_ON = False
GUIDE_URL = "https://www.gapublicservice.org/how-to-read-a-docket-page/"


def _day(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        d = dt.date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    return f"{d:%b} {d.day}, {d.year}"


def _n(k: int, one: str, many: str | None = None) -> str:
    return f"{k:,} {one if k == 1 else (many or one + 's')}"


def notes(d, title: str, meta: dict, v: dict, fs: list[dict], explainer: dict | None,
          agenda_items: list[dict], has_timeline: bool) -> list[tuple[str, str]]:
    """The numbered notes as (heading, HTML text), in page order."""
    out = []
    if meta.get("title"):
        t = f'The title, "{e(title)}", is the Commission\'s own.'
    elif title:
        t = (f'The Commission\'s page for this docket hasn\'t been read yet, so the title shown, "{e(title)}", '
             "is that of its earliest filing in our record.")
    else:
        t = "No title is on file for it yet."
    out.append(("Number and title", f"Docket {e(str(d))} is how the Commission files everything in this case. {t}"))

    if v.get("contested"):
        who = v.get("disagreeing_filers") or []
        t = (f'This docket is tagged "contested": {_n(len(who), "party", "parties")} other than the Commission and its '
             "hearing officers have each filed something whose title objects, opposes, complains, asks for rehearing "
             "or moves to compel, dismiss or strike. It's a rule about filing titles, not a judgment about who is right.")
    else:
        t = ('This docket isn\'t tagged "contested". That tag goes on a docket where two or more different parties '
             "have each filed something whose title objects, opposes, complains, asks for rehearing or moves to "
             "compel, dismiss or strike. It's a rule about filing titles, not a judgment about who is right.")
    out.append(("Tags and the official link", t + " The link under the title opens this docket on the Commission's site."))

    if explainer:
        k = len(explainer.get("sources") or [])
        named = f", and names the {_n(k, 'document')} it rests on by number" if k else ""
        t = (f"The summary at the top was written by Public Service Records from this docket's own filings and orders{named}. "
             f"It was last checked {e(_day(explainer.get('approved_on')))}. The filings are the authority.")
    else:
        t = ("No summary has been written for this docket yet. Summaries are drafted ahead of time from a docket's "
             "own filings and orders, and posted only after a person has read them.")
        if v.get("filings", 0) < 5:
            t += f" With {_n(v.get('filings', 0), 'filing')} in our record, the title and filing list say most of what there is."
    out.append(("What the case is about", t))

    bits = []
    if meta.get("industry"):
        bits.append(f'The Commission labels this docket "{e(meta["industry"])}"')
    if meta.get("status"):
        bits.append(f'lists its status as "{e(meta["status"])}"')
    t = (" and ".join(bits) + ". ") if bits else ""
    t += f"Our record holds {_n(v.get('filings', 0), 'filing')}"
    if v.get("first_filed") and v.get("last_filed"):
        t += (f", filed on {e(_day(v['first_filed']))}" if v["first_filed"] == v["last_filed"]
              else f", from {e(_day(v['first_filed']))} to {e(_day(v['last_filed']))}")
    t += "."
    if (v.get("first_filed") or "9999") < "2022-10":
        t += " Our record starts in September 2022, so earlier filings aren't counted."
    t += " The table also says how many have a file you can download, how many are confidential, and which parties have filed a disagreement."
    out.append(("The case in numbers", t))

    out.append(("How to comment",
                'The <a href="#comment">How to comment</a> box says how the Commission takes public comment on this '
                "case, online and in person, paraphrased from the Commission's own pages with the date we read them. "
                "Check the Commission's pages before you go."))

    if has_timeline:
        t = ('The <a href="#timeline">timeline</a> lists this docket\'s milestones, newest first: orders from the '
             "Commission and its hearing officers, hearings and agenda items, transcripts, and filings whose titles "
             "disagree. They're picked out by written rules. Every filing is in the full list at the bottom.")
    else:
        t = ("This docket has no timeline, because nothing in its record is an order, hearing, agenda item, transcript "
             'or disagreement. Every filing is in the <a href="#filings">full list</a> at the bottom.')
    out.append(("Timeline", t))

    if agenda_items:
        last = max(x["date"] for x in agenda_items)
        t = (f'<a href="#agendas">{_n(len(agenda_items), "Commission agenda item")}</a> in our record name this docket, '
             f"most recently on {e(_day(last))}. Each line is the agenda's own wording; agendas are often amended, so "
             "the Commission's file is the one to cite.") if len(agenda_items) != 1 else (
             f'<a href="#agendas">One Commission agenda item</a> in our record names this docket, on {e(_day(last))}. '
             "The line is the agenda's own wording; agendas are often amended, so the Commission's file is the one to cite.")
    else:
        t = "No Commission agenda in our record names this docket."
    out.append(("On Commission agendas", t))

    cited = v.get("laws_cited") or {}
    if cited:
        t = (f'Filings here cite <a href="#laws">{_n(len(cited), "section")}</a> of Georgia law and Commission rules. '
             "A tag says what a filing cites, not what it argues.")
    else:
        t = "No filing here cites a section of Georgia law or a Commission rule by number that we've found."
    out.append(("Laws cited", t))

    out.append(("When it was copied",
                "Records copies the Commission's site every night at about 3 AM Eastern. The line at the foot of the "
                "page says when it was last copied, so you know how fresh this page is."))
    return out


def block(d, title: str, meta: dict, v: dict, fs: list[dict], explainer: dict | None,
          agenda_items: list[dict], has_timeline: bool) -> str:
    if not WALK_ON:
        return ""
    lis = "".join(f"<li><b>{e(h)}.</b> {t}</li>" for h, t in
                  notes(d, title, meta, v, fs, explainer, agenda_items, has_timeline))
    return (f'<details class="ps-walk" id="how-to-read"><summary>How to read this page</summary>'
            f'<ol>{lis}</ol><p class="muted">Built from this page\'s own facts, following our general guide, '
            f'<a href="{GUIDE_URL}">How to read a docket page</a>.</p></details>')


STYLE = ('<style>.ps-walk{margin:4px 0 22px}.ps-walk>summary{display:inline-block;cursor:pointer;list-style:none;'
         'font:500 13px/1 "IBM Plex Mono",monospace;padding:8px 12px;border:1px solid var(--ink)}'
         '.ps-walk>summary::-webkit-details-marker{display:none}.ps-walk>summary:hover,.ps-walk[open]>summary'
         '{background:var(--ink);color:var(--paper)}.ps-walk ol{max-width:720px;margin:14px 0 8px;padding-left:22px}'
         '.ps-walk li{margin:0 0 10px}</style>')
