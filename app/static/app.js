/* Noor — front end. Vanilla JS, Arabic RTL. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

const state = {
  user: null, books: [], book: null, chapters: [], messages: [],
  poll: null, pending: false, mode: 'login', provider: 'openai',
};

async function api(path, opts = {}) {
  const res = await fetch(path, { credentials: 'same-origin', ...opts });
  let data = null;
  try { data = await res.json(); } catch (e) { data = null; }
  if (!res.ok) {
    const msg = (data && (data.detail || data.message)) || `خطأ ${res.status}`;
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
  }
  return data;
}
function toast(text, isErr = false) {
  const el = document.createElement('div');
  el.className = 'toast' + (isErr ? ' err' : '');
  el.textContent = text;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), isErr ? 5200 : 3200);
}
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function arNum(n) { return String(n).replace(/[0-9]/g, d => '٠١٢٣٤٥٦٧٨٩'[+d]); }

/* ------------------------------------------------------------------ auth */
function setMode(mode) {
  state.mode = mode;
  const isReg = mode === 'register';
  $('#authTitle').textContent = isReg ? 'حساب جديد' : 'تسجيل الدخول';
  $('#authSub').textContent = isReg ? 'اسمك وبريدك وكلمة مرور — وتبدأ.' : 'ادخل على حسابك، أو أنشئ حساباً جديداً في ثانية.';
  $('#nameField').style.display = isReg ? 'block' : 'none';
  $('#authBtn').textContent = isReg ? 'إنشاء الحساب' : 'دخول';
  $('#switchText').textContent = isReg ? 'عندك حساب؟' : 'معندكش حساب؟';
  $('#switchBtn').textContent = isReg ? 'سجّل الدخول' : 'أنشئ حساب';
  $('#authErr').classList.add('hidden');
}
$('#switchBtn').onclick = () => setMode(state.mode === 'login' ? 'register' : 'login');

$('#authForm').onsubmit = async (e) => {
  e.preventDefault();
  const body = {
    email: $('#authEmail').value.trim(),
    password: $('#authPass').value,
    name: $('#authName').value.trim() || null,
  };
  $('#authBtn').disabled = true;
  try {
    const path = state.mode === 'register' ? '/api/auth/register' : '/api/auth/login';
    await api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    await boot();
  } catch (err) {
    const box = $('#authErr'); box.textContent = err.message; box.classList.remove('hidden');
  } finally { $('#authBtn').disabled = false; }
};

$('#logoutBtn').onclick = async () => {
  await api('/api/auth/logout', { method: 'POST' });
  location.reload();
};

/* ------------------------------------------------------------------ boot */
async function boot() {
  const me = await api('/api/me');
  if (!me.user) {
    $('#login').classList.remove('hidden');
    $('#app').classList.add('hidden');
    return;
  }
  state.user = me.user;
  $('#login').classList.add('hidden');
  $('#app').classList.remove('hidden');
  if (me.guest) applyGuestMode(me);
  $('#avatar').textContent = (me.user.name || me.user.email || '؟').trim().charAt(0);
  setModelChip(me.model, me.ocr);
  await loadBooks();
}
function applyGuestMode(me) {
  const L = me.limits || {};
  const ttl = L.ttl_hours || 6;
  const bar = $('#guestBar');
  bar.classList.remove('hidden');
  $('#guestBarText').textContent =
    `مساحة مؤقتة: كتبك بتتمسح تلقائياً بعد ${ttl} ساعات، وبحد أقصى ${L.books || 3} كتب و${L.session_mb || 120} ميجا للجلسة. حمّل الملخصات والامتحانات اللي محتاجها قبل ما تقفل.`;
  const hide = (sel) => { const el = $(sel); if (el) el.style.display = 'none'; };
  hide('#logoutBtn');
  hide('#settingsBtn');
  const note = $('#sideNote');
  if (note) note.textContent = 'كتبك خاصة بجلستك هذه، ومحدش غيرك بيشوفها.';
  const small = document.querySelector('#drop .small');
  if (small) small.textContent = `PDF · صور الصفحات (JPG/PNG) · Word — حتى ${L.session_mb || 120} ميجا للجلسة، ${L.pages || 500} صفحة للكتاب`;
}

