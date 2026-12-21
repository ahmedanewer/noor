"""The three student actions: ask, summarise to PDF, build an exam with page refs."""
import json
import os
import re
import time
import uuid

from . import ar, db, llm, prompts, retrieve

DATA_DIR = None  # set by main


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


ORDINALS = {
    "الاول": 1, "الاولي": 1, "الثاني": 2, "الثالث": 3, "الرابع": 4, "الخامس": 5,
    "السادس": 6, "السابع": 7, "الثامن": 8, "التاسع": 9, "العاشر": 10,
    "الحادي عشر": 11, "الثاني عشر": 12, "الثالث عشر": 13, "الرابع عشر": 14,
    "الخامس عشر": 15, "السادس عشر": 16, "السابع عشر": 17, "الثامن عشر": 18,
    "التاسع عشر": 19, "العشرون": 20,
}


def parse_request(text):
    """Read the student's Arabic sentence: what to do, on which chapter/range."""
    t = ar.normalize(text or "")
    kind = "ask"
    if re.search(r"لخ|ملخص|تلخيص|خلاصه|summar", t):
        kind = "summary"
    if re.search(r"اسئل|امتحان|اختبار|كويز|quiz|exam|اختبرني", t):
        kind = "exam"
    chapter = None
    m = re.search(r"(?:الفصل|الباب|الوحده|الوحدة|الجزء)\s+(الاولي|الاول|الثاني|الثالث|الرابع|الخامس|"
                  r"السادس|السابع|الثامن|التاسع|العاشر|الحادي عشر|الثاني عشر|الثالث عشر|الرابع عشر|"
                  r"الخامس عشر|السادس عشر|السابع عشر|الثامن عشر|التاسع عشر|العشرون|\d{1,2})", t)
    if m:
        key = m.group(1)
        chapter = ORDINALS.get(key) or (int(key) if key.isdigit() else None)
    rng = re.search(r"(?:من\s*)?(?:صفحه|صفحة|ص)\s*(\d{1,4})\s*(?:الي|الى|ل|حتي|حتى|–|-)\s*(?:صفحه|صفحة|ص)?\s*(\d{1,4})", t)
    page_from = page_to = None
    if rng:
        a, b = int(rng.group(1)), int(rng.group(2))
        page_from, page_to = min(a, b), max(a, b)
    count = None
    mc = re.search(r"(\d{1,2})\s*(?:سؤال|اسئله|اسئلة|question)", t)
    if mc:
        count = max(3, min(25, int(mc.group(1))))
    return {"kind": kind, "chapter": chapter, "page_from": page_from, "page_to": page_to, "count": count}


def chapters(book_id):
    return [dict(r) for r in retrieve.chapters(book_id)]


def resolve_range(book_id, req, page_count):
    if req.get("page_from") and req.get("page_to"):
        return req["page_from"], req["page_to"], f"الصفحات {req['page_from']}–{req['page_to']}"
    chs = chapters(book_id)
    if req.get("chapter"):
        hit = next((c for c in chs if c["ord"] == req["chapter"]), None)
        if hit:
            return hit["page_from"], hit["page_to"], hit["title"]
        n = req["chapter"]
        if n <= len(chs):
            c = chs[n - 1]
            return c["page_from"], c["page_to"], c["title"]
    if len(chs) == 1:
        c = chs[0]
        return c["page_from"], c["page_to"], c["title"]
    return None


# ------------------------------------------------------------------ answering
def _allowed_pages(hits):
    return {h["page"] for h in hits}


def _sanitize_citations(citations, hits, book_id):
    allowed = _allowed_pages(hits)
    clean = []
    for c in citations or []:
        try:
            p = int(str(c.get("page", "")).strip())
        except Exception:
            continue
        if p not in allowed:
            continue
        quote = (c.get("quote") or "").strip()
        page_txt = ar.normalize(retrieve.page_text(book_id, p))
        if quote and ar.normalize(quote)[:40] not in page_txt:
            quote = _best_quote(page_txt, quote) or quote
        clean.append({"page": p, "quote": quote[:240]})
    seen, out = set(), []
    for c in clean:
        if c["page"] in seen:
            continue
        seen.add(c["page"])
        out.append(c)
    return out


