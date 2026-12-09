"""Read the text of every filing the record lists but has not read yet, into a second repo.

    python -m harvester.alltext --out ../filing2 [--max-minutes 300] [--limit N]

The record (this repo) stores full text for the dockets it reads closely and
for new filings. About 13,000 older filings on other dockets are listed by
title only. This reads them, newest first, with the same trade-secret checks
as the nightly harvest (harvester.guard), and keeps the results in a separate
public repo, gapublicservice/filing2, so this repo stays small:

    OUT/text/<n // 1000>/<n>/<attachment>.txt   the machine-read text
    OUT/filings/<n // 1000>/<n>.json            what was read: per attachment, how it
                                                was read, its SHA-256 and fetch time,
                                                or why it was withheld or not read

Nothing here changes data/ in this repo, and nothing here goes on the
website: the search index reads OUT only once that step is switched on.

A run stops at --max-minutes and picks up where it left off next time,
because a filing with a file in OUT/filings is skipped. Files that failed to
download are tried again on a later run.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .psc import Fetcher
from .run import DATA, needs_text, read_attachment, save_json, today

RETRY_PREFIX = "download failed"


def meta_path(out: Path, doc_id: int) -> Path:
    return out / "filings" / str(doc_id // 1000) / f"{doc_id}.json"


def text_dest(out: Path, doc_id: int, att_id: int) -> Path:
    return out / "text" / str(doc_id // 1000) / str(doc_id) / f"{att_id}.txt"


def pending(out: Path) -> list[dict]:
    """Records with at least one unread public attachment and no finished entry in OUT, newest first."""
    todo = []
    for path in (DATA / "filings").glob("*/*.json"):
        rec = json.loads(path.read_text())
        if not any(needs_text(a, rec.get("description", "")) for a in rec.get("attachments") or []):
            continue
        mp = meta_path(out, int(rec["document_id"]))
        if mp.exists():
            done = json.loads(mp.read_text())
            if not any((a.get("text") or "").startswith(RETRY_PREFIX) for a in done.get("attachments", [])):
                continue
        todo.append(rec)
    todo.sort(key=lambda r: int(r["document_id"]), reverse=True)
    return todo


def read_filing(fetcher: Fetcher, rec: dict, out: Path) -> dict:
    doc = int(rec["document_id"])
    entry = {"document_id": doc, "dockets": rec.get("dockets", []),
             "filed_date": rec.get("filed_date"), "read": today(), "attachments": []}
    for a in rec.get("attachments") or []:
        if not needs_text(a, rec.get("description", "")):
            continue
        att = {k: a[k] for k in ("attachment_id", "name", "url") if k in a}
        att["trade_secret_marked"] = bool(a.get("trade_secret_marked"))
        read_attachment(fetcher, att, text_dest(out, doc, int(att["attachment_id"])), out)
        entry["attachments"].append(att)
    save_json(meta_path(out, doc), entry)
    return entry


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="harvester.alltext")
    ap.add_argument("--out", type=Path, required=True, help="checkout of the text repo")
    ap.add_argument("--max-minutes", type=float, default=300)
    ap.add_argument("--limit", type=int, default=0, help="stop after this many filings (0: no limit)")
    ap.add_argument("--pause", type=float, default=1.5, help="seconds between requests")
    args = ap.parse_args(argv)
    out = args.out.resolve()
    todo = pending(out)
    print(f"{len(todo):,} filings still to read")
    fetcher = Fetcher(pause=args.pause)
    deadline = time.monotonic() + args.max_minutes * 60
    done = files = withheld = 0
    for rec in todo:
        if time.monotonic() > deadline or (args.limit and done >= args.limit):
            break
        entry = read_filing(fetcher, rec, out)
        done += 1
        files += sum(1 for a in entry["attachments"] if a.get("text_file"))
        withheld += sum(1 for a in entry["attachments"] if a.get("withheld"))
        if done % 100 == 0:
            print(f"  {done:,} filings read", flush=True)
    left = len(todo) - done
    print(f"read {done:,} filings ({files:,} files with text, {withheld:,} withheld); {left:,} left")
    summary = {"at": today(), "read_this_run": done, "left": left}
    (out / "progress.json").write_text(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
