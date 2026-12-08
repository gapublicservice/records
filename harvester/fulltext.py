"""Search inside filings: a word index over the filing text the record holds.

    python -m harvester.fulltext            # writes _site/pagefind/

The record stores the text of filings on the dockets it reads closely
(PRIORITY_DOCKETS in harvester/run.py) and a few others. This builds a
Pagefind index over that text, so the search page can find a word inside a
filing in the reader's browser, with no server: a search downloads only the
small pieces of the index it needs.

Only text the record already stores goes in, and never an attachment the
trade-secret guard withheld or flagged for review. Each entry carries only
the filing number; the page takes the title, filer, date and docket from
data/filings.json, so the index only changes when the stored text does. The
workflow keeps the last index in a cache keyed on the text, and this reuses
it when nothing changed, so a night with no new text costs no new build.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import sys
from pathlib import Path

from .run import DATA, ROOT, PRIORITY_DOCKETS

OUT = ROOT / "_site" / "pagefind"
CACHE = ROOT / ".pagefind-cache"
STAMP = "built-from.txt"
MAX_CHARS = 8_000_000  # per filing; the longest stored filing (224393) is about 6.8 million characters


def _skip(att: dict) -> bool:
    return bool(att.get("trade_secret_marked") or att.get("withheld") or att.get("review"))


def collect() -> list[tuple[int, str, list[str], str]]:
    """(filing number, text, dockets, year) for every filing with stored text."""
    out = []
    for path in sorted((DATA / "filings").glob("*/*.json")):
        rec = json.loads(path.read_text())
        parts = []
        for att in rec.get("attachments") or []:
            tf = att.get("text_file")
            if not tf or _skip(att):
                continue
            p = ROOT / tf
            if p.exists():
                parts.append(p.read_text(errors="ignore"))
        text = "\n\n".join(t for t in parts if t.strip())
        if not text.strip():
            continue
        dockets = [str(d) for d in rec.get("dockets") or []]
        year = (rec.get("filed_date") or "")[:4]
        out.append((int(rec["document_id"]), text[:MAX_CHARS], dockets, year))
    return out


def fingerprint(items) -> str:
    h = hashlib.sha256()
    h.update(Path(__file__).read_bytes())
    for doc, text, dockets, year in items:
        h.update(f"{doc}|{','.join(dockets)}|{year}|{len(text)}|".encode())
        h.update(hashlib.sha256(text.encode()).digest())
    return h.hexdigest()


def coverage(items) -> dict:
    """What the search page says about which dockets can be searched by text."""
    on_priority = sum(1 for _, _, d, _ in items if PRIORITY_DOCKETS & {int(x) for x in d if x.isdigit()})
    return {"filings": len(items), "on_priority": on_priority,
            "dockets": sorted(PRIORITY_DOCKETS, reverse=True)}


async def _build(items, dest: Path) -> None:
    from pagefind.index import IndexConfig, PagefindIndex
    if dest.exists():
        shutil.rmtree(dest)
    async with PagefindIndex(config=IndexConfig(output_path=str(dest))) as index:
        for doc, text, dockets, year in items:
            await index.add_custom_record(
                url=f"/filing/{doc}", content=text, language="en",
                meta={"id": str(doc)},
                filters={"docket": dockets or ["none"], "year": [year or "unknown"]})
        await index.write_files()


def build() -> dict | None:
    items = collect()
    fp = fingerprint(items)
    stamp = CACHE / STAMP
    if not (stamp.exists() and stamp.read_text().strip() == fp):
        try:
            import pagefind  # noqa: F401
        except ImportError:
            print("pagefind is not installed; search inside filings left off", file=sys.stderr)
            return None
        asyncio.run(_build(items, CACHE / "pagefind"))
        stamp.write_text(fp + "\n")
        print(f"search index built over {len(items):,} filings")
    else:
        print(f"search index unchanged ({len(items):,} filings); reused")
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(CACHE / "pagefind", OUT)
    cov = coverage(items)
    (ROOT / "_site" / "data").mkdir(parents=True, exist_ok=True)
    (ROOT / "_site" / "data" / "fulltext.json").write_text(json.dumps(cov))
    return cov


if __name__ == "__main__":
    sys.exit(0 if build() is not None else 0)
