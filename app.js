// Noor — browser-only study assistant. Everything runs on the device.
import * as pdfjsLib from './vendor/pdf.min.mjs';
import { arNum, normalize, tokens, keySentences, cleanText } from './js/arabic.js';
import { summaryPdf, examPdf, downloadBlob } from './js/pdfexport.js';

pdfjsLib.GlobalWorkerOptions.workerSrc = './vendor/pdf.worker.min.mjs';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

const state = {
  books: [], book: null, busy: false, pickKind: null, provider: 'openai',
  worker: null, reqId: 0, pending: new Map(),
};

/* ------------------------------------------------------------------ helpers */
function toast(text, isErr = false) {
  const el = $('#toast');
  el.textContent = text;
  el.className = 'toast' + (isErr ? ' err' : '');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add('hidden'), isErr ? 5000 : 3000);
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
const cfg = () => {
  try {
    return JSON.parse(localStorage.getItem('noor.cfg') || '{}');
  } catch { return {}; }
};
const hasModel = () => {
  const c = cfg();
  return !!(c.model && (c.provider === 'ollama' || c.key));
};

/* ------------------------------------------------------------------ index worker */
function workerCall(msg, onProgress) {
  const w = state.worker;
  const id = ++state.reqId;
  return new Promise((resolve, reject) => {
    state.pending.set(id, { resolve, reject, onProgress });
    w.postMessage({ ...msg, id });
  });
}
function startWorker() {
  state.worker = new Worker('./js/index-worker.js', { type: 'module' });
  state.worker.onmessage = (e) => {
    const m = e.data;
    if (m.type === 'progress') {
      const p = state.pending.get(m.id);
      if (p && p.onProgress) p.onProgress(m);
      return;
    }
    if (m.type === 'error') {
      const p = state.pending.get(m.id);
      if (p) { state.pending.delete(m.id); p.reject(new Error(m.error)); }
      return;
    }
    const p = state.pending.get(m.id);
    if (!p) return;
    state.pending.delete(m.id);
    p.resolve(m);
  };
}

/* ------------------------------------------------------------------ chapters */
const ORDINALS = {
  'الاول': 1, 'الاولي': 1, 'الثاني': 2, 'الثالث': 3, 'الرابع': 4, 'الخامس': 5, 'السادس': 6,
  'السابع': 7, 'الثامن': 8, 'التاسع': 9, 'العاشر': 10, 'الحادي عشر': 11, 'الثاني عشر': 12,
  'الثالث عشر': 13, 'الرابع عشر': 14, 'الخامس عشر': 15, 'السادس عشر': 16, 'السابع عشر': 17,
  'الثامن عشر': 18, 'التاسع عشر': 19, 'العشرون': 20,
};
const HEAD_RE = /(?:^|\n)\s*(?:ال)?(فصل|باب|جزء|وحده|وحدة|مبحث)\s*[:\-]?\s*(الاول|الاولي|الثاني|الثالث|الرابع|الخامس|السادس|السابع|الثامن|التاسع|العاشر|الحادي عشر|الثاني عشر|الثالث عشر|الرابع عشر|الخامس عشر|السادس عشر|السابع عشر|الثامن عشر|التاسع عشر|العشرون|\d{1,3})/;

function detectChapters(pages) {
  const found = [];
  for (const p of pages) {
    const raw = (p.text || '').slice(0, 600);
    const norm = normalize(raw);
    const m = HEAD_RE.exec(norm);
    if (!m) continue;
    const num = ORDINALS[m[2]] || (m[2].match(/\d+/) ? parseInt(m[2], 10) : null);
    if (!num || num > 60) continue;
    const rawLines = raw.split('\n').map((l) => l.replace(/\s+/g, ' ').trim());
    const li = (norm.slice(0, m.index).match(/\n/g) || []).length;
    let title = rawLines[li] || '';
    if (title.split(' ').length <= 3) {
      const next = rawLines.slice(li + 1).find((l) => l);
      if (next) title = title ? `${title} — ${next.slice(0, 70)}` : next.slice(0, 80);
    }
    found.push({ page: p.n, num, title: title.slice(0, 100) });
  }
  const out = [];
  let last = 0;
  for (const f of found) {
    if (f.num !== last + 1) continue;
    out.push(f);
    last = f.num;
  }
  const ranges = out.map((c, i) => ({
    ord: i + 1,
    title: c.title,
    page_from: c.page,
    page_to: i + 1 < out.length ? out[i + 1].page - 1 : pages[pages.length - 1].n,
  }));
  if (ranges.length) return ranges;
  const lastPage = pages[pages.length - 1].n;
  const step = Math.max(1, Math.round(lastPage / 6));
  const fallback = [];
  for (let i = 1, ord = 1; i <= lastPage; i += step, ord += 1) {
    const end = Math.min(lastPage, i + step - 1);
    fallback.push({ ord, title: `المقطع ${ord}`, page_from: i, page_to: end });
  }
  return fallback;
}

