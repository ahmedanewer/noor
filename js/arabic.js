// Arabic text handling for the browser: normalise, tokenise, shape, and lay out RTL.
import { AR_FORMS, AR_LIGATURES } from './arabic-forms.js';

const TASHKEEL = /[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]/g;
const BIDI_CTRL = /[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]/g;
const NON_WORD = /[^\w\u0621-\u064a]+/u;

export function normalize(text) {
  if (!text) return '';
  return text
    .normalize('NFKC')
    .replace(TASHKEEL, '')
    .replace(BIDI_CTRL, ' ')
    .replace(/[\u0660-\u0669]/g, (d) => String(d.charCodeAt(0) - 0x0660))
    .replace(/[\u06f0-\u06f9]/g, (d) => String(d.charCodeAt(0) - 0x06f0))
    .replace(/[\u0623\u0625\u0622\u0671]/g, '\u0627')
    .replace(/\u0649/g, '\u064a')
    .replace(/\u0624/g, '\u0648')
    .replace(/\u0626/g, '\u064a')
    .replace(/\u0629/g, '\u0647')
    .replace(/\u00a0/g, ' ');
}

/** Make extracted PDF text readable: PDFs often embed presentation forms. */
export function cleanText(text) {
  return String(text || '')
    .normalize('NFKC')
    .replace(BIDI_CTRL, ' ')
    .replace(/\u00a0/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

const STOP = new Set(`في من على الى عن مع هذا هذه ذلك تلك التي الذي الذين اللذان هو هي هم هن انا انت نحن كان كانت يكون تكون
قد لقد ثم او لا لم لن ما ولا ولكن لكن بل حتى اذا كل بعض غير بين عند لدى منذ خلال بعد قبل فوق تحت اي كما كذلك ايضا
هناك هنا فيه فيها منه منها عليه عليها اليه إليه به بها له لها وكان وقد وهو وهي
ايه لي ليه ليش اللي ازاي ازاى فين فينو امتي امتى كام مين يعني يعنى عايز عاوز عايزه ممكن ياريت اشرح اشرحلي اشرحي
لخص لخصي ملخص هات هاتي اعمل اعمللي وريني قولي قول بيقول بتقول بيقولوا بيقولو قال بتاع بتاعة حاجة حاجه كده كدا بردو
برضه خلاص يبقى بقه طيب خليني اعرف اعرفني بخصوص بشان عشان علشان كمان دي ده دول هما حضرتك عاوزة
كتاب مذكره صفحه فصل محتوي مؤلف بيقوله بتقوله بيحكي بتحكي بيشرح بتشرح هاتلي قوللي اكتبلي`.split(/\s+/));

const PREFIX = ['وال', 'بال', 'كال', 'فال', 'لل', 'ال', 'و', 'ف'];
const SUFFIX = ['اتها', 'اتهم', 'ونها', 'تها', 'تهم', 'كما', 'هما', 'ات', 'ين', 'ها', 'هم', 'هن', 'نا', 'ه', 'ي', 'ه'];

export function stem(word) {
  let w = word;
  if (w.length > 4) {
    for (const p of PREFIX) {
      if (w.startsWith(p) && w.length - p.length >= 3) {
        if ((p === 'و' || p === 'ف') && w.length < 6) continue;
        w = w.slice(p.length);
        break;
      }
    }
  }
  if (w.length > 4) {
    for (const s of SUFFIX) {
      if (w.endsWith(s) && w.length - s.length >= 3) {
        w = w.slice(0, -s.length);
        break;
      }
    }
  }
  return w;
}

export function tokens(text) {
  const t = normalize(text).toLowerCase();
  const out = [];
  for (const w of t.split(NON_WORD)) {
    if (!w || w.length < 2 || /^\d+$/.test(w)) continue;
    const s = stem(w);
    if (STOP.has(w) || STOP.has(s)) continue;
    if (s.length >= 2) out.push(s);
  }
  return out;
}

export function sentences(text) {
  return (text || '')
    .split(/(?<=[.!؟?؛])\s*|\n+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 25);
}

export function keySentences(text, limit = 6) {
  const sents = sentences(text);
  if (!sents.length) return [];
  const df = new Map();
  for (const s of sents) for (const w of new Set(tokens(s))) df.set(w, (df.get(w) || 0) + 1);
  const scored = sents.map((s) => {
    const ts = tokens(s);
    if (!ts.length) return [0, s];
    const score = ts.reduce((a, w) => a + Math.log(1 + sents.length / (1 + (df.get(w) || 1))), 0) / Math.sqrt(ts.length);
    return [score, s];
  });
  scored.sort((a, b) => b[0] - a[0]);
  return scored.slice(0, limit).map((x) => x[1]);
}

/* ---------------------------------------------------------------- shaping */
const FORMS = {};
for (const [k, v] of Object.entries(AR_FORMS)) FORMS[parseInt(k, 16)] = v;
const LIGS = {};
for (const [k, v] of Object.entries(AR_LIGATURES)) LIGS[k] = v.cp;

const isArabicLetter = (cp) => (cp >= 0x0621 && cp <= 0x064a) || cp === 0x0671;
const dualJoining = (cp) => {
  const f = FORMS[cp];
  return !!(f && f.n && f.m);
};

/** Shape Arabic into presentation forms, the way a PDF viewer expects. */
export function shape(text) {
  if (!text) return '';
  const chars = Array.from(String(text).replace(BIDI_CTRL, ''));
  const out = [];
  for (let i = 0; i < chars.length; i++) {
    const cp = chars[i].codePointAt(0);
    if (!isArabicLetter(cp)) {
      out.push(chars[i]);
      continue;
    }
    const forms = FORMS[cp];
    const prev = i > 0 ? chars[i - 1].codePointAt(0) : 0;
    const next = i + 1 < chars.length ? chars[i + 1].codePointAt(0) : 0;
    // lam + alef becomes one ligature glyph
    if (cp === 0x0644 && isArabicLetter(next)) {
      const lig = LIGS[`0x644+0x${next.toString(16)}`];
      if (lig) {
        const joinsPrev = isArabicLetter(prev) && dualJoining(prev);
        out.push(String.fromCodePoint(joinsPrev ? lig - 1 : lig));
        i++;
        continue;
      }
    }
    const joinsPrev = isArabicLetter(prev) && dualJoining(prev);
    const joinsNext = isArabicLetter(next) && (dualJoining(cp) || cp === 0x0644);
    let form = forms ? forms.i : cp;
    if (forms) {
      if (joinsPrev && joinsNext && forms.m) form = forms.m;
      else if (joinsPrev && forms.f) form = forms.f;
      else if (joinsNext && forms.n) form = forms.n;
    }
    out.push(String.fromCodePoint(form));
  }
  return out.join('');
}

/* ---------------------------------------------------------------- bidi (RTL base) */
const RTL_CHAR = /[\u0591-\u07FF\uFB1D-\uFDFF\uFE70-\uFEFF]/;
const LTR_CHAR = /[A-Za-z0-9\u00C0-\u024F]/;

/** Visual order for a right-to-left line: reverse runs, keep Latin/digits readable. */
export function bidi(text) {
  if (!text) return '';
  const runs = [];
  let cur = { rtl: null, text: '' };
  for (const ch of Array.from(String(text))) {
    let kind = null;
    if (RTL_CHAR.test(ch)) kind = true;
    else if (LTR_CHAR.test(ch)) kind = false;
    if (kind === null || cur.rtl === null || kind === cur.rtl) {
      if (cur.rtl === null && kind !== null) cur.rtl = kind;
      cur.text += ch;
    } else {
      runs.push(cur);
      cur = { rtl: kind, text: ch };
    }
  }
  runs.push(cur);
  const visual = runs.reverse().map((r) => (r.rtl ? Array.from(r.text).reverse().join('') : r.text));
  return visual.join('');
}

export function shapeLine(text) {
  return bidi(shape(text));
}

export function arNum(n) {
  return String(n).replace(/[0-9]/g, (d) => '٠١٢٣٤٥٦٧٨٩'[+d]);
}