def _best_quote(page_norm, hint):
    words = [w for w in ar.normalize(hint).split() if len(w) > 3][:6]
    for s in ar.sentences(page_norm):
        if any(w in s for w in words):
            return s[:240]
    return ""


def _extractive_answer(book_id, question, hits):
    pages = []
    for h in hits[:3]:
        excerpt = retrieve.best_excerpt(h["text"], question, budget=1200)
        sents = ar.pick_key_sentences(excerpt, limit=3)
        for s in sents:
            pages.append({"page": h["page"], "quote": s[:240]})
        if len(pages) >= 4:
            break
    if not pages:
        return {"answer": "لم أجد في هذا الكتاب مقاطع تتعلق بسؤالك. جرّب صياغة أخرى أو حدد فصلاً.", "found": False, "citations": [], "mode": "extractive"}
    body = "أقرب ما ورد في كتابك عن هذا السؤال:\n" + "\n".join(
        f"• «{p['quote']}» [ص {p['page']}]" for p in pages
    )
    return {
        "answer": body,
        "found": True,
        "citations": pages,
        "mode": "extractive",
        "note": "الإجابة استخراجية من الكتاب (بدون نموذج لغوي). فعّل موديلاً من الإعدادات للحصول على شرح كامل.",
    }


def _coverage(book_id, question, hits):
    """IDF-weighted share of the question's known words that occur in the
    retrieved pages. Words the book never uses are reported separately."""
    q = set(ar.tokens(question))
    if not q:
        return 1.0
    try:
        _rows, index = retrieve.get_index(book_id)
        idf = index.idf
    except Exception:
        idf = {}
    known = {t for t in q if idf.get(t, 0.0) > 0.0}
    if not known:
        return 1.0
    seen = set()
    for h in hits[:5]:
        seen |= set(ar.tokens(h["text"]))
    total = sum(idf.get(t, 1.0) for t in known) or 1.0
    got = sum(idf.get(t, 1.0) for t in known if t in seen)
    return got / total


def unknown_terms(book_id, question):
    """Question words this book never uses at all.

    Dialect verb forms are checked with their prefix removed ("بتتوسع" is the
    book's "توسع"), so only genuinely absent topics are reported."""
    try:
        _rows, index = retrieve.get_index(book_id)
    except Exception:
        return []
    out = []
    for t in ar.tokens(question):
        if index.idf.get(t, 0.0) > 0.0:
            continue
        variants = [t[1:], t[2:], t[3:]]
        if any(len(v) >= 3 and index.idf.get(v, 0.0) > 0.0 for v in variants):
            continue
        if t not in out:
            out.append(t)
    return out


