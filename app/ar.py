"""Arabic text handling: normalisation, tokenisation, BM25, chapter detection."""
import math
import re
import unicodedata
from collections import Counter

TASHKEEL = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
NON_WORD = re.compile(r"[^\w\u0621-\u064a]+", re.UNICODE)
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

STOP = set("""
في من على الى إلى عن مع هذا هذه ذلك تلك التي الذي الذين اللذان هو هي هم هن أنا انت أنت نحن كان كانت يكون تكون
قد لقد ثم أو او لا لم لن ما ولا ولكن لكن بل حتى إذا اذا كل بعض غير بين عند لدى منذ خلال بعد قبل فوق تحت أي اي
كما كذلك أيضا ايضا هناك هنا فيه فيها منه منها عليه عليها اليه إليه به بها له لها هوه وكان وقد وهو وهي وهو
""".split())

# Egyptian/Arabic question words and fillers: they carry the intent, not the topic,
# so they must not count as evidence that the book covers something.
QUESTION_WORDS = set("""
ايه إيه لي ليه ليش اللي ازاي ازاى إزاي فين فينو امتي امتى كام مين يعني يعنى عايز عاوز عايزه
ممكن ياريت اشرح اشرحلي اشرحي لخص لخصي ملخص هات هاتي اعمل اعمللي وريني قولي قول بيقول بتقول
بيقولوا قال بتاع بتاعة حاجة حاجه ازاى كده كدا بردو برضه خلاص يبقى بقه طيب خليني اعرف اعرفني
بخصوص بشان عشان علشان كمان كذلك دي ده دول هما انت انتي انا حضرتك عاوزة حضرتك
بيقوله بتقوله بيقولوا بيقولو بتحكي بيحكي بيشرح بتشرح هاتلي قوللي اكتبلي وريني
كتاب مذكره صفحه فصل محتوي مؤلف
""".split())
STOP = STOP | QUESTION_WORDS

_PREFIX = ("وال", "بال", "كال", "فال", "لل", "ال", "و", "ف")
_SUFFIX = ("اتها", "اتهم", "ونها", "تها", "تهم", "كما", "هما", "ات", "ين", "ها", "هم", "هن", "نا", "ه", "ي", "ة")