/* ------------------------------------------------------------------ ingest */
let ocrWorker = null;
async function getOcr(onProgress) {
  if (ocrWorker) return ocrWorker;
  ocrWorker = await Tesseract.createWorker('ara', 1, {
    workerPath: './vendor/tesseract-worker.min.js',
    corePath: './vendor/',
    langPath: './vendor/lang',
    logger: (m) => { if (m.status === 'recognizing text' && onProgress) onProgress(m.progress); },
  });
  return ocrWorker;
}

function setProgress(label, pct, hint) {
  $('#ingestBox').classList.remove('hidden');
  $('#ingestLabel').textContent = label;
  $('#ingestPct').textContent = `${arNum(Math.round(pct))}٪`;
  $('#ingestBar').style.width = `${Math.min(100, pct)}%`;
  if (hint) $('#ingestHint').textContent = hint;
}

function itemsToText(items) {
  const lines = new Map();
  for (const it of items) {
    const s = it.str;
    if (!s || !s.trim()) continue;
    const y = Math.round(it.transform[5] / 4) * 4;
    if (!lines.has(y)) lines.set(y, []);
    lines.get(y).push(s);
  }
  return [...lines.entries()]
    .sort((a, b) => b[0] - a[0])
    .map(([, parts]) => parts.join(' ').replace(/\s+/g, ' ').trim())
    .join('\n');
}

async function ingestPdf(file) {
  const buf = await file.arrayBuffer();
  const pdf = await pdfjsLib.getDocument({ data: buf }).promise;
  const total = pdf.numPages;
  const pages = [];
  let ocrCount = 0;
  for (let i = 1; i <= total; i++) {
    const page = await pdf.getPage(i);
    let text = '';
    try {
      const content = await page.getTextContent();
      text = itemsToText(content.items);
    } catch { text = ''; }
    if (normalize(text).replace(/\s/g, '').length < 60) {
      setProgress(`بنقرا الصفحة ${arNum(i)} من ${arNum(total)} بالـ OCR…`, ((i - 1) / total) * 100,
        'الصفحات المصوّرة بتتقري مرة واحدة بس، وبعدها البحث فوري.');
      const viewport = page.getViewport({ scale: 2.1 });
      const canvas = document.createElement('canvas');
      canvas.width = Math.min(2400, Math.floor(viewport.width));
      canvas.height = Math.floor(viewport.height * (canvas.width / viewport.width));
      const ctx = canvas.getContext('2d');
      ctx.fillStyle = '#fff';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      await page.render({ canvasContext: ctx, viewport: page.getViewport({ scale: canvas.width / viewport.width }) }).promise;
      try {
        const w = await getOcr((p) => setProgress(`OCR صفحة ${arNum(i)} من ${arNum(total)}…`, ((i - 1 + p) / total) * 100));
        const res = await w.recognize(canvas);
        text = res.data.text || '';
        ocrCount += 1;
      } catch (e) {
        console.warn('ocr failed', i, e);
      }
      canvas.width = 0;
      canvas.height = 0;
    } else {
      setProgress(`بنقرا الصفحة ${arNum(i)} من ${arNum(total)}…`, ((i - 1) / total) * 100,
        'الكتاب مش بيطلع من جهازك، القراءة كلها هنا.');
    }
    text = cleanText(text);
    if (text) pages.push({ n: i, text });
    page.cleanup();
  }
  return { pages, ocrCount, total };
}

async function ingestImages(files) {
  const pages = [];
  let ocrCount = 0;
  for (let i = 0; i < files.length; i++) {
    setProgress(`بنقرا الصورة ${arNum(i + 1)} من ${arNum(files.length)}…`, (i / files.length) * 100,
      'الصور بتتقري بالـ OCR العربي جوه المتصفح.');
    const bitmap = await createImageBitmap(files[i]);
    const scale = Math.min(2, 2000 / Math.max(bitmap.width, 1));
    const canvas = document.createElement('canvas');
    canvas.width = Math.floor(bitmap.width * Math.max(1, scale));
    canvas.height = Math.floor(bitmap.height * Math.max(1, scale));
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    try {
      const w = await getOcr();
      const res = await w.recognize(canvas);
      const text = cleanText(res.data.text || '');
      if (text) { pages.push({ n: i + 1, text }); ocrCount += 1; }
    } catch (e) {
      console.warn('ocr failed', i, e);
    }
    canvas.width = 0;
    canvas.height = 0;
  }
  return { pages, ocrCount, total: files.length };
}