def answer(book, user_id, question):
    cfg = llm.config_for(user_id)
    model = llm.LLM(cfg)
    history_rows = db.rows(
        "SELECT role, content FROM messages WHERE book_id=? AND user_id=? ORDER BY created_at DESC LIMIT 4",
        (book["id"], user_id),
    )
    history = "\n".join(f"{r['role']}: {r['content'][:300]}" for r in reversed(history_rows))

    queries = [question]
    if model.available:
        try:
            exp = model.chat_json(prompts.EXPAND_SYSTEM, f"السؤال: {question}", temperature=0.1, max_tokens=300)
            queries += [q for q in exp.get("queries", []) if isinstance(q, str)][:3]
        except Exception:
            pass
    hits = retrieve.search_many(book["id"], queries, limit=8)
    missing = [t for t in unknown_terms(book["id"], question) if len(t) >= 4 and t not in ar.QUESTION_WORDS]
    if hits and missing and not model.available:
        out = _extractive_answer(book["id"], question, hits)
        out["found"] = False
        out["answer"] = ("الكتاب لا يذكر «" + "»، «".join(missing[:3]) + "» — مفيش أي صفحة فيها الكلمة دي.\n\n" + out["answer"])
        out["hits"] = [{"page": h["page"], "page_to": h["page_to"]} for h in hits[:5]]
        return out
    if hits and _coverage(book["id"], question, hits) < 0.5:
        extra = ("\nمالقيتش في الكتاب كلمة: " + "، ".join(missing[:4])) if missing else ""
        return {"answer": "الكتاب لا يذكر هذا. دوّرت في كل صفحاته على كلمات سؤالك وما لقيتش مقطعاً يتكلم عنه." + extra +
                          "\nجرّب صياغة تانية، أو اسأل عن فصل محدد من القائمة.",
                "found": False, "citations": [], "mode": "none", "hits": []}
    if not hits:
        return {"answer": "لم أجد في هذا الكتاب ما يتعلق بهذا السؤال. جرّب كلمات أخرى أو اسأل عن فصل محدد.",
                "found": False, "citations": [], "mode": "none", "hits": []}

    if not model.available:
        out = _extractive_answer(book["id"], question, hits)
        if missing and out.get("found"):
            out["note"] = ("مالقيتش كلمة «" + "»، «".join(missing[:3]) + "» في الكتاب، "
                           "فدي أقرب الصفحات لسؤالك.")
        out["hits"] = [{"page": h["page"], "page_to": h["page_to"]} for h in hits[:5]]
        return out

    context = retrieve.context_block(hits, question)
    try:
        data = model.chat_json(prompts.ANSWER_SYSTEM, prompts.answer_user(question, context, book["title"], history))
    except llm.LLMError as e:
        out = _extractive_answer(book["id"], question, hits)
        out["note"] = f"تعذّر استخدام النموذج ({e}). هذه إجابة استخراجية من الكتاب."
        out["hits"] = [{"page": h["page"], "page_to": h["page_to"]} for h in hits[:5]]
        return out

    ans = (data.get("answer") or "").strip()
    cits = _sanitize_citations(data.get("citations"), hits, book["id"])
    if not cits:
        cits = [{"page": h["page"], "quote": ar.pick_key_sentences(h["text"], 1)[0][:200] if ar.pick_key_sentences(h["text"], 1) else ""}
                for h in hits[:2]]
    return {
        "answer": ans,
        "found": bool(data.get("found", True)),
        "citations": cits,
        "followups": [f for f in (data.get("followups") or []) if isinstance(f, str)][:3],
        "mode": "llm",
        "hits": [{"page": h["page"], "page_to": h["page_to"]} for h in hits[:5]],
    }


# ------------------------------------------------------------------ summarising
def _llm_summary(model, book, page_from, page_to):
    text = retrieve.book_text(book["id"], page_from, page_to, max_chars=16000)
    if len(text) < 16000:
        return model.chat_json(prompts.SUMMARY_SYSTEM, prompts.summary_user(book["title"], page_from, page_to, text),
                               temperature=0.25, max_tokens=2600)
    # long chapter: summarise in windows, then merge
    parts = _windows(book["id"], page_from, page_to, 6000)
    partials = []
    for (a, b, chunk) in parts:
        try:
            partials.append(model.chat_json(
                prompts.SUMMARY_SYSTEM,
                prompts.summary_user(book["title"], a, b, chunk), temperature=0.25, max_tokens=1800))
        except llm.LLMError:
            continue
    if not partials:
        return None
    merged = json.dumps(partials, ensure_ascii=False)[:14000]
    return model.chat_json(prompts.SUMMARY_REDUCE_SYSTEM,
                           f"ملخصات جزئية:\n{merged}\n\nادمجها في ملخص واحد JSON.", temperature=0.2, max_tokens=2600)


def _windows(book_id, page_from, page_to, size):
    rows = db.rows("SELECT page_no, text FROM pages WHERE book_id=? AND page_no BETWEEN ? AND ? ORDER BY page_no",
                   (book_id, page_from, page_to))
    out, buf, start, cur = [], "", page_from, page_from
    for r in rows:
        t = (r["text"] or "").strip()
        if not t:
            continue
        if buf and len(buf) + len(t) > size:
            out.append((start, cur, buf))
            buf, start = "", r["page_no"]
        buf = f"{buf}\n[t {r['page_no']}]\n{t}" if buf else f"[ص {r['page_no']}]\n{t}"
        cur = r["page_no"]
    if buf:
        out.append((start, cur, buf))
    return out