def normalize(text):
    """Fold Arabic variants so spelling differences do not break matching."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKC", text)
    t = TASHKEEL.sub("", t)
    t = t.translate(AR_DIGITS)
    t = re.sub("[إأآٱ]", "ا", t)
    t = t.replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي").replace("ة", "ه")
    t = t.replace("\u200f", " ").replace("\u200e", " ").replace("\ufeff", " ")
    return t


def stem(word):
    w = word
    if len(w) > 4:
        for p in _PREFIX:
            if w.startswith(p) and len(w) - len(p) >= 3:
                if p in ("و", "ف") and len(w) < 6:
                    continue
                w = w[len(p):]
                break
    if len(w) > 4:
        for s in _SUFFIX:
            if w.endswith(s) and len(w) - len(s) >= 3:
                w = w[: -len(s)]
                break
    return w


def tokens(text):
    t = normalize(text).lower()
    out = []
    for w in NON_WORD.split(t):
        if not w or len(w) < 2 or w.isdigit():
            continue
        s = stem(w)
        if w in STOP or s in STOP:
            continue
        if len(s) >= 2:
            out.append(s)
    return out


class BM25:
    """Small in-memory BM25 index over chunk token lists."""

    def __init__(self, docs, k1=1.35, b=0.72):
        self.k1, self.b = k1, b
        self.docs = docs
        self.n = len(docs)
        self.df = Counter()
        self.tf = []
        total = 0
        for d in docs:
            c = Counter(d)
            self.tf.append(c)
            total += len(d)
            for w in c:
                self.df[w] += 1
        self.avgdl = (total / self.n) if self.n else 1.0
        self.idf = {w: math.log(1 + (self.n - df + 0.5) / (df + 0.5)) for w, df in self.df.items()}

    def search(self, q_tokens, limit=8):
        if not self.n or not q_tokens:
            return []
        scores = []
        for i, c in enumerate(self.tf):
            dl = len(self.docs[i]) or 1
            s = 0.0
            for w in q_tokens:
                f = c.get(w)
                if not f:
                    continue
                idf = self.idf.get(w, 0.0)
                s += idf * (f * (self.k1 + 1)) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            if s > 0:
                scores.append((s, i))
        scores.sort(reverse=True)
        return scores[:limit]


# ---------------------------------------------------------------- chapter map
_ORDINALS = {
    "الاول": 1, "الثاني": 2, "الثالث": 3, "الرابع": 4, "الخامس": 5,
    "السادس": 6, "السابع": 7, "الثامن": 8, "التاسع": 9, "العاشر": 10,
    "الحادي عشر": 11, "الثاني عشر": 12, "الثالث عشر": 13, "الرابع عشر": 14,
    "الخامس عشر": 15, "السادس عشر": 16, "السابع عشر": 17, "الثامن عشر": 18,
    "التاسع عشر": 19, "العشرون": 20, "الحادى عشر": 11,
}
HEAD_RE = re.compile(
    r"(?:^|\n)\s*(?:ال)?(فصل|باب|جزء|وحده|وحدة|مبحث)\s*[:\-]?\s*"
    r"(الاول|الثاني|الثالث|الرابع|الخامس|السادس|السابع|الثامن|التاسع|العاشر|"
    r"الحادي عشر|الحادى عشر|الثاني عشر|الثالث عشر|الرابع عشر|الخامس عشر|"
    r"السادس عشر|السابع عشر|الثامن عشر|التاسع عشر|العشرون|\d{1,3})",
    re.UNICODE,
)


def detect_chapters(pages):
    """Find numbered chapter headings in the first lines of each page.

    Matching runs on normalised text; the title is taken from the page's own
    text so it keeps its hamzas and spelling. Only a strictly increasing 1..n
    sequence is accepted, so a stray heading cannot break the map.
    """
    found = []
    for pno, text in pages:
        raw = (text or "")[:600]
        norm = normalize(raw)
        m = HEAD_RE.search(norm)
        if not m:
            continue
        kind, num = m.group(1), m.group(2)
        num_n = _ORDINALS.get(num) or (int(num) if num.isdigit() else None)
        if num_n is None or num_n > 60:
            continue
        raw_lines = [re.sub(r"\s+", " ", l).strip() for l in raw.split("\n")]
        li = norm[: m.start()].count("\n")
        title = raw_lines[li] if li < len(raw_lines) else ""
        if len(title.split()) <= 3:
            nxt = next((l for l in raw_lines[li + 1:] if l), "")
            if nxt:
                title = f"{title} — {nxt[:70]}" if title else nxt[:80]
        title = title.replace("\u200f", "").replace("\u200e", "").strip()
        found.append({"page": pno, "num": num_n, "kind": kind, "title": title[:100]})

    chapters = []
    last = 0
    for f in found:
        if f["num"] != last + 1:
            continue
        chapters.append(f)
        last = f["num"]
    return chapters


def build_chapter_ranges(chapters, page_count):
    out = []
    for i, c in enumerate(chapters):
        start = c["page"]
        end = chapters[i + 1]["page"] - 1 if i + 1 < len(chapters) else page_count
        if end < start:
            end = start
        out.append({"ord": i + 1, "title": c["title"], "page_from": start, "page_to": end})
    return out


def sentences(text):
    """Split Arabic prose into sentences. PDFs often lose the space after the
    full stop, so the punctuation alone is the boundary."""
    raw = re.split(r"(?<=[.!؟?؛])\s*|\n+", text or "")
    return [p.strip() for p in raw if len(p.strip()) > 25]


def pick_key_sentences(text, limit=8):
    """Extractive fallback: score sentences by informative token density."""
    sents = sentences(text)
    if not sents:
        return []
    df = Counter()
    for s in sents:
        for w in set(tokens(s)):
            df[w] += 1
    scored = []
    for s in sents:
        ts = tokens(s)
        if not ts:
            continue
        score = sum(math.log(1 + len(sents) / (1 + df[w])) for w in ts) / (len(ts) ** 0.5)
        scored.append((score, s))
    scored.sort(reverse=True)
    return [s for _, s in scored[:limit]]