async function handleFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  if (state.busy) { toast('لحظة، لسه بنجهّز كتاب.'); return; }
  state.busy = true;
  $('#ingestBox').classList.remove('hidden');
  try {
    const isPdf = files.length === 1 && /\.pdf$/i.test(files[0].name);
    const res = isPdf ? await ingestPdf(files[0]) : await ingestImages(files);
    if (!res.pages.length) throw new Error('مفيش نص اتقرأ من الملف ده.');
    setProgress('بنجهّز الفهرس…', 96, 'بنبني فهرس الكتاب عشان البحث يبقى فوري.');
    const book = {
      id: 'b' + Date.now().toString(36),
      name: files.length === 1 ? files[0].name.replace(/\.(pdf|png|jpe?g|webp|tiff?)$/i, '') : `${files.length} صور`,
      pages: res.pages,
      ocrCount: res.ocrCount,
      createdAt: Date.now(),
    };
    book.chapters = detectChapters(res.pages);
    await workerCall({ type: 'index', pages: book.pages.map((p) => ({ n: p.n, text: p.text })) },
      (m) => setProgress('بنجهّز الفهرس…', 96 + (m.done / m.total) * 4));
    state.books.unshift(book);
    setProgress('جاهز.', 100, '');
    setTimeout(() => $('#ingestBox').classList.add('hidden'), 900);
    renderLibrary();
    openBook(book.id);
    toast('الكتاب جاهز، اسأل براحتك.');
  } catch (err) {
    console.error(err);
    setProgress('حصلت مشكلة', 0, String(err.message || err));
    toast(String(err.message || err), true);
  } finally {
    state.busy = false;
  }
}

/* ------------------------------------------------------------------ rendering */
function statusLine(b) {
  return `${arNum(b.pages.length)} صفحة مقروءة` + (b.ocrCount ? ` · ${arNum(b.ocrCount)} بالـ OCR` : '');
}
function renderLibrary() {
  $('#libSub').textContent = state.books.length ? `${arNum(state.books.length)} كتاب` : 'لسه مفيش كتب';
  $('#libGrid').innerHTML = state.books.map((b) => `
    <div class="card" data-id="${b.id}">
      <div style="display:flex;align-items:center;gap:10px">
        <div class="book-thumb">${esc((b.name || '؟').slice(0, 2))}</div>
        <div class="sub">${b.chapters.length ? arNum(b.chapters.length) + ' فصل' : 'جاهز'}</div>
      </div>
      <h3>${esc(b.name)}</h3>
      <div class="sub">${statusLine(b)}</div>
      <div class="bar" style="margin-top:12px"><i style="width:100%"></i></div>
    </div>`).join('') || '<div class="sub" style="grid-column:1/-1">ارفع أول كتاب من فوق.</div>';
  $$('#libGrid .card').forEach((el) => { el.onclick = () => openBook(el.dataset.id); });
}

function openBook(id) {
  const book = state.books.find((b) => b.id === id);
  if (!book) return;
  state.book = book;
  $('#libraryView').classList.add('hidden');
  $('#bookView').classList.remove('hidden');
  $('#bookTitle').textContent = book.name;
  $('#bookSub').textContent = statusLine(book);
  $('#thread').innerHTML = '';
  renderChapters();
  botMessage(`أهلاً 👋 أنا نور. قريت «${book.name}» كله (${statusLine(book)}).\nاسألني عن أي حاجة، أو اطلب مني ملخص فصل أو امتحان — وكل إجابة معاها صفحتها.`);
}

function renderChapters() {
  const box = $('#chapterList');
  const b = state.book;
  box.innerHTML = (b.chapters || []).map((c) => `
    <div class="chapter" data-ord="${c.ord}">
      <span>${esc(c.title || 'فصل ' + arNum(c.ord))}</span><span class="pg">ص ${arNum(c.page_from)}</span>
    </div>`).join('') || '<div class="sub">لا فصول</div>';
  $$('.chapter', box).forEach((el) => {
    el.onclick = () => {
      $$('.chapter', box).forEach((x) => x.classList.remove('active'));
      el.classList.add('active');
      const c = b.chapters.find((x) => String(x.ord) === el.dataset.ord);
      if (c) $('#askInput').value = `لخص ${c.title || 'الفصل رقم ' + arNum(c.ord)}`;
    };
  });
}

