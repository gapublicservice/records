"""Publish a committee meeting readout on Ghost, web only (no email).

Each readout Paul has said yes to is staged in ghost_drafts/: SLUG.html (the
HTML card, exactly as built) and an entry in ghost_drafts/posts.json (title,
excerpt, meeting date). This makes a new post with one HTML card, tag Meetings
and the same feature image as the earlier Meetings posts, dated the meeting
day. It never sends email (no newsletter is named) and never overwrites: a slug
that already has a post on Ghost is skipped.

  python -m alerts.readout_post SLUG [SLUG...]          # dry run, changes nothing
  python -m alerts.readout_post --apply SLUG [SLUG...]  # publish

After a publish, record the copy with ghost_guard.py record SLUG and remove the
draft from ghost_drafts/.

  python -m alerts.readout_post --update [--apply] SLUG   # edit a live readout in place

--update is only for a change Paul has said yes to. It needs ghost_drafts/SLUG.before.html,
the copy as last saved: if the live card differs from it (someone edited the post), it
stops. Otherwise it replaces the card and the excerpt and keeps everything else. A
published post stays published and nothing is emailed.
"""
from __future__ import annotations

import json
import pathlib
import sys

from alerts.drift import html_cards, norm

DRAFTS = pathlib.Path(__file__).resolve().parent.parent / "ghost_drafts"
MODEL = "committee-meeting-oct-1-2026"   # an earlier Meetings post, for tag and image
# A staged entry may say "tag": "Sessions" for a session write-up; it then copies
# the tag (and feature image, if any) from an earlier Sessions post.
MODELS = {"Meetings": MODEL, "Sessions": "administrative-session-nov-17-2026"}


def lexical(html: str) -> str:
    return json.dumps({"root": {"children": [{"type": "html", "version": 1, "html": html}],
                                "direction": None, "format": "", "indent": 0,
                                "type": "root", "version": 1}})


def run(slugs: list[str], apply: bool, g=None) -> int:
    if g is None:
        from alerts.ghost import Ghost
        g = Ghost()
    meta = json.loads((DRAFTS / "posts.json").read_text())
    models = {}
    def model_for(tag):
        if tag not in models:
            model = g.call("GET", f"/posts/slug/{MODELS[tag]}/", include="tags")["posts"][0]
            tags = [{"id": t["id"]} for t in model.get("tags") or [] if t.get("name") == tag]
            if not tags or (tag == "Meetings" and not model.get("feature_image")):
                raise SystemExit(f"STOP: {MODELS[tag]} has no {tag} tag or feature image to copy")
            models[tag] = (model, tags)
        return models[tag]
    bad = 0
    for slug in slugs:
        m, path = meta.get(slug), DRAFTS / f"{slug}.html"
        if not m or not path.exists():
            print(f"FAIL {slug}: no staged draft"); bad += 1; continue
        tag = m.get("tag", "Meetings")
        if tag not in MODELS:
            print(f"FAIL {slug}: unknown tag {tag}"); bad += 1; continue
        model, tags = model_for(tag)
        found = g.call("GET", "/posts/", filter=f"slug:{slug}+status:[published,draft,scheduled]", limit=1)["posts"]
        if found:
            print(f"SKIP {slug}: a post with this slug is already on Ghost ({found[0]['status']}); not overwritten")
            continue
        html = path.read_text()
        post = {"title": m["title"], "slug": slug, "custom_excerpt": m["excerpt"],
                "lexical": lexical(html), "status": "published",
                "published_at": f"{m['date']}T22:00:00.000Z", "visibility": "public",
                "tags": tags, "feature_image": model.get("feature_image"),
                "feature_image_alt": model.get("feature_image_alt"),
                "feature_image_caption": model.get("feature_image_caption")}
        if not apply:
            print(f"DRY {slug}: would publish '{m['title']}' dated {m['date']}, tag {tag}, "
                  f"{len(html)} chars, no email, feature image {'copied' if model.get('feature_image') else 'none'}")
            continue
        out = g.call("POST", "/posts/", {"posts": [post]})["posts"][0]
        live = g.call("GET", f"/posts/{out['id']}/", formats="lexical")["posts"][0]
        same = norm(html_cards(live.get("lexical") or "")) == norm(html)
        print(f"{'OK' if same else 'CHECK'} {slug}: {live['status']}, {live.get('url')}, "
              f"email {'none' if not live.get('email') else 'SENT'}, card {'matches' if same else 'DIFFERS'}")
        bad += 0 if same and live["status"] == "published" else 1
    return 1 if bad else 0


def update(slugs: list[str], apply: bool, g=None) -> int:
    if g is None:
        from alerts.ghost import Ghost
        g = Ghost()
    meta = json.loads((DRAFTS / "posts.json").read_text())
    bad = 0
    for slug in slugs:
        m, path, before = meta.get(slug), DRAFTS / f"{slug}.html", DRAFTS / f"{slug}.before.html"
        if not m or not path.exists() or not before.exists():
            print(f"FAIL {slug}: needs a staged draft, a posts.json entry and {slug}.before.html"); bad += 1; continue
        found = g.call("GET", "/posts/", filter=f"slug:{slug}+status:published", formats="lexical", limit=1)["posts"]
        if not found:
            print(f"FAIL {slug}: no published post with this slug"); bad += 1; continue
        post = found[0]
        if norm(html_cards(post.get("lexical") or "")) != norm(before.read_text()):
            print(f"STOP {slug}: the live post differs from the copy we last saved; not changed"); bad += 1; continue
        html = path.read_text()
        if not apply:
            print(f"DRY {slug}: would replace the card ({len(html)} chars) and excerpt, keep it published, no email")
            continue
        g.call("PUT", f"/posts/{post['id']}/", {"posts": [{"lexical": lexical(html),
               "custom_excerpt": m["excerpt"], "updated_at": post["updated_at"]}]})
        live = g.call("GET", f"/posts/{post['id']}/", formats="lexical")["posts"][0]
        same = norm(html_cards(live.get("lexical") or "")) == norm(html) and live.get("custom_excerpt") == m["excerpt"]
        print(f"{'OK' if same else 'CHECK'} {slug}: updated, {live['status']}, {live.get('url')}, "
              f"email {'none' if not live.get('email') else 'SENT'}, card {'matches' if same else 'DIFFERS'}")
        bad += 0 if same and live["status"] == "published" else 1
    return 1 if bad else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    apply = "--apply" in args
    slugs = [a for a in args if a not in ("--apply", "--update")]
    sys.exit(update(slugs, apply) if "--update" in args else run(slugs, apply))
