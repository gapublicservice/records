"""Turn public attachments into searchable text.

PDF: pdftotext (poppler); when that finds next to no text (a scanned page,
such as a signed order), each page is read by OCR (pdftoppm + tesseract), and
the record says so. Word: the document XML (.docx), or antiword, then catdoc,
for the older .doc format. Rich text: unrtf. Plain text and CSV: as is.
Zip: each file inside, by the same rules, skipping any that the trade-secret
checks in guard.py hold back. Excel workbooks (.xlsx, .xlsm): each sheet's cells,
row by row, when openpyxl is installed. Other formats are listed, not read yet.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections import Counter
from xml.etree import ElementTree

from . import guard

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _ext(name: str) -> str:
    return os.path.splitext(name or "")[1].lower()


def pdf_text(data: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        out = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", f.name, "-"],
                             capture_output=True, timeout=300)
    return out.stdout.decode("utf-8", "replace")


# A page with fewer readable characters than this is treated as a picture.
SCANNED_CHARS_PER_PAGE = 80
OCR_MAX_PAGES = 80
OCR_DPI = 200
OCR_PAGE_TIMEOUT = 120
# OCR time one run may spend in all, so a night of big scans cannot crowd out
# the rest of the harvest. Files left over say so and are read on a later run.
OCR_BUDGET_SECONDS = float(os.environ.get("OCR_BUDGET_SECONDS", 25 * 60))
_ocr_spent = 0.0


def pdf_pages(path: str) -> int:
    try:
        out = subprocess.run(["pdfinfo", path], capture_output=True, timeout=60)
    except Exception:
        return 0
    m = re.search(rb"^Pages:\s+(\d+)", out.stdout, re.M)
    return int(m.group(1)) if m else 0


def _readable(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]", text or ""))


def looks_scanned(text: str, pages: int) -> bool:
    return _readable(text) < SCANNED_CHARS_PER_PAGE * max(pages, 1)


def ocr_pdf(path: str, pages: int) -> tuple[str | None, str]:
    """OCR each page. Returns (text or None, how)."""
    global _ocr_spent
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        return None, "not read: scanned PDF (OCR tools not installed)"
    if _ocr_spent >= OCR_BUDGET_SECONDS:
        return None, "not read yet: scanned PDF, OCR time for this run used up"
    started = time.monotonic()
    last = min(pages, OCR_MAX_PAGES) if pages else OCR_MAX_PAGES
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for page in range(1, last + 1):
            img = os.path.join(tmp, f"p{page}")
            r = subprocess.run(["pdftoppm", "-r", str(OCR_DPI), "-gray", "-png", "-singlefile",
                                "-f", str(page), "-l", str(page), path, img],
                               capture_output=True, timeout=OCR_PAGE_TIMEOUT)
            if r.returncode != 0 or not os.path.exists(img + ".png"):
                if page == 1:
                    return None, "not read: scanned PDF, pages could not be rendered"
                break
            t = subprocess.run(["tesseract", img + ".png", "-", "-l", "eng", "--psm", "3"],
                               capture_output=True, timeout=OCR_PAGE_TIMEOUT)
            out.append(t.stdout.decode("utf-8", "replace"))
            os.unlink(img + ".png")
            if _ocr_spent + time.monotonic() - started >= OCR_BUDGET_SECONDS:
                break
    _ocr_spent += time.monotonic() - started
    text = "\x0c".join(out)
    if _readable(text) < 20:
        return None, "not read: scanned PDF, OCR found no text"
    shown = len(out)
    if pages and shown < pages:
        return text, f"ocr (tesseract; first {shown} of {pages} pages)"
    return text, f"ocr (tesseract; {shown} pages)"


def pdf_read(data: bytes) -> tuple[str | None, str]:
    """pdftotext first; OCR when the file is mostly pictures of pages."""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        out = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", f.name, "-"],
                             capture_output=True, timeout=300)
        text = out.stdout.decode("utf-8", "replace")
        pages = pdf_pages(f.name)
        if not looks_scanned(text, pages):
            return text, "pdftotext"
        ocr, how = ocr_pdf(f.name, pages)
        if ocr is None:
            # Keep whatever pdftotext found (a stamp, a header), and say OCR failed.
            if _readable(text):
                return text, "pdftotext, little text; OCR " + how.split(": ", 1)[-1]
            return None, how
        if _readable(text) > 40:
            # Mixed file: some typed text, some scanned pages. OCR reads both.
            how += ", after pdftotext found little text"
        return ocr, how


def _tool(cmd: list[str], data: bytes, suffix: str) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    with tempfile.NamedTemporaryFile(suffix=suffix) as f:
        f.write(data)
        f.flush()
        try:
            r = subprocess.run(cmd + [f.name], capture_output=True, timeout=120)
        except Exception:
            return None
    out = r.stdout.decode("utf-8", "replace")
    return out if r.returncode == 0 and out.strip() else None


def doc_read(data: bytes) -> tuple[str | None, str]:
    """Older Word (.doc): antiword, then catdoc. Some .doc files are really .docx or RTF."""
    if data[:2] == b"PK":
        return docx_text(data), "docx (named .doc)"
    if data[:5] == b"{\\rtf":
        return rtf_read(data)
    for cmd, how in ((["antiword", "-w", "0"], "doc (antiword)"), (["catdoc", "-w"], "doc (catdoc)")):
        text = _tool(cmd, data, ".doc")
        if text:
            return text, how
    if not (shutil.which("antiword") or shutil.which("catdoc")):
        return None, "not read: .doc (antiword not installed)"
    return None, "not read: .doc, antiword and catdoc could not read it"


def rtf_read(data: bytes) -> tuple[str | None, str]:
    text = _tool(["unrtf", "--text", "--quiet"], data, ".rtf")
    if text:
        text = re.sub(r"\A(?:###.*\n|-{5,}\n)+", "", text)
        return text, "rtf (unrtf)"
    return None, "not read: .rtf" + ("" if shutil.which("unrtf") else " (unrtf not installed)")


def docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml")
    root = ElementTree.fromstring(xml)
    paras = []
    for p in root.iter(W_NS + "p"):
        paras.append("".join(t.text or "" for t in p.iter(W_NS + "t")))
    return "\n".join(paras)


def _cell(v) -> str:
    import datetime as dt
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return f"{v:%b %Y}".upper()
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.2f}"
    return re.sub(r"\s+", " ", str(v)).strip()


def xlsx_text(data: bytes) -> str:
    import openpyxl  # installed where spreadsheets are read (the nightly harvest)
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    try:
        for ws in wb.worksheets:
            out.append(f"----- sheet: {ws.title} -----")
            for row in ws.iter_rows(values_only=True):
                cells = [_cell(v) for v in row]
                if any(cells):
                    out.append("  ".join(c if c else "" for c in cells).strip())
    finally:
        wb.close()
    return "\n".join(out)


def text_for(name: str, data: bytes) -> tuple[str | None, str]:
    """Returns (text or None, how). how says what was done, for the record."""
    ext = _ext(name)
    if not ext and data[:5] == b"%PDF-":
        ext = ".pdf"
    try:
        if ext == ".pdf":
            return pdf_read(data)
        if ext == ".docx":
            return docx_text(data), "docx"
        if ext == ".doc":
            return doc_read(data)
        if ext == ".rtf":
            return rtf_read(data)
        if ext in (".txt", ".csv"):
            return data.decode("utf-8", "replace"), "plain"
        if ext == ".zip":
            return zip_text(data)
        if ext in (".xlsx", ".xlsm"):
            try:
                return xlsx_text(data), "xlsx"
            except ImportError:
                return None, "not read: .xlsx (openpyxl not installed)"
    except Exception as e:  # a bad file should not stop the night
        return None, f"failed: {type(e).__name__}"
    return None, f"not read: {ext or 'unknown type'}"


def zip_text(data: bytes) -> tuple[str | None, str]:
    """Each file inside, by the same rules. Files that could not be read are
    listed at the end of the text with the reason, and counted by reason in how.
    When any were held only for want of OCR time, how starts "not read yet" so
    a later run reads the zip again."""
    parts, skipped, unread = [], 0, []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            if guard.before_download(info.filename, None):
                skipped += 1
                continue
            if info.file_size > 50_000_000:
                unread.append((info.filename, "not read: file too large"))
                continue
            member = z.read(info)
            if guard.metadata_reason(info.filename, member):
                skipped += 1
                continue
            inner, inner_how = text_for(info.filename, member)
            if inner and guard.text_reason(inner)[0]:
                skipped += 1
                continue
            if inner:
                parts.append(f"===== {info.filename} =====\n{inner}")
            else:
                unread.append((info.filename, inner_how or "no text"))
    notes = [f"{len(parts)} read"]
    if unread:
        why = Counter(_short_reason(h) for _, h in unread)
        notes.append(f"{len(unread)} not read: " + ", ".join(f"{n} {r}" for r, n in why.most_common()))
        parts.append("===== files in this zip not read =====\n"
                     + "\n".join(f"{name} ({h})" for name, h in unread))
    if skipped:
        notes.append(f"{skipped} trade-secret-marked files skipped")
    how = "zip (" + "; ".join(notes) + ")"
    if any(h.startswith("not read yet") for _, h in unread):
        how = "not read yet: " + how
    return ("\n\n".join(parts) or None), how


def _short_reason(how: str) -> str:
    """A few words for one unread file: "scanned PDF, OCR time used up", ".xls"."""
    h = re.sub(r"^(not read( yet)?|failed): ", "", how or "no text")
    h = h.replace(", OCR time for this run used up", ", OCR time used up")
    return h[:48]


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\x0c", "\n")
    return re.sub(r"\n{4,}", "\n\n\n", text).strip() + "\n"