function setModelChip(model, ocrOk) {
  const chip = $('#ocrChip');
  if (model && model.configured) {
    chip.className = 'chip';
    chip.innerHTML = `<span class="dot"></span> الموديل: ${esc(model.name)}`;
  } else {
    chip.className = 'chip warn';
    chip.innerHTML = `<span class="dot"></span> بدون موديل — إجابات استخراجية`;
  }
  if (ocrOk === false) {
    chip.className = 'chip warn';
    chip.innerHTML = `<span class="dot"></span> قارئ الصور غير مثبّت (Tesseract)`;
  }
}

/* ------------------------------------------------------------------ books */
async function loadBooks() {
  const { books } = await api('/api/books');
  state.books = books;
  renderSidebar();
  renderLibrary();
  const busy = books.some(b => b.status === 'queued' || b.status === 'processing');
  if (busy && !state.poll) state.poll = setInterval(refreshBusy, 2200);
  if (!busy && state.poll) { clearInterval(state.poll); state.poll = null; }
}
async function refreshBusy() {
  const { books } = await api('/api/books');
  state.books = books;
  renderSidebar();
  if (!$('#libraryView').classList.contains('hidden')) renderLibrary();
  if (!books.some(b => b.status === 'queued' || b.status === 'processing')) {
    clearInterval(state.poll); state.poll = null;
  }
}
function statusText(b) {
  if (b.status === 'ready') return `${arNum(b.pages)} صفحة` + (b.ocr_pages ? ` · ${arNum(b.ocr_pages)} مقروءة OCR` : '');
  if (b.status === 'error') return 'تعذّرت القراءة';
  if (b.status === 'queued') return 'في الانتظار…';
  return `بجهّز الكتاب… ${arNum(b.progress)}٪`;
}
function renderSidebar() {
  const list = $('#bookList');
  $('#bookCount').textContent = arNum(state.books.length);
  if (!state.books.length) {
    list.innerHTML = '<div class="empty-note">لسه مفيش كتب. ارفع أول كتاب.</div>';
    return;
  }
  list.innerHTML = state.books.map(b => `
    <button class="book-item ${state.book && state.book.id === b.id ? 'active' : ''}" data-id="${b.id}">
      <div class="book-thumb">${esc((b.title || '؟').slice(0, 2))}</div>
      <div class="meta">
        <div class="name">${esc(b.title)}</div>
        <div class="sub">${esc(statusText(b))}</div>
      </div>
    </button>`).join('');
  $$('.book-item', list).forEach(el => el.onclick = () => openBook(el.dataset.id));
}
function renderLibrary() {
  const grid = $('#libGrid');
  $('#libSub').textContent = state.books.length ? `${arNum(state.books.length)} كتاب` : 'لا يوجد كتب بعد';
  if (!state.books.length) {
    grid.innerHTML = '<div class="empty-note" style="grid-column:1/-1">ارفع أول كتاب من الأعلى وابدأ.</div>';
    return;
  }
  grid.innerHTML = state.books.map(b => {
    const pct = b.status === 'ready' ? 100 : b.progress;
    return `<div class="card" data-id="${b.id}">
      <div class="row">
        <div class="book-thumb" style="width:34px;height:42px">${esc((b.title || '؟').slice(0, 2))}</div>
        <div><div class="sub">${b.status === 'ready' ? 'جاهز للأسئلة' : b.status === 'error' ? 'خطأ' : 'جاري التجهيز'}</div></div>
      </div>
      <h4>${esc(b.title)}</h4>
      <div class="sub">${esc(statusText(b))}</div>
      <div class="bar ${b.status === 'ready' ? '' : 'warm'}"><i style="width:${pct}%"></i></div>
      ${b.error ? `<div class="note" style="margin-top:10px">${esc(b.error)}</div>` : ''}
    </div>`;
  }).join('');
  $$('.card', grid).forEach(el => el.onclick = () => openBook(el.dataset.id));
}