def _extractive_summary(book_id, page_from, page_to):
    rows = db.rows("SELECT page_no, text FROM pages WHERE book_id=? AND page_no BETWEEN ? AND ? ORDER BY page_no",
                   (book_id, page_from, page_to))
    sections, cur_head, cur_points, bucket = [], None, [], []
    for r in rows:
        t = r["text"] or ""
        if not t.strip():
            continue
        bucket.append((r["page_no"], t))
        if len(bucket) == 4:
            head = f"الصفحات من {bucket[0][0]} إلى {bucket[-1][0]}"
            points = []
            for pno, ptxt in bucket:
                for s in ar.pick_key_sentences(ptxt, 2):
                    points.append(f"{s[:220]} [ص {pno}]")
            sections.append({"heading": head, "points": points[:6]})
            bucket = []
    if bucket:
        head = f"الصفحات من {bucket[0][0]} إلى {bucket[-1][0]}"
        points = []
        for pno, ptxt in bucket:
            for s in ar.pick_key_sentences(ptxt, 2):
                points.append(f"{s[:220]} [ص {pno}]")
        sections.append({"heading": head, "points": points[:6]})
    return {
        "title": f"ملخص من ص {page_from} إلى ص {page_to}",
        "overview": (f"ملخص من أهم جمل النطاق من ص {page_from} إلى ص {page_to}. "
                     "كل نقطة تحتها رقم صفحتها في الكتاب، فتقدر ترجع للأصل مباشرة."),
        "sections": sections,
        "terms": [],
        "exam_focus": [],
    }


def make_summary(book, user_id, page_from, page_to, label):
    cfg = llm.config_for(user_id)
    model = llm.LLM(cfg)
    data, mode = None, "extractive"
    if model.available:
        try:
            data = _llm_summary(model, book, page_from, page_to)
            mode = "llm"
        except llm.LLMError as e:
            data = None
            err = str(e)
        except Exception:
            data = None
            err = "خطأ غير متوقع"
    if not data:
        data = _extractive_summary(book["id"], page_from, page_to)
    data.setdefault("title", label)
    return data, mode


def render_summary_pdf(book, data, page_from, page_to, label, out_dir):
    from . import pdfexport

    os.makedirs(out_dir, exist_ok=True)
    aid = uuid.uuid4().hex[:10]
    path = os.path.join(out_dir, f"summary-{aid}.pdf")
    doc = pdfexport.Doc(path, title="نور · ملخص", footer=book["title"][:48])
    doc.title_block(
        "ملخص من كتابك",
        data.get("title") or label,
        [f"{book['title']} · {label}", f"من ص {page_from} إلى ص {page_to} · {_today()}"],
    )
    overview = (data.get("overview") or "").strip()
    if overview:
        doc.para(overview, size=11)
        doc.rule()
    for sec in data.get("sections") or []:
        head = (sec.get("heading") or "").strip()
        if head:
            doc.h2(head)
        pts = [p for p in (sec.get("points") or []) if isinstance(p, str) and p.strip()]
        if pts:
            doc.bullets(pts)
        doc.y -= 2
    terms = [t for t in (data.get("terms") or []) if isinstance(t, dict) and (t.get("term") or t.get("meaning"))]
    if terms:
        doc.h2("مصطلحات الفصل")
        doc.term_table(terms)
    focus = [f for f in (data.get("exam_focus") or []) if isinstance(f, str) and f.strip()]
    if focus:
        doc.h2("أهم ما يُسأل عنه")
        doc.bullets(focus)
    doc.callout(f"كل نقطة في هذا الملخص مأخوذة من كتابك مع رقم صفحتها. النطاق: {label} (من ص {page_from} إلى ص {page_to}).",
                label="من أين جاء الملخص")
    doc.save()
    return aid, path


def _today():
    return time.strftime("%Y-%m-%d")


# ------------------------------------------------------------------ exams
def make_exam(book, user_id, page_from, page_to, label, count=10):
    cfg = llm.config_for(user_id)
    model = llm.LLM(cfg)
    mode = "extractive"
    if model.available:
        try:
            text = retrieve.book_text(book["id"], page_from, page_to, max_chars=14000)
            mix = "خليط: اختيار من متعدد وأسئلة مقالية قصيرة"
            data = model.chat_json(prompts.EXAM_SYSTEM,
                                   prompts.exam_user(book["title"], page_from, page_to, text, count, mix),
                                   temperature=0.3, max_tokens=3000)
            qs = [q for q in (data.get("questions") or []) if isinstance(q, dict) and q.get("q")]
            cleaned = _clean_questions(book["id"], qs, page_from, page_to)
            if cleaned:
                return {"title": data.get("title") or f"امتحان: {label}", "questions": cleaned}, "llm"
        except (llm.LLMError, Exception):
            pass
    return _extractive_exam(book["id"], page_from, page_to, label, count), mode