function botMessage(html, extra = '') {
  $('#thread').insertAdjacentHTML('beforeend', `<div class="msg bot"><div class="who">ن</div><div class="body">
    <div class="name">نور</div><div class="bubble">${html}</div>${extra}</div></div>`);
  $('#thread').scrollTop = $('#thread').scrollHeight;
}
function userMessage(text) {
  $('#thread').insertAdjacentHTML('beforeend', `<div class="msg user"><div class="who">أنت</div><div class="body">
    <div class="name">أنت</div><div class="bubble">${esc(text)}</div></div></div>`);
  $('#thread').scrollTop = $('#thread').scrollHeight;
}
function typing() {
  $('#thread').insertAdjacentHTML('beforeend', `<div class="msg bot" id="typing"><div class="who">ن</div><div class="body">
    <div class="name">نور</div><div class="bubble"><span class="typing"><i></i><i></i><i></i></span></div></div></div>`);
  $('#thread').scrollTop = $('#thread').scrollHeight;
}
const clearTyping = () => { const el = $('#typing'); if (el) el.remove(); };

function citesHtml(cites) {
  if (!cites || !cites.length) return '';
  return `<div class="cites">${cites.map((c) => `<button class="cite" data-page="${c.page}" data-quote="${esc(c.quote || '')}">ص ${arNum(c.page)}</button>`).join('')}</div>`;
}
function bindCites() {
  $$('#thread .cite').forEach((el) => { el.onclick = () => openPage(+el.dataset.page, el.dataset.quote); });
}