/* ------------------------------------------------------------------ upload */
$('#drop').onclick = () => $('#fileInput').click();
$('#newBookBtn').onclick = () => $('#fileInput').click();
['dragenter', 'dragover'].forEach(ev => $('#drop').addEventListener(ev, e => { e.preventDefault(); $('#drop').classList.add('over'); }));
['dragleave', 'drop'].forEach(ev => $('#drop').addEventListener(ev, e => { e.preventDefault(); $('#drop').classList.remove('over'); }));
$('#drop').addEventListener('drop', e => { if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
$('#fileInput').onchange = e => { if (e.target.files[0]) upload(e.target.files[0]); e.target.value = ''; };

async function upload(file) {
  const fd = new FormData();
  fd.append('file', file);
  toast(`بنرفع «${file.name}»…`);
  try {
    const out = await api('/api/books', { method: 'POST', body: fd });
    await loadBooks();
    toast('الكتاب اترفع، وبدأنا نقرأه.');
    openBook(out.book.id);
  } catch (err) { toast(err.message, true); }
}

/* ------------------------------------------------------------------ book view */
async function openBook(id) {
  const b = await api(`/api/books/${id}`);
  state.book = b; state.chapters = b.chapters || [];
  $('#libraryView').classList.add('hidden');
  $('#bookView').classList.remove('hidden');
  $('#bookTitle').textContent = b.title;
  $('#bookSub').textContent = statusText(b);
  const chip = $('#bookChip');
  chip.className = 'chip' + (b.status === 'ready' ? '' : ' warn');
  chip.innerHTML = `<span class="dot"></span> ${b.status === 'ready' ? 'جاهز' : b.status === 'error' ? 'خطأ' : 'بيتجهز'}`;
  renderChapters();
  const { messages } = await api(`/api/books/${id}/messages`);
  state.messages = messages;
  renderThread();
  renderSidebar();
  if (b.status !== 'ready') watchBook(id);
}
function renderChapters() {
  const box = $('#chapterList');
  if (!state.chapters.length) { box.innerHTML = '<div class="empty-note">لا فصول</div>'; return; }
  box.innerHTML = state.chapters.map(c => `
    <div class="chapter" data-ord="${c.ord}">
      <span>${esc(c.title)}</span><span class="pg">ص ${arNum(c.page_from)}</span>
    </div>`).join('');
  $$('.chapter', box).forEach(el => el.onclick = () => {
    $$('.chapter', box).forEach(x => x.classList.remove('active'));
    el.classList.add('active');
    const c = state.chapters.find(x => String(x.ord) === el.dataset.ord);
    if (c) $('#askInput').value = `لخص ${c.title}`;
  });
}
let watchTimer = null;
function watchBook(id) {
  clearInterval(watchTimer);
  watchTimer = setInterval(async () => {
    const b = await api(`/api/books/${id}`);
    $('#bookSub').textContent = statusText(b);
    if (b.status === 'ready' || b.status === 'error') {
      clearInterval(watchTimer);
      await loadBooks();
      await openBook(id);
    } else { await loadBooks(); }
  }, 2500);
}

$('#backBtn').onclick = () => {
  clearInterval(watchTimer);
  $('#bookView').classList.add('hidden');
  $('#libraryView').classList.remove('hidden');
  state.book = null;
  renderSidebar();
};

/* ------------------------------------------------------------------ thread */
function bubbleFor(role, html, extra = '') {
  const isUser = role === 'user';
  return `<div class="msg ${isUser ? 'user' : 'bot'}">
    <div class="who">${isUser ? 'أنت' : 'ن'}</div>
    <div class="body">
      <div class="name">${isUser ? 'أنت' : 'نور'}</div>
      <div class="bubble">${html}</div>${extra}
    </div></div>`;
}
function citesHtml(cites) {
  if (!cites || !cites.length) return '';
  return `<div class="cites">${cites.map(c =>
    `<button class="cite" data-page="${c.page}" data-quote="${esc(c.quote || '')}">ص ${arNum(c.page)}</button>`).join('')}</div>`;
}
function renderThread() {
  const t = $('#thread');
  if (!state.messages.length) {
    t.innerHTML = `<div class="msg bot"><div class="who">ن</div><div class="body">
      <div class="name">نور</div>
      <div class="bubble">أهلاً 👋 أنا نور. ارفع كتابك أو مذكرتك، وبعد ما أقرأها اسألني أي حاجة:
• «لخص الفصل الأول» — هعملك ملخص PDF
• «هات ١٠ أسئلة امتحان» — أسئلة بإجاباتها ورقم صفحة كل إجابة
• «اشرحلي الفرق بين …» — شرح من الكتاب نفسه</div>
    </div></div>`;
    return;
  }
  t.innerHTML = state.messages.map(m => {
    const c = m.content || {};
    if (m.role === 'user') return bubbleFor('user', esc(c.text || ''));
    return bubbleFor('bot', esc(c.text || '').replace(/\n/g, '<br>'),
      (c.note ? `<div class="note">${esc(c.note)}</div>` : '') + citesHtml(c.cites));
  }).join('');
  bindCites();
  t.scrollTop = t.scrollHeight;
}
function bindCites() {
  $$('.cite').forEach(el => el.onclick = () => openPage(+el.dataset.page, el.dataset.quote));
}
function appendMsg(role, content, cites) {
  const t = $('#thread');
  if (state.messages.length === 0) t.innerHTML = '';
  t.insertAdjacentHTML('beforeend', role === 'user'
    ? bubbleFor('user', esc(content.text || ''))
    : bubbleFor('bot', esc(content.text || '').replace(/\n/g, '<br>'),
        (content.note ? `<div class="note">${esc(content.note)}</div>` : '') + citesHtml(cites)));
  bindCites();
  t.scrollTop = t.scrollHeight;
}
function typingRow() {
  const t = $('#thread');
  t.insertAdjacentHTML('beforeend', `<div class="msg bot" id="typing"><div class="who">ن</div><div class="body">
    <div class="name">نور</div><div class="bubble"><span class="typing"><i></i><i></i><i></i></span></div></div></div>`);
  t.scrollTop = t.scrollHeight;
}
function clearTyping() { const el = $('#typing'); if (el) el.remove(); }

/* ------------------------------------------------------------------ ask */
$('#askInput').addEventListener('input', e => {
  e.target.style.height = 'auto';
  e.target.style.height = Math.min(e.target.scrollHeight, 160) + 'px';
});
$('#askInput').addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
});
$('#sendBtn').onclick = send;
$$('#quick button').forEach(b => b.onclick = () => { $('#askInput').value = b.dataset.q; send(); });

