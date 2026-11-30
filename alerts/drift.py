"""Compare Public Service posts on Ghost with the copies we last saved.

Why: a post can be edited by hand in Ghost Admin. If we later save our own copy
over it, that hand edit is lost without anyone noticing. Paul picked two guards
on Nov 30, 2026 ("3"): a check before every save, and a nightly check.

Each post we write is an HTML card. ghost_copies/<slug>.html holds the card's
HTML exactly as we last saved it. This reads each post's HTML card(s) through
the Admin API and compares. Read only: it never changes a post.

  python -m alerts.drift                 # every copy in ghost_copies/
  python -m alerts.drift SLUG [SLUG...]  # just these posts (the before-save check)

Exit 0 when every post matches its copy, 1 when any differs or is missing.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

COPIES = pathlib.Path(__file__).resolve().parent.parent / "ghost_copies"


def html_cards(lexical: str) -> str:
    """Join the HTML of every HTML card in a post's Lexical document, in order."""
    out: list[str] = []

    def walk(node: dict) -> None:
        if node.get("type") == "html":
            out.append(node.get("html") or "")
        for child in node.get("children") or []:
            walk(child)

    walk(json.loads(lexical or "{}").get("root") or {})
    return "\n".join(out)


def norm(text: str) -> str:
    return text.replace("\r\n", "\n").strip()


def first_difference(saved: str, live: str) -> str:
    a, b = norm(saved).split("\n"), norm(live).split("\n")
    for i, (x, y) in enumerate(zip(a, b), 1):
        if x != y:
            j = next((k for k, (p, q) in enumerate(zip(x, y)) if p != q), min(len(x), len(y)))
            lo = max(0, j - 60)
            return f"line {i}: ours …{x[lo:j + 80]}… live …{y[lo:j + 80]}…"
    return f"length: ours has {len(a)} lines, live has {len(b)}"


def compare(slug: str, saved: str, post: dict | None) -> tuple[bool, str]:
    if post is None:
        return False, "no post with this slug on Ghost"
    live = html_cards(post.get("lexical") or "")
    if not live:
        return False, f"post has no HTML card (status {post.get('status')})"
    if norm(live) == norm(saved):
        return True, f"matches (status {post.get('status')}, updated {post.get('updated_at')})"
    return False, f"differs from our copy (updated {post.get('updated_at')}); {first_difference(saved, live)}"


def run(slugs: list[str], g=None) -> int:
    if g is None:
        from alerts.ghost import Ghost
        g = Ghost()
    names = slugs or sorted(p.stem for p in COPIES.glob("*.html"))
    rows, bad = [], 0
    for slug in names:
        path = COPIES / f"{slug}.html"
        if not path.exists():
            ok, why = False, "no saved copy in ghost_copies/"
        else:
            try:
                res = g.call("GET", f"/posts/slug/{slug}/", formats="lexical")
                post = (res.get("posts") or [None])[0]
            except SystemExit as err:
                post = None if "404" in str(err) else {"lexical": "", "status": f"error: {err}"}
            ok, why = compare(slug, path.read_text(), post)
        bad += not ok
        rows.append((slug, "ok" if ok else "DIFFERS", why))
        print(f"{'ok     ' if ok else 'DIFFERS'} {slug}: {why}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(f"## Ghost drift check\n\n{len(names) - bad} of {len(names)} posts match our saved copy.\n\n")
            f.write("| Post | Result | Detail |\n|---|---|---|\n")
            for slug, res, why in rows:
                f.write(f"| {slug} | {res} | {why.replace('|', '/')} |\n")
    print(f"{len(names) - bad} of {len(names)} posts match our saved copy.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(run([s for a in sys.argv[1:] for s in a.replace(",", " ").split()]))
