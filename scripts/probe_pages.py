"""Read-only probe: describe Commission pages and files, change nothing.

    python scripts/probe_pages.py URL [URL ...]

For a page: its title, every link, forms, scripts, frames, any address on
services.psc.ga.gov, and the lines that mention comments or transcripts.
For a file (a DownloadFile address): its size and type, and for a PDF its
page count and how much text the first pages give (typed vs scanned).
Nothing is saved to the repository.
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from harvester.psc import Fetcher, _Lines  # noqa: E402

ALLOWED = ("https://psc.ga.gov/", "https://services.psc.ga.gov/")
f = Fetcher()


def strip(s):
    return re.sub(r"<[^>]+>|\s+", " ", s).strip()


def describe_file(url, data):
    print(f"   file: {len(data):,} bytes, starts {data[:8]!r}")
    if not data.startswith(b"%PDF"):
        # A script or other text file: the addresses it calls and what it says about comments.
        txt = data.decode("utf-8", "replace")
        seen = set()
        for m in re.finditer(r"https?://[^\"'\s<>)]+|/api/[A-Za-z0-9_/.\-{}?=&]+", txt):
            if m.group(0) not in seen:
                seen.add(m.group(0)); print(f"   address {m.group(0)[:180]}")
        for m in re.finditer(r"comment|opinion|transcript", txt, re.I):
            print(f"   says: {txt[max(0, m.start()-100):m.end()+100]!r}")
        return
    with tempfile.NamedTemporaryFile(suffix=".pdf") as t:
        t.write(data); t.flush()
        info = subprocess.run(["pdfinfo", t.name], capture_output=True, text=True).stdout
        pages = re.search(r"Pages:\s+(\d+)", info)
        print("   pdfinfo:", " | ".join(l for l in info.splitlines() if l.split(":")[0] in ("Pages", "Producer", "Creator", "Title")))
        for p in range(1, 6):
            txt = subprocess.run(["pdftotext", "-f", str(p), "-l", str(p), t.name, "-"],
                                 capture_output=True, text=True).stdout
            print(f"   page {p}: {len(txt.strip())} characters of text; first: {strip(txt)[:90]!r}")
        fonts = subprocess.run(["pdffonts", "-l", "5", t.name], capture_output=True, text=True).stdout
        print(f"   fonts on pages 1-5: {max(len(fonts.splitlines()) - 2, 0)}")
        if pages:
            print(f"   pages in all: {pages.group(1)}")


for url in sys.argv[1:]:
    if not url.startswith(ALLOWED):
        print(f"== {url}\n   skipped: not a Commission address"); continue
    try:
        data = f.get(url, max_bytes=80_000_000)
    except Exception as err:  # noqa: BLE001
        print(f"== {url}\n   failed: {type(err).__name__}: {err}"); continue
    print(f"== {url}")
    if "/DownloadFile/" in url or not data.lstrip()[:200].lower().startswith((b"<!doctype", b"<html")):
        describe_file(url, data); continue
    page = data.decode("utf-8", "replace")
    t = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
    print(f"   {len(page):,} bytes; title {strip(t.group(1)) if t else None!r}")
    for href, text in re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S | re.I):
        if href.startswith(("#", "javascript")) and not strip(text):
            continue
        print(f"   link {strip(text)[:70]!r} -> {href[:180]}")
    for m in re.finditer(r"<form\b[^>]*>", page, re.I):
        print(f"   form {m.group(0)[:200]}")
    for m in re.finditer(r"<(?:script|iframe)\b[^>]*src=\"([^\"]+)\"", page, re.I):
        print(f"   src {m.group(1)[:180]}")
    seen = set()
    for m in re.finditer(r"services\.psc\.ga\.gov[^\"'\s<>)]*|/api/[A-Za-z0-9_/.\-{}?=&]+", page):
        if m.group(0) not in seen:
            seen.add(m.group(0)); print(f"   api {m.group(0)[:180]}")
    p = _Lines(); p.feed(page); p.close()
    for i, line in enumerate(p.lines):
        if re.search(r"comment|transcript|attachment|download|file", line, re.I):
            print(f"   line {i}: {line[:200]}")