async function send() {
  const input = $('#askInput');
  const text = input.value.trim();
  if (!text || state.pending || !state.book) return;
  if (state.book.status !== 'ready') { toast('الكتاب لسه بيتجهز، لحظة.', true); return; }
  state.pending = true; input.value = ''; input.style.height = 'auto';
  appendMsg('user', { text });
  typingRow();

  const kind = /لخ|ملخص|تلخيص/.test(text) ? 'summary' : /اسئل|امتحان|اختبار|كويز/.test(text) ? 'exam' : 'ask';
  try {
    if (kind === 'ask') {
      const out = await api(`/api/books/${state.book.id}/ask`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ message: text }),
      });
      clearTyping();
      const cites = out.citations || [];
      appendMsg('bot', { text: out.answer, note: out.note }, cites);
      state.messages.push({ role: 'user', content: { text } }, { role: 'assistant', content: out, cites });
    } else if (kind === 'summary') {
      const out = await api(`/api/books/${state.book.id}/summary`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
      });
      clearTyping();
      if (out.need_target) { showPick('اختر فصلاً للتلخيص', 'summary', text); return; }
      appendSummary(out);
    } else {
      const out = await api(`/api/books/${state.book.id}/exam`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
      });
      clearTyping();
      if (out.need_target) { showPick('اختر فصلاً للامتحان', 'exam', text); return; }
      appendExam(out);
    }
  } catch (err) {
    clearTyping();
    appendMsg('bot', { text: 'حصل خطأ: ' + err.message });
  } finally { state.pending = false; }
}

