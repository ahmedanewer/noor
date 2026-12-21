"""Retrieval over a book: page-level BM25, chapter scoping, context builder.

Retrieval runs at page granularity. Pages are roughly the same length, so one
dense page (a bibliography, an index) cannot outrank a real discussion just by
being short, and every hit already carries the page number the student needs.
"""
import threading

from . import ar, db

_CACHE = {}
_LOCK = threading.Lock()


def get_index(book_id):
    stat = db.one("SELECT count(*) c, coalesce(max(page_no),0) m FROM pages WHERE book_id=?", (book_id,))
    key = (stat["c"], stat["m"])
    with _LOCK:
        hit = _CACHE.get(book_id)
        if hit and hit[0] == key:
            return hit[1], hit[2]
    rows = db.rows(
        "SELECT page_no, text FROM pages WHERE book_id=? AND chars > 40 ORDER BY page_no", (book_id,)
    )
    docs = [ar.tokens(r["text"]) for r in rows]
    index = ar.BM25(docs)
    with _LOCK:
        _CACHE[book_id] = (key, rows, index)
    return rows, index


def invalidate(book_id):
    with _LOCK:
        _CACHE.pop(book_id, None)


def _looks_like_references(text):
    """Bibliography / index pages are dense with short lines and quotes; they
    match rare words well but never answer a student's question."""
    lines = [l for l in text.split("\n") if l.strip()]
    if len(lines) < 8:
        return False
    short = sum(1 for l in lines if len(l.strip()) < 60) / len(lines)
    quotes = (text.count("\u00ab") + text.count("\u00bb")) / max(1.0, len(text) / 100.0)
    return short > 0.55 and (quotes > 0.6 or text.count(":") > 14)


def search(book_id, query, limit=6, page_from=None, page_to=None):
    rows, index = get_index(book_id)
    if not rows:
        return []
    q = ar.tokens(query)
    if not q:
        return []
    idf = index.idf
    # drop words that carry no signal inside this book ("كتاب" on every page):
    # they add noise and let dense pages outrank the page that actually answers.
    weights = {t: idf.get(t, 0.0) for t in set(q)}
    # words that appear on nearly every page ("كتاب") only blur the ranking
    kept = [t for t in q if weights.get(t, 0.0) >= 1.0]
    if kept:
        q = kept
    qset = set(q)
    total_idf = sum(max(idf.get(t, 0.6), 0.6) for t in qset) or 1.0
    rare = {t for t in qset if idf.get(t, 0.0) >= 3.0}
    hits = index.search(q, limit=max(limit * 10, 80))
    out = []
    for score, i in hits:
        r = rows[i]
        pno = r["page_no"]
        if page_from and pno < page_from:
            continue
        if page_to and pno > page_to:
            continue
        page_tokens = set(ar.tokens(r["text"]))
        if rare and not (page_tokens & rare):
            continue
        cov = sum(max(idf.get(t, 0.0), 0.0) for t in (qset & page_tokens)) / total_idf
        adjusted = score
        if _looks_like_references(r["text"]):
            adjusted *= 0.55
        out.append({"page": pno, "page_to": pno, "text": r["text"],
                    "score": round(adjusted, 3), "covered": len(qset & page_tokens)})
        if len(out) >= limit:
            break
    return out


def search_many(book_id, queries, limit=6, page_from=None, page_to=None):
    """Reciprocal-rank merge over several query variants (synonyms, spelling)."""
    merged, weight = {}, {}
    for q in queries:
        for rank, hit in enumerate(search(book_id, q, limit=limit * 2, page_from=page_from, page_to=page_to)):
            k = hit["page"]
            merged.setdefault(k, hit)
            weight[k] = weight.get(k, 0.0) + 1.0 / (40 + rank + 1)
    ranked = sorted(merged.items(), key=lambda kv: weight[kv[0]], reverse=True)
    return [hit for _, hit in ranked[:limit]]


def page_text(book_id, page_no):
    r = db.one("SELECT text FROM pages WHERE book_id=? AND page_no=?", (book_id, page_no))
    return r["text"] if r else ""


def book_text(book_id, page_from, page_to, max_chars=None):
    rows = db.rows(
        "SELECT page_no, text FROM pages WHERE book_id=? AND page_no BETWEEN ? AND ? ORDER BY page_no",
        (book_id, page_from, page_to),
    )
    out, total = [], 0
    for r in rows:
        t = (r["text"] or "").strip()
        if not t:
            continue
        block = "[ص %d]\n%s" % (r["page_no"], t)
        total += len(block)
        out.append(block)
        if max_chars and total > max_chars:
            break
    return "\n\n".join(out)


def best_excerpt(text, query, budget=1500):
    """Return the part of a page that actually answers the query."""
    sents = ar.sentences(text) or [text]
    q = set(ar.tokens(query))
    if not q:
        return text[:budget]
    scored = []
    for i, s in enumerate(sents):
        st = set(ar.tokens(s))
        scored.append((len(q & st), i))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = set()
    size = 0
    for _, i in scored:
        if size >= budget:
            break
        picked.add(i)
        size += len(sents[i]) + 1
    if not picked:
        return text[:budget]
    return " ".join(sents[i] for i in sorted(picked))


def context_block(hits, query="", max_chars=7000):
    parts, total = [], 0
    for h in hits:
        body = best_excerpt(h["text"], query)
        block = "[ص %d]\n%s" % (h["page"], body.strip())
        if total + len(block) > max_chars and parts:
            break
        parts.append(block)
        total += len(block)
    return "\n\n---\n\n".join(parts)


def chapters(book_id):
    return db.rows("SELECT ord, title, page_from, page_to FROM chapters WHERE book_id=? ORDER BY ord", (book_id,))