def _clean_questions(book_id, qs, page_from, page_to):
    out = []
    for q in qs:
        try:
            page = int(str(q.get("page", "")).strip())
        except Exception:
            continue
        if not (page_from <= page <= page_to):
            continue
        ptext = ar.normalize(retrieve.page_text(book_id, page))
        quote = (q.get("quote") or "").strip()
        if quote and ar.normalize(quote)[:35] not in ptext:
            quote = _best_quote(ptext, quote) or quote
        out.append({
            "q": str(q.get("q"))[:400],
            "type": "mcq" if (q.get("options") and len(q["options"]) >= 2) else "short",
            "options": [str(o)[:200] for o in (q.get("options") or [])][:4],
            "answer": str(q.get("answer") or "")[:400],
            "page": page,
            "quote": quote[:240],
        })
    return out


def _pick_blank(sentence):
    """Choose a content word worth blanking out: long, not a particle, and
    appears exactly once so the blank is unambiguous."""
    cands = re.findall(r"[\u0621-\u064a]{5,}", sentence)
    best = None
    for w in cands:
        if sentence.count(w) != 1:
            continue
        if ar.normalize(w) in ar.STOP:
            continue
        score = len(w) - (2 if w[0] in "وفبلك" else 0)
        if not best or score > best[0]:
            best = (score, w)
    return best[1] if best else None


def _extractive_exam(book_id, page_from, page_to, label, count):
    rows = db.rows("SELECT page_no, text FROM pages WHERE book_id=? AND page_no BETWEEN ? AND ? ORDER BY page_no",
                   (book_id, page_from, page_to))
    questions = []
    for r in rows:
        if len(questions) >= count:
            break
        for s in ar.pick_key_sentences(r["text"] or "", 2):
            target = _pick_blank(s)
            if not target:
                continue
            blank = s.replace(target, "ــــــــ", 1)
            if len(blank) > 260:
                i = blank.find("ــــــــ")
                blank = "… " + blank[max(0, i - 110): i + 120] + " …"
            questions.append({
                "q": f"أكمل من الكتاب: {blank}",
                "type": "short",
                "options": [],
                "answer": target,
                "page": r["page_no"],
                "quote": s[:240],
            })
            if len(questions) >= count:
                break
    return {"title": f"امتحان: {label}", "questions": questions}


def render_exam_pdf(book, exam, page_from, page_to, label, out_dir):
    from . import pdfexport

    os.makedirs(out_dir, exist_ok=True)
    aid = uuid.uuid4().hex[:10]
    path = os.path.join(out_dir, f"exam-{aid}.pdf")
    doc = pdfexport.Doc(path, title="نور · امتحان", footer=book["title"][:48])
    qs = exam.get("questions") or []
    doc.title_block("امتحان من كتابك", exam.get("title") or label,
                    [f"{book['title']} · {label}", f"من ص {page_from} إلى ص {page_to} · {len(qs)} سؤال · {_today()}"])
    for i, q in enumerate(qs, 1):
        doc.h2(f"سؤال {i}")
        doc.para(q["q"], size=10.6)
        if q.get("options"):
            for j, opt in enumerate(q["options"]):
                doc.para(f"{'أبجد'[j] if j < 4 else j}) {opt}", size=10.2, indent=18)
        doc.y -= 6
    doc.new_page()
    doc.title_block("مفتاح الإجابة", "الإجابات وأماكنها في الكتاب",
                    [f"{book['title']} · {label}", "كل إجابة مع صفحتها واقتباس يؤكدها"])
    for i, q in enumerate(qs, 1):
        doc.h2(f"إجابة {i} · ص {q['page']}")
        doc.para(q["answer"], size=10.6, color=pdfexport.ACCENT)
        if q.get("quote"):
            doc.para(f"من الكتاب: «{q['quote']}»", size=9.8, color=pdfexport.MUTED, indent=14)
        doc.y -= 4
    doc.save()
    return aid, path