function appendSummary(out) {
  const p = out.preview || {};
  const secs = (p.sections || []).map(s => `
    <div style="margin-top:14px"><b>${esc(s.heading || '')}</b>
      <ul>${(s.points || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>`).join('');
  const html = `<div class="result-card">
      <h4>${esc(p.title || 'ملخص')}</h4>
      <div class="rng">${esc(out.range.label)} · ص ${arNum(out.range.from)}–${arNum(out.range.to)} ${out.mode === 'extractive' ? '· ملخص استخراجي' : ''}</div>
      <div>${esc(p.overview || '')}</div>
      ${secs}
      <div style="margin-top:16px;display:flex;gap:8px;flex-wrap:wrap">
        <a class="btn tiny" href="${out.artifact.url}" target="_blank">تحميل الملخص PDF</a>
        <button class="btn ghost tiny" onclick="openArtifacts()">كل ملفاتي</button>
      </div>
    </div>`;
  $('#thread').insertAdjacentHTML('beforeend', `<div class="msg bot"><div class="who">ن</div><div class="body">
    <div class="name">نور</div>${html}</div></div>`);
  $('#thread').scrollTop = $('#thread').scrollHeight;
}
function appendExam(out) {
  const qs = (out.exam && out.exam.questions) || [];
  const items = qs.map((q, i) => `
    <div class="qitem" data-i="${i}">
      <div class="q">${arNum(i + 1)}. ${esc(q.q)}</div>
      ${q.options && q.options.length ? `<div class="opts">${q.options.map((o, j) => `${'أبجد'[j] || j}) ${esc(o)}`).join('<br>')}</div>` : ''}
      <button class="toggle">اعرض الإجابة وموقعها</button>
      <div class="ans"><b>الإجابة:</b> ${esc(q.answer)}<br><b>في الكتاب:</b> ص ${arNum(q.page)}
        ${q.quote ? `<br><span style="color:var(--muted)">«${esc(q.quote)}»</span>` : ''}</div>
    </div>`).join('');
  const html = `<div class="result-card">
      <h4>${esc((out.exam && out.exam.title) || 'امتحان')}</h4>
      <div class="rng">${esc(out.range.label)} · ${arNum(qs.length)} سؤال ${out.mode === 'extractive' ? '· أسئلة استخراجية' : ''}</div>
      ${items}
      <div style="margin-top:14px;display:flex;gap:8px;flex-wrap:wrap">
        <a class="btn tiny" href="${out.artifact.url}" target="_blank">تحميل الامتحان PDF</a>
      </div>
    </div>`;
  $('#thread').insertAdjacentHTML('beforeend', `<div class="msg bot"><div class="who">ن</div><div class="body">
    <div class="name">نور</div>${html}</div></div>`);
  $$('#thread .qitem .toggle').forEach(btn => btn.onclick = () => {
    btn.closest('.qitem').classList.toggle('open');
    btn.textContent = btn.closest('.qitem').classList.contains('open') ? 'اخفِ الإجابة' : 'اعرض الإجابة وموقعها';
  });
  $('#thread').scrollTop = $('#thread').scrollHeight;
}

/* ------------------------------------------------------------------ rails */
$$('.rail [data-act]').forEach(b => b.onclick = () => {
  const act = b.dataset.act;
  if (act === 'artifacts') return openArtifacts();
  const active = $('#chapterList .chapter.active');
  if (!active) return showPick(act === 'summary' ? 'اختر فصلاً للتلخيص' : 'اختر فصلاً للامتحان', act, '');
  const ord = +active.dataset.ord;
  $('#askInput').value = act === 'summary' ? `لخص ${active.textContent.trim()}` : `هات ١٠ أسئلة امتحان على ${active.textContent.trim()}`;
  sendWithChapter(act, ord);
});