/* ------------------------------------------------------------------ LLM */
async function llmChat(system, user, { json = true, maxTokens = 2200, temperature = 0.25 } = {}) {
  const c = cfg();
  const base = (c.base || (c.provider === 'ollama' ? 'http://localhost:11434/v1' : 'https://api.openai.com/v1')).replace(/\/+$/, '');
  const res = await fetch(`${base}/chat/completions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(c.key ? { Authorization: `Bearer ${c.key}` } : {}) },
    body: JSON.stringify({
      model: c.model,
      messages: [{ role: 'system', content: system }, { role: 'user', content: user }],
      temperature,
      max_tokens: maxTokens,
      ...(json ? { response_format: { type: 'json_object' } } : {}),
    }),
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(`الموديل رفض الطلب (${res.status}): ${t.slice(0, 160)}`);
  }
  const data = await res.json();
  return data.choices?.[0]?.message?.content || '';
}
function parseJson(raw) {
  const txt = String(raw || '').replace(/^```(?:json)?|```$/gm, '').trim();
  for (const [open, close] of [['{', '}'], ['[', ']']]) {
    const start = txt.indexOf(open);
    if (start < 0) continue;
    let depth = 0; let inStr = false; let esc2 = false;
    for (let i = start; i < txt.length; i++) {
      const ch = txt[i];
      if (inStr) {
        if (esc2) esc2 = false;
        else if (ch === '\\') esc2 = true;
        else if (ch === '"') inStr = false;
        continue;
      }
      if (ch === '"') inStr = true;
      else if (ch === open) depth++;
      else if (ch === close) {
        depth--;
        if (!depth) {
          try { return JSON.parse(txt.slice(start, i + 1)); } catch { break; }
        }
      }
    }
  }
  throw new Error('رد الموديل مش JSON مفهوم');
}

/* ------------------------------------------------------------------ ask */
async function searchBook(query, limit = 6) {
  const res = await workerCall({ type: 'search', q: query, limit });
  return res;
}

async function ask(text) {
  userMessage(text);
  typing();
  try {
    const r = await searchBook(text);
    clearTyping();
    if (!r.hits.length) {
      botMessage('مالقيتش في الكتاب حاجة عن السؤال ده. جرّب كلمات تانية أو اسأل عن فصل معين.');
      return;
    }
    const missing = (r.unknown || []).filter((t) => t.length >= 4);
    if (missing.length && !hasModel()) {
      botMessage(`الكتاب لا يذكر «${missing.slice(0, 3).join('»، «')}» — مفيش أي صفحة فيها الكلمة دي.\n\n${await extractiveAnswer(text, r.hits)}`);
      return;
    }
    if (r.coverage < 0.5 && !hasModel()) {
      botMessage('الكتاب لا يذكر هذا. دوّرت في كل صفحاته على كلمات سؤالك وما لقيتش مقطعاً يتكلم عنه.');
      return;
    }
    if (!hasModel()) {
      botMessage(await extractiveAnswer(text, r.hits),
        `<div class="note">الإجابة استخراجية من الكتاب (بدون موديل). فعّل موديلاً من الإعدادات للحصول على شرح مكتوب.</div>${citesHtml(r.hits.slice(0, 4).map((h) => ({ page: h.page, quote: '' })))}`);
      bindCites();
      return;
    }
    // model path
    const context = await buildContext(text, r.hits);
    const allowed = new Set(r.hits.map((h) => h.page));
    const sys = `أنت مساعد دراسة اسمه نور. تجيب بالعربية الفصحى المبسطة اعتماداً على مقاطع من كتاب الطالب فقط.
قواعد: استخدم المقاطع وحدها ولا تضف من معرفتك؛ بعد كل معلومة ضع رقم الصفحة هكذا [ص 12]؛ لا تذكر صفحة غير موجودة في المقاطع؛
إذا لم يكن الجواب موجوداً اكتب أولاً: "الكتاب لا يذكر هذا صراحةً." ثم أقرب ما وجدته.
أخرج JSON فقط: {"answer":"...","found":true,"citations":[{"page":12,"quote":"جملة من الكتاب"}],"followups":["..."]}`;
    const out = parseJson(await llmChat(sys, `مقاطع من الكتاب:\n${context}\n\nسؤال الطالب: ${text}`));
    const cites = (out.citations || []).filter((c) => allowed.has(+c.page)).map((c) => ({ page: +c.page, quote: String(c.quote || '').slice(0, 220) }));
    const followups = (out.followups || []).slice(0, 3);
    botMessage(esc(out.answer || '').replace(/\n/g, '<br>'),
      citesHtml(cites) + (followups.length ? `<div class="followups">${followups.map((f) => `<button data-f="${esc(f)}">${esc(f)}</button>`).join('')}</div>` : ''));
    bindCites();
    $$('#thread .followups button').forEach((b) => { b.onclick = () => { $('#askInput').value = b.dataset.f; send(); }; });
  } catch (err) {
    clearTyping();
    botMessage('حصل خطأ: ' + esc(err.message || err));
  }
}

async function extractiveAnswer(query, hits) {
  const parts = [];
  for (const h of hits.slice(0, 3)) {
    const ex = await workerCall({ type: 'excerpt', text: h.text, q: query });
    const sents = keySentences(ex.text || h.text, 2);
    for (const s of sents) parts.push(`• «${s.slice(0, 220)}» [ص ${h.page}]`);
    if (parts.length >= 4) break;
  }
  return 'أقرب ما ورد في كتابك عن هذا السؤال:\n' + parts.join('\n');
}

async function buildContext(query, hits) {
  const blocks = [];
  let total = 0;
  for (const h of hits.slice(0, 5)) {
    const ex = await workerCall({ type: 'excerpt', text: h.text, q: query });
    const block = `[ص ${h.page}]\n${(ex.text || h.text).slice(0, 1600)}`;
    if (total + block.length > 7000) break;
    blocks.push(block);
    total += block.length;
  }
  return blocks.join('\n\n---\n\n');
}

/* ------------------------------------------------------------------ summary */
function resolveRange(text) {
  const t = normalize(text || '');
  const rng = /(?:من\s*)?(?:صفحه|ص)\s*(\d{1,4})\s*(?:الي|الى|ل|حتي|–|-)\s*(?:صفحه|ص)?\s*(\d{1,4})/.exec(t);
  if (rng) {
    const a = +rng[1]; const b = +rng[2];
    return { from: Math.min(a, b), to: Math.max(a, b), label: `الصفحات ${Math.min(a, b)} إلى ${Math.max(a, b)}` };
  }
  const m = /(?:الفصل|الباب|الوحده|الوحدة|الجزء)\s+(الاولي|الاول|الثاني|الثالث|الرابع|الخامس|السادس|السابع|الثامن|التاسع|العاشر|الحادي عشر|الثاني عشر|الثالث عشر|الرابع عشر|الخامس عشر|السادس عشر|السابع عشر|الثامن عشر|التاسع عشر|العشرون|\d{1,2})/.exec(t);
  if (m) {
    const num = ORDINALS[m[1]] || (m[1].match(/\d+/) ? parseInt(m[1], 10) : null);
    const ch = (state.book.chapters || []).find((c) => c.ord === num) || (state.book.chapters || [])[num - 1];
    if (ch) return { from: ch.page_from, to: ch.page_to, label: ch.title || `الفصل ${arNum(ch.ord)}` };
  }
  return null;
}

async function summarize(text) {
  const range = resolveRange(text);
  if (!range) { showPick('اختر فصلاً للتلخيص', 'summary'); return; }
  userMessage(text);
  typing();
  try {
    const { text: body } = await workerCall({ type: 'range', from: range.from, to: range.to });
    if (!body.trim()) throw new Error('الصفحات دي مفيش فيها نص مقروء.');
    let data;
    let mode = 'extractive';
    if (hasModel()) {
      const sys = `أنت نور. اكتب ملخصاً عربياً منظماً من النص المعطى فقط، وكل نقطة تنتهي بصفحتها [ص 12].
أخرج JSON فقط: {"title":"...","overview":"ثلاث جمل","sections":[{"heading":"...","points":["... [ص 12]"]}],"terms":[{"term":"...","meaning":"... [ص 13]"}],"exam_focus":["... [ص 14]"]}`;
      try {
        data = parseJson(await llmChat(sys, `النطاق: من ص ${range.from} إلى ص ${range.to}\n\n${body.slice(0, 15000)}`, { maxTokens: 2600 }));
        mode = 'llm';
      } catch (e) {
        data = null;
      }
    }
    if (!data) data = extractiveSummary(body, range);
    const blob = await summaryPdf(data, { book: state.book.name, label: range.label, from: range.from, to: range.to });
    const url = URL.createObjectURL(blob);
    clearTyping();
    const secs = (data.sections || []).map((s) => `<div style="margin-top:12px"><b>${esc(s.heading || '')}</b>
      <ul>${(s.points || []).map((p) => `<li>${esc(p)}</li>`).join('')}</ul></div>`).join('');
    botMessage(`<div class="result-card"><h3>${esc(data.title || 'ملخص')}</h3>
      <div class="rng">${esc(range.label)} · من ص ${arNum(range.from)} إلى ص ${arNum(range.to)} ${mode === 'extractive' ? '· ملخص استخراجي' : ''}</div>
      <div>${esc(data.overview || '')}</div>${secs}
      <div style="margin-top:14px"><a class="btn tiny" href="${url}" download="noor-summary.pdf">تحميل الملخص PDF</a></div></div>`);
  } catch (err) {
    clearTyping();
    botMessage('حصل خطأ في الملخص: ' + esc(err.message || err));
  }
}

function extractiveSummary(body, range) {
  const blocks = [];
  const pages = body.split(/\n\n(?=\[ص )/);
  for (let i = 0; i < pages.length; i += 3) {
    const group = pages.slice(i, i + 3);
    const points = [];
    let from = null; let to = null;
    for (const g of group) {
      const m = /^\[ص (\d+)\]/.exec(g);
      const n = m ? +m[1] : null;
      if (n) { from = from ?? n; to = n; }
      for (const s of keySentences(g.replace(/^\[ص \d+\]/, ''), 2)) points.push(`${s.slice(0, 220)} [ص ${n}]`);
    }
    if (points.length) blocks.push({ heading: `الصفحات من ${from} إلى ${to}`, points: points.slice(0, 6) });
  }
  return {
    title: `ملخص من ص ${range.from} إلى ص ${range.to}`,
    overview: `ملخص من أهم جمل النطاق من ص ${range.from} إلى ص ${range.to}. كل نقطة تحتها رقم صفحتها في الكتاب، فتقدر ترجع للأصل مباشرة.`,
    sections: blocks,
    terms: [],
    exam_focus: [],
  };
}

/* ------------------------------------------------------------------ exam */
async function makeExam(text) {
  const range = resolveRange(text);
  if (!range) { showPick('اختر فصلاً للامتحان', 'exam'); return; }
  userMessage(text);
  typing();
  try {
    const { text: body } = await workerCall({ type: 'range', from: range.from, to: range.to });
    if (!body.trim()) throw new Error('الصفحات دي مفيش فيها نص مقروء.');
    let exam = null;
    let mode = 'extractive';
    if (hasModel()) {
      const sys = `أنت نور، تُعدّ أسئلة امتحان من كتاب الطالب. كل سؤال إجابته موجودة نصاً في الصفحات المرفقة.
لكل سؤال: الإجابة ورقم الصفحة واقتباس حرفي قصير.
أخرج JSON فقط: {"title":"...","questions":[{"q":"...","type":"mcq","options":["أ","ب","ج","د"],"answer":"...","page":12,"quote":"..."}]}`;
      try {
        const out = parseJson(await llmChat(sys, `النطاق: من ص ${range.from} إلى ص ${range.to}\nعدد الأسئلة: 10\n\n${body.slice(0, 14000)}`, { maxTokens: 3000 }));
        const qs = (out.questions || []).filter((q) => q && q.q && +q.page >= range.from && +q.page <= range.to);
        if (qs.length) { exam = { title: out.title || range.label, questions: qs }; mode = 'llm'; }
      } catch (e) { exam = null; }
    }
    if (!exam) exam = extractiveExam(body, range);
    const blob = await examPdf(exam, { book: state.book.name, label: range.label, from: range.from, to: range.to });
    const url = URL.createObjectURL(blob);
    clearTyping();
    const items = exam.questions.map((q, i) => `
      <div class="qitem" data-i="${i}">
        <div class="q">${arNum(i + 1)}. ${esc(q.q)}</div>
        ${q.options && q.options.length ? `<div class="opts">${q.options.map((o, j) => `${'أبجد'[j] || j + 1}) ${esc(o)}`).join('<br>')}</div>` : ''}
        <button class="toggle">اعرض الإجابة وموقعها</button>
        <div class="ans"><b>الإجابة:</b> ${esc(q.answer)}<br><b>في الكتاب:</b> ص ${arNum(q.page)}
          ${q.quote ? `<br><span style="color:var(--muted)">«${esc(q.quote)}»</span>` : ''}</div>
      </div>`).join('');
    botMessage(`<div class="result-card"><h3>${esc(exam.title)}</h3>
      <div class="rng">${esc(range.label)} · ${arNum(exam.questions.length)} سؤال ${mode === 'extractive' ? '· أسئلة استخراجية' : ''}</div>
      ${items}
      <div style="margin-top:14px"><a class="btn tiny" href="${url}" download="noor-exam.pdf">تحميل الامتحان PDF</a></div></div>`);
    $$('#thread .qitem .toggle').forEach((btn) => {
      btn.onclick = () => {
        btn.closest('.qitem').classList.toggle('open');
        btn.textContent = btn.closest('.qitem').classList.contains('open') ? 'اخفِ الإجابة' : 'اعرض الإجابة وموقعها';
      };
    });
  } catch (err) {
    clearTyping();
    botMessage('حصل خطأ في الامتحان: ' + esc(err.message || err));
  }
}

function extractiveExam(body, range) {
  const questions = [];
  const pages = body.split(/\n\n(?=\[ص )/);
  for (const g of pages) {
    const m = /^\[ص (\d+)\]/.exec(g);
    const n = m ? +m[1] : null;
    if (!n) continue;
    for (const s of keySentences(g.replace(/^\[ص \d+\]/, ''), 3)) {
      const words = (s.match(/[\u0621-\u064a]{5,}/g) || []).filter((w) => s.split(w).length === 2);
      if (!words.length) continue;
      const target = words.sort((a, b) => b.length - a.length)[0];
      questions.push({
        q: `أكمل من الكتاب: ${s.replace(target, 'ــــــــ')}`,
        options: [], answer: target, page: n, quote: s.slice(0, 220),
      });
      if (questions.length >= 10) break;
    }
    if (questions.length >= 10) break;
  }
  return { title: `امتحان: ${range.label}`, questions };
}

/* ------------------------------------------------------------------ page drawer */
async function openPage(page, quote) {
  $('#drawerTitle').textContent = `صفحة ${arNum(page)}`;
  $('#drawerText').textContent = 'بنحمّل الصفحة…';
  $('#drawer').classList.remove('hidden');
  const res = await workerCall({ type: 'page', n: page });
  let html = esc(res.text || 'لا يوجد نص مقروء في هذه الصفحة.');
  if (quote) {
    const q = quote.trim().slice(0, 50);
    if (q && html.includes(esc(q))) html = html.replace(esc(q), `<mark>${esc(q)}</mark>`);
  }
  $('#drawerText').innerHTML = html;
}

/* ------------------------------------------------------------------ chapter picker */
function showPick(title, kind) {
  state.pickKind = kind;
  $('#pickTitle').textContent = title;
  $('#pickList').innerHTML = (state.book.chapters || []).map((c) => `
    <div class="chapter" data-ord="${c.ord}"><span>${esc(c.title || 'فصل ' + arNum(c.ord))}</span>
      <span class="pg">ص ${arNum(c.page_from)}–${arNum(c.page_to)}</span></div>`).join('');
  $$('#pickList .chapter').forEach((el) => {
    el.onclick = () => {
      $('#pickModal').classList.add('hidden');
      const c = state.book.chapters.find((x) => String(x.ord) === el.dataset.ord);
      if (!c) return;
      const txt = `الفصل ${arNum(c.ord)}`;
      if (state.pickKind === 'summary') summarize(`${txt} (من ص ${c.page_from} إلى ص ${c.page_to})`);
      else makeExam(`${txt} (من ص ${c.page_from} إلى ص ${c.page_to})`);
    };
  });
  $('#pickModal').classList.remove('hidden');
}

/* ------------------------------------------------------------------ composer */
function send() {
  const input = $('#askInput');
  const text = input.value.trim();
  if (!text || state.busy || !state.book) return;
  input.value = '';
  input.style.height = 'auto';
  if (/لخ|ملخص|تلخيص/.test(text)) summarize(text);
  else if (/اسئل|امتحان|اختبار|كويز/.test(text)) makeExam(text);
  else ask(text);
}

/* ------------------------------------------------------------------ wiring */
$('#drop').onclick = () => $('#fileInput').click();
$('#fileInput').onchange = (e) => { handleFiles(e.target.files); e.target.value = ''; };
['dragenter', 'dragover'].forEach((ev) => $('#drop').addEventListener(ev, (e) => { e.preventDefault(); $('#drop').classList.add('over'); }));
['dragleave', 'drop'].forEach((ev) => $('#drop').addEventListener(ev, (e) => { e.preventDefault(); $('#drop').classList.remove('over'); }));
$('#drop').addEventListener('drop', (e) => handleFiles(e.dataTransfer.files));
$('#sendBtn').onclick = send;
$('#askInput').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });
$('#askInput').addEventListener('input', (e) => { e.target.style.height = 'auto'; e.target.style.height = Math.min(e.target.scrollHeight, 140) + 'px'; });
$('#backBtn').onclick = () => { $('#bookView').classList.add('hidden'); $('#libraryView').classList.remove('hidden'); };
$('#drawerClose').onclick = () => $('#drawer').classList.add('hidden');
$('#drawer').onclick = (e) => { if (e.target.id === 'drawer') $('#drawer').classList.add('hidden'); };
$('#pickCancel').onclick = () => $('#pickModal').classList.add('hidden');
$$('#quick button').forEach((b) => { b.onclick = () => { $('#askInput').value = b.dataset.q; send(); }; });
$$('.rail [data-act]').forEach((b) => {
  b.onclick = () => {
    if (b.dataset.act === 'summary') showPick('اختر فصلاً للتلخيص', 'summary');
    else showPick('اختر فصلاً للامتحان', 'exam');
  };
});

/* settings */
function refreshModelChip() {
  const chip = $('#modelChip');
  if (hasModel()) {
    const c = cfg();
    chip.className = 'chip';
    chip.textContent = `الموديل: ${c.model}`;
  } else {
    chip.className = 'chip muted';
    chip.textContent = 'بدون موديل — إجابات من الكتاب';
  }
}
$('#settingsBtn').onclick = () => {
  const c = cfg();
  state.provider = c.provider || 'openai';
  $$('#provSeg button').forEach((b) => b.classList.toggle('on', b.dataset.p === state.provider));
  $('#setBase').value = c.base || '';
  $('#setModel').value = c.model || '';
  $('#setKey').value = '';
  $('#setKey').placeholder = c.key ? 'محفوظ في المتصفح — اكتب غيره للتغيير' : 'sk-… (اختياري)';
  $('#setMsg').textContent = c.model ? `الموديل الحالي: ${c.model}` : 'مفيش موديل — نور هيشتغل من الكتاب مباشرة.';
  $('#settingsModal').classList.remove('hidden');
};
$$('#provSeg button').forEach((b) => {
  b.onclick = () => {
    state.provider = b.dataset.p;
    $$('#provSeg button').forEach((x) => x.classList.toggle('on', x === b));
    if (state.provider === 'ollama') {
      $('#setBase').value = $('#setBase').value || 'http://localhost:11434/v1';
      $('#setModel').placeholder = 'qwen2.5:7b / llama3.1:8b';
    }
  };
});
$('#closeSettings').onclick = () => $('#settingsModal').classList.add('hidden');
$('#saveSettings').onclick = () => {
  const prev = cfg();
  const next = {
    provider: state.provider,
    base: $('#setBase').value.trim(),
    model: $('#setModel').value.trim(),
    key: $('#setKey').value.trim() || prev.key || '',
  };
  localStorage.setItem('noor.cfg', JSON.stringify(next));
  refreshModelChip();
  $('#setMsg').textContent = 'اتحفظ في المتصفح.';
  toast('الإعدادات اتحفظت.');
};
$('#testSettings').onclick = async () => {
  $('#saveSettings').onclick();
  $('#setMsg').textContent = 'بنجرّب الاتصال…';
  try {
    const out = await llmChat('أنت مساعد.', 'اكتب كلمة: جاهز', { json: false, maxTokens: 10, temperature: 0 });
    $('#setMsg').textContent = `الاتصال شغال ✓ (${String(out).slice(0, 30)})`;
  } catch (e) {
    $('#setMsg').textContent = `فشل: ${e.message}`;
  }
};

startWorker();
refreshModelChip();
renderLibrary();
