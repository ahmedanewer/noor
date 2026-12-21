"""Turn an uploaded file into pages, chunks and a chapter map.

Runs in a background thread, commits page by page so a 300-page book never
sits in memory at once and the UI can show real progress.
"""
import os
import re
import subprocess
import unicodedata
import time
import traceback
import uuid

import pymupdf

from . import ar, db, ocr

MIN_PAGE_CHARS = int(os.environ.get("MIN_PAGE_CHARS", "60"))
OCR_DPI = int(os.environ.get("OCR_DPI", "200"))
CHUNK_CHARS = int(os.environ.get("CHUNK_CHARS", "900"))
MAX_BOOK_PAGES = int(os.environ.get("MAX_BOOK_PAGES", "0"))  # 0 = بلا حد


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _set(book_id, **kw):
    keys = ", ".join(f"{k}=?" for k in kw)
    db.run(f"UPDATE books SET {keys} WHERE id=?", (*kw.values(), book_id))


BIDI = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def _clean(text):
    """Normalise glyph forms (Arabic PDFs often embed presentation forms) and
    strip bidi control characters so stored text is searchable and quotable."""
    text = (text or "").replace("\x00", " ")
    text = unicodedata.normalize("NFKC", text)
    text = BIDI.sub("", text)
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _split_chunks(text, max_chars=CHUNK_CHARS):
    """Sentence-aligned chunks: each chunk reads on its own, and short
    reference lines do not become tiny high-scoring documents."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    sents = ar.sentences(text) or [text]
    chunks, buf = [], ""
    for s in sents:
        s = s.strip()
        if not s:
            continue
        if len(s) > max_chars:
            if buf:
                chunks.append(buf)
                buf = ""
            for i in range(0, len(s), max_chars):
                chunks.append(s[i:i + max_chars])
            continue
        if len(buf) + len(s) + 1 <= max_chars:
            buf = (buf + " " + s).strip()
        else:
            if buf:
                chunks.append(buf)
            buf = s
    if buf:
        chunks.append(buf)
    if len(chunks) > 1 and len(chunks[-1]) < 220:
        chunks[-2] = chunks[-2] + " " + chunks[-1]
        chunks.pop()
    return chunks


def _poppler_text(path):
    """Poppler keeps Arabic word spacing far better than in-process extractors."""
    try:
        out = subprocess.run(["pdftotext", "-enc", "UTF-8", path, "-"],
                             capture_output=True, timeout=1800)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or not out.stdout:
        return None
    return out.stdout.decode("utf-8", "replace").split("\f")


def _pdf_pages(path, tmpdir):
    doc = pymupdf.open(path)
    if doc.needs_pass:
        doc.authenticate("")
    n = doc.page_count
    poppler = _poppler_text(path)
    for i in range(n):
        text = ""
        if poppler and i < len(poppler):
            text = poppler[i] or ""
        if len(ar.normalize(text).strip()) < MIN_PAGE_CHARS:
            text = ""
            try:
                text = doc[i].get_text("text") or ""
            except Exception:
                text = ""
        if len(ar.normalize(text).strip()) < MIN_PAGE_CHARS:
            try:
                img = ocr.render_pdf_page(doc, i, dpi=OCR_DPI, out_dir=tmpdir)
                text = ocr.ocr_image(img)
                try:
                    os.remove(img)
                except OSError:
                    pass
                yield i + 1, text, 1
                continue
            except Exception:
                pass
        yield i + 1, text, 0
    doc.close()


def _image_pages(path, tmpdir):
    yield 1, ocr.ocr_image(path), 1


def _docx_pages(path, tmpdir):
    import docx

    d = docx.Document(path)
    buf, page = [], 1
    for p in d.paragraphs:
        t = (p.text or "").strip()
        if not t:
            continue
        style = (p.style.name or "").lower() if p.style is not None else ""
        if style.startswith("heading"):
            t = f"\n{t}\n"
        buf.append(t)
        if sum(len(x) for x in buf) > 1700:
            yield page, "\n".join(buf), 0
            buf, page = [], page + 1
    if buf:
        yield page, "\n".join(buf), 0


def ingest(book_id, path, ext):
    """Blocking ingestion; called from a worker thread."""
    tmpdir = os.path.join(os.path.dirname(path), f"tmp-{book_id}")
    os.makedirs(tmpdir, exist_ok=True)
    try:
        _set(book_id, status="processing", progress=0, error=None)
        total_hint = 1
        if ext == "pdf":
            try:
                doc = pymupdf.open(path)
                total_hint = max(doc.page_count, 1)
                doc.close()
                if MAX_BOOK_PAGES and total_hint > MAX_BOOK_PAGES:
                    raise RuntimeError(f"الكتاب {total_hint} صفحة، والحد في النسخة المجانية {MAX_BOOK_PAGES} صفحة.")
            except Exception:
                total_hint = 1
        db.run("DELETE FROM pages WHERE book_id=?", (book_id,))
        db.run("DELETE FROM chunks WHERE book_id=?", (book_id,))
        db.run("DELETE FROM chapters WHERE book_id=?", (book_id,))

        gen = {"pdf": _pdf_pages, "docx": _docx_pages}.get(ext, _image_pages)(path, tmpdir)

        kept, ocr_pages, count = [], 0, 0
        pending_rows, pending_chunks = [], []
        for pno, text, used_ocr in gen:
            count = pno
            if MAX_BOOK_PAGES and pno > MAX_BOOK_PAGES:
                raise RuntimeError(f"الكتاب أكبر من الحد في النسخة المجانية ({MAX_BOOK_PAGES} صفحة).")
            text = _clean(text)
            if used_ocr:
                ocr_pages += 1
            chars = len(text)
            pending_rows.append((book_id, pno, text, chars, used_ocr))
            for j, ch in enumerate(_split_chunks(text)):
                pending_chunks.append((book_id, pno * 100 + j, pno, pno, ch))
            if len(pending_rows) >= 8:
                db.runmany("INSERT OR REPLACE INTO pages(book_id,page_no,text,chars,ocr) VALUES(?,?,?,?,?)", pending_rows)
                db.runmany("INSERT INTO chunks(book_id,ord,page_from,page_to,text) VALUES(?,?,?,?,?)", pending_chunks)
                pending_rows, pending_chunks = [], []
                _set(book_id, progress=min(95, int(90 * pno / max(total_hint, 1))), page_count=pno, ocr_pages=ocr_pages)
        if pending_rows:
            db.runmany("INSERT OR REPLACE INTO pages(book_id,page_no,text,chars,ocr) VALUES(?,?,?,?,?)", pending_rows)
            db.runmany("INSERT INTO chunks(book_id,ord,page_from,page_to,text) VALUES(?,?,?,?,?)", pending_chunks)

        # drop pages that produced nothing at all (blank scans)
        db.run("DELETE FROM pages WHERE book_id=? AND chars < 3", (book_id,))
        db.run("DELETE FROM chunks WHERE book_id=? AND length(trim(text)) < 3", (book_id,))

        rows = db.rows("SELECT page_no, text FROM pages WHERE book_id=? ORDER BY page_no", (book_id,))
        page_list = [(r["page_no"], r["text"]) for r in rows]
        if not page_list:
            raise RuntimeError("لم نتمكن من قراءة أي نص من الملف. جرّب ملفاً أوضح أو صورة بدقة أعلى.")

        page_count = page_list[-1][0]
        found = ar.detect_chapters(page_list)
        ranges = ar.build_chapter_ranges(found, page_count)
        if not ranges:
            # no headings: fall back to equal reading blocks so ranges still work
            step = max(1, page_count // 6)
            ranges = []
            i, ordn = 1, 1
            while i <= page_count:
                end = min(page_count, i + step - 1)
                ranges.append({"ord": ordn, "title": f"المقطع {ordn} (ص {i}–{end})", "page_from": i, "page_to": end})
                i = end + 1
                ordn += 1
        db.runmany(
            "INSERT OR REPLACE INTO chapters(book_id,ord,title,page_from,page_to) VALUES(?,?,?,?,?)",
            [(book_id, c["ord"], c["title"], c["page_from"], c["page_to"]) for c in ranges],
        )
        n_chunks = db.one("SELECT count(*) c FROM chunks WHERE book_id=?", (book_id,))["c"]
        _set(book_id, status="ready", progress=100, page_count=page_count, ocr_pages=ocr_pages,
             ready_at=_now(), error=None,
             meta=f'{{"chapters":{len(ranges)},"chunks":{n_chunks}}}')
    except Exception as e:
        traceback.print_exc()
        _set(book_id, status="error", error=str(e)[:400])
    finally:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)


def new_book_id():
    return uuid.uuid4().hex[:12]