async function sendWithChapter(kind, ord) {
  if (state.pending) return;
  state.pending = true;
  const text = kind === 'summary' ? 'لخص الفصل المحدد' : 'هات ١٠ أسئلة امتحان على الفصل المحدد';
  appendMsg('user', { text: kind === 'summary' ? `لخّص الفصل رقم ${arNum(ord)}` : `امتحان على الفصل رقم ${arNum(ord)}` });
  typingRow();
  try {
    const out = await api(`/api/books/${state.book.id}/${kind}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, chapter: ord }),
    });
    clearTyping();
    if (kind === 'summary') appendSummary(out); else appendExam(out);
  } catch (err) { clearTyping(); appendMsg('bot', { text: 'حصل خطأ: ' + err.message }); }
  finally { state.pending = false; }
}

let pickKind = 'summary', pickText = '';
function showPick(title, kind, text) {
  pickKind = kind; pickText = text;
  $('#pickTitle').textContent = title;
  $('#pickList').innerHTML = state.chapters.map(c =>
    `<div class="chapter" data-ord="${c.ord}"><span>${esc(c.title)}</span><span class="pg">ص ${arNum(c.page_from)}–${arNum(c.page_to)}</span></div>`).join('');
  $$('#pickList .chapter').forEach(el => el.onclick = async () => {
    $('#pickModal').classList.add('hidden');
    await sendWithChapter(pickKind, +el.dataset.ord);
  });
  $('#pickModal').classList.remove('hidden');
}
$('#pickCancel').onclick = () => $('#pickModal').classList.add('hidden');

async function openArtifacts() {
  if (!state.book) return;
  const { artifacts } = await api(`/api/books/${state.book.id}/artifacts`);
  if (!artifacts.length) { toast('لسه مفيش ملفات من الكتاب ده.'); return; }
  const list = artifacts.map(a => `<div class="qitem"><div class="q">${esc(a.title)}</div>
    <div class="rng" style="color:var(--muted);font-size:12.5px">${a.kind === 'summary' ? 'ملخص' : 'امتحان'} · ${a.created_at.slice(0, 16).replace('T', ' ')}</div>
    <a class="btn tiny" style="margin-top:8px" href="${a.url}" target="_blank">تحميل PDF</a></div>`).join('');
  $('#thread').insertAdjacentHTML('beforeend', `<div class="msg bot"><div class="who">ن</div><div class="body">
    <div class="name">نور</div><div class="result-card"><h4>ملفاتك من هذا الكتاب</h4>${list}</div></div></div>`);
  $('#thread').scrollTop = $('#thread').scrollHeight;
}

/* ------------------------------------------------------------------ page drawer */
async function openPage(page, quote) {
  $('#drawerTitle').textContent = `صفحة ${arNum(page)}`;
  $('#drawerText').innerHTML = '<div class="skeleton" style="height:20px;margin-bottom:8px"></div>'.repeat(6);
  $('#drawer').classList.remove('hidden');
  try {
    const out = await api(`/api/books/${state.book.id}/page/${page}`);
    let text = esc(out.text || 'لا يوجد نص مقروء في هذه الصفحة.');
    if (quote) {
      const q = quote.trim().slice(0, 60);
      if (q && text.includes(q)) text = text.replace(q, `<mark>${q}</mark>`);
    }
    $('#drawerText').innerHTML = text || 'لا يوجد نص مقروء في هذه الصفحة.';
  } catch (e) { $('#drawerText').textContent = 'تعذّر تحميل الصفحة.'; }
}
$('#drawerClose').onclick = () => $('#drawer').classList.add('hidden');
$('#drawer').onclick = e => { if (e.target.id === 'drawer') $('#drawer').classList.add('hidden'); };

/* ------------------------------------------------------------------ settings */
$('#settingsBtn').onclick = async () => {
  const s = await api('/api/settings');
  state.provider = s.provider || 'openai';
  $$('#provSeg button').forEach(b => b.classList.toggle('on', b.dataset.p === state.provider));
  $('#setBase').value = s.base_url || '';
  $('#setModel').value = s.model || '';
  $('#setKey').value = '';
  $('#setKey').placeholder = s.has_key ? `محفوظ (${s.key_hint}) — اكتب غيره للتغيير` : 'sk-… (اختياري)';
  $('#setMsg').textContent = s.model ? `الموديل الحالي: ${s.model}` : 'مفيش موديل — نور هيشتغل استخراجياً من الكتاب.';
  $('#settingsModal').classList.remove('hidden');
};
$$('#provSeg button').forEach(b => b.onclick = () => {
  state.provider = b.dataset.p;
  $$('#provSeg button').forEach(x => x.classList.toggle('on', x === b));
  if (state.provider === 'ollama') {
    $('#setBase').value = $('#setBase').value || 'http://localhost:11434/v1';
    $('#setModel').placeholder = 'qwen2.5:7b / llama3.1:8b';
  }
});
$('#closeSettings').onclick = () => $('#settingsModal').classList.add('hidden');
$('#saveSettings').onclick = async () => {
  const body = { provider: state.provider, base_url: $('#setBase').value.trim(), api_key: $('#setKey').value.trim(), model: $('#setModel').value.trim() };
  await api('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  $('#setMsg').textContent = 'تم الحفظ.';
  const me = await api('/api/me');
  setModelChip(me.model, me.ocr);
  toast('الإعدادات اتحفظت.');
};
$('#testSettings').onclick = async () => {
  $('#setMsg').textContent = 'بنجرّب الاتصال…';
  await $('#saveSettings').onclick();
  const out = await api('/api/settings/test', { method: 'POST' });
  $('#setMsg').textContent = out.ok ? `الاتصال شغال ✓ (${out.reply || 'ok'})` : `فشل: ${out.error}`;
};

/* ------------------------------------------------------------------ start */
boot().catch(e => { console.error(e); });
