// Arabic RTL PDF export in the browser (jsPDF + our own shaping/bidi).
// jsPDF's origin is the top-left corner, so every y here grows downwards.
import { shape, arNum } from './arabic.js';

// jsPDF runs its own bidi pass, so we hand it shaped text in logical order.
const shapeLine = (t) => shape(String(t == null ? '' : t).replace(/\[\s*ص\s*(\d+)\s*\]/g, '\u2014 ص $1').replace(/\[|\]/g, ''));

const FONT = 'NoorBody';
const M = 46;
const ACCENT = [30, 122, 99];
const INK = [31, 42, 40];
const MUTED = [91, 107, 103];
const SOFT = [231, 243, 238];
const LINE = [220, 229, 225];

let fontB64 = null;

async function loadFont(doc) {
  if (!fontB64) {
    const res = await fetch('./fonts/DejaVuSans.ttf');
    if (!res.ok) throw new Error('خط الـ PDF مش موجود');
    const buf = await res.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = '';
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    fontB64 = btoa(bin);
  }
  doc.addFileToVFS('DejaVuSans.ttf', fontB64);
  doc.addFont('DejaVuSans.ttf', FONT, 'normal');
  doc.addFont('DejaVuSans.ttf', FONT, 'bold');
}

function makeDoc() {
  const { jsPDF } = window.jspdf;
  return new jsPDF({ unit: 'pt', format: 'a4', compress: true });
}

function wrap(doc, text, size, maxW) {
  doc.setFont(FONT, 'normal');
  doc.setFontSize(size);
  const words = String(text || '').split(/\s+/).filter(Boolean);
  const lines = [];
  let cur = '';
  for (const w of words) {
    const cand = cur ? cur + ' ' + w : w;
    if (doc.getTextWidth(shapeLine(cand)) <= maxW || !cur) cur = cand;
    else {
      lines.push(cur);
      cur = w;
    }
  }
  if (cur) lines.push(cur);
  return lines;
}

class Flow {
  constructor(doc, title, footer) {
    this.doc = doc;
    this.w = doc.internal.pageSize.getWidth();
    this.h = doc.internal.pageSize.getHeight();
    this.title = title;
    this.footer = footer;
    this.page = 1;
    this.y = 56;
    this.chrome();
  }

  chrome() {
    const d = this.doc;
    d.setFillColor(...ACCENT);
    d.rect(0, 0, this.w, 6, 'F');
    d.setFont(FONT, 'normal');
    d.setFontSize(8.5);
    d.setFillColor(...MUTED);
    if (this.title) d.text(shapeLine(this.title), M, 26);
    d.setDrawColor(...LINE);
    d.setLineWidth(0.7);
    d.line(M, this.h - 40, this.w - M, this.h - 40);
    d.setFontSize(8);
    d.text(String(this.page), this.w / 2, this.h - 26, { align: 'center' });
    if (this.footer) d.text(shapeLine(this.footer), this.w - M, this.h - 26, { align: 'right' });
    d.text('Noor', M, this.h - 26);
    this.y = 56;
  }

  newPage() {
    this.doc.addPage();
    this.page += 1;
    this.chrome();
  }

  need(h) {
    if (this.y + h > this.h - 58) this.newPage();
  }

  titleBlock(kicker, heading, meta) {
    this.need(110);
    const d = this.doc;
    const boxH = 92;
    d.setFillColor(...SOFT);
    d.roundedRect(M, this.y, this.w - 2 * M, boxH, 12, 12, 'F');
    d.setFillColor(...ACCENT);
    d.setFontSize(9);
    d.text(shapeLine(kicker), this.w - M - 16, this.y + 24, { align: 'right' });
    d.setFillColor(...INK);
    d.setFontSize(16);
    d.text(shapeLine(heading), this.w - M - 16, this.y + 48, { align: 'right' });
    d.setFontSize(9.5);
    d.setFillColor(...MUTED);
    let yy = this.y + 68;
    for (const line of (meta || []).slice(0, 2)) {
      d.text(shapeLine(line), this.w - M - 16, yy, { align: 'right' });
      yy += 13;
    }
    this.y += boxH + 22;
  }

  h2(text) {
    this.need(40);
    const d = this.doc;
    d.setFillColor(...ACCENT);
    d.roundedRect(this.w - M - 6, this.y, 6, 14, 3, 3, 'F');
    d.setFillColor(...INK);
    d.setFontSize(12.5);
    d.text(shapeLine(text), this.w - M - 16, this.y + 12, { align: 'right' });
    this.y += 28;
  }

  para(text, size = 10.5, color = INK) {
    const lines = wrap(this.doc, text, size, this.w - 2 * M);
    const d = this.doc;
    for (const line of lines) {
      this.need(size * 1.9);
      d.setFont(FONT, 'normal');
      d.setFontSize(size);
      d.setFillColor(...color);
      d.text(shapeLine(line), this.w - M, this.y + size, { align: 'right' });
      this.y += size * 1.9;
    }
    this.y += 4;
  }

  bullets(items, size = 10.3) {
    const d = this.doc;
    for (const it of items) {
      const lines = wrap(d, it, size, this.w - 2 * M - 22);
      if (!lines.length) continue;
      this.need(lines.length * size * 1.8 + 8);
      d.setFillColor(...ACCENT);
      d.circle(this.w - M - 6, this.y + size - 3, 2.1, 'F');
      for (const line of lines) {
        this.need(size * 1.8);
        d.setFont(FONT, 'normal');
        d.setFontSize(size);
        d.setFillColor(...INK);
        d.text(shapeLine(line), this.w - M - 18, this.y + size, { align: 'right' });
        this.y += size * 1.8;
      }
      this.y += 5;
    }
  }

  termRow(term, meaning) {
    const d = this.doc;
    const lines = wrap(d, `${term}: ${meaning}`, 9.8, this.w - 2 * M - 24);
    const h = Math.max(32, lines.length * 17 + 14);
    this.need(h + 6);
    d.setFillColor(246, 250, 248);
    d.setDrawColor(...LINE);
    d.roundedRect(M, this.y, this.w - 2 * M, h, 8, 8, 'FD');
    let yy = this.y + 18;
    for (const line of lines) {
      d.setFont(FONT, 'normal');
      d.setFontSize(9.8);
      d.setFillColor(...INK);
      d.text(shapeLine(line), this.w - M - 12, yy, { align: 'right' });
      yy += 17;
    }
    this.y += h + 6;
  }

  callout(text, label = 'ملاحظة') {
    const d = this.doc;
    const lines = wrap(d, text, 9.8, this.w - 2 * M - 40);
    const h = lines.length * 17 + 30;
    this.need(h + 8);
    d.setFillColor(...SOFT);
    d.roundedRect(M, this.y, this.w - 2 * M, h, 10, 10, 'F');
    d.setFillColor(...ACCENT);
    d.setFontSize(8.5);
    d.text(shapeLine(label), this.w - M - 14, this.y + 16, { align: 'right' });
    let yy = this.y + 34;
    for (const line of lines) {
      d.setFontSize(9.8);
      d.setFillColor(...INK);
      d.text(shapeLine(line), this.w - M - 14, yy, { align: 'right' });
      yy += 17;
    }
    this.y += h + 10;
  }

  rule() {
    this.need(14);
    this.doc.setDrawColor(...LINE);
    this.doc.line(M, this.y, this.w - M, this.y);
    this.y += 16;
  }
}

function today() {
  const d = new Date();
  return `${d.getDate()}-${d.getMonth() + 1}-${d.getFullYear()}`;
}

export async function summaryPdf(data, meta) {
  const doc = makeDoc();
  await loadFont(doc);
  const flow = new Flow(doc, 'نور · ملخص', meta.book);
  flow.titleBlock('ملخص من كتابك', data.title || meta.label,
    [`${meta.book} · ${meta.label}`, `من ص ${meta.from} إلى ص ${meta.to} · ${today()}`]);
  if (data.overview) {
    flow.para(data.overview, 11);
    flow.rule();
  }
  for (const sec of data.sections || []) {
    if (sec.heading) flow.h2(sec.heading);
    if (sec.points && sec.points.length) flow.bullets(sec.points);
    flow.y += 2;
  }
  if (data.terms && data.terms.length) {
    flow.h2('مصطلحات الفصل');
    for (const t of data.terms) flow.termRow(t.term || '', t.meaning || '');
  }
  if (data.exam_focus && data.exam_focus.length) {
    flow.h2('أهم ما يُسأل عنه');
    flow.bullets(data.exam_focus);
  }
  flow.callout(`كل نقطة في هذا الملخص مأخوذة من كتابك مع رقم صفحتها. النطاق: ${meta.label} (من ص ${meta.from} إلى ص ${meta.to}).`,
    'من أين جاء الملخص');
  return doc.output('blob');
}

export async function examPdf(exam, meta) {
  const doc = makeDoc();
  await loadFont(doc);
  const flow = new Flow(doc, 'نور · امتحان', meta.book);
  const qs = exam.questions || [];
  flow.titleBlock('امتحان من كتابك', exam.title || meta.label,
    [`${meta.book} · ${meta.label}`, `من ص ${meta.from} إلى ص ${meta.to} · ${qs.length} سؤال · ${today()}`]);
  qs.forEach((q, i) => {
    flow.h2(`سؤال ${i + 1}`);
    flow.para(q.q, 10.6);
    if (q.options && q.options.length) {
      q.options.forEach((o, j) => flow.para(`${'أبجد'[j] || j + 1}) ${o}`, 10.2));
    }
    flow.y += 6;
  });
  flow.newPage();
  flow.titleBlock('مفتاح الإجابة', 'الإجابات وأماكنها في الكتاب',
    [`${meta.book} · ${meta.label}`, 'كل إجابة مع صفحتها واقتباس يؤكدها']);
  qs.forEach((q, i) => {
    flow.h2(`إجابة ${i + 1} · ص ${q.page}`);
    flow.para(q.answer, 10.6, ACCENT);
    if (q.quote) flow.para(`من الكتاب: «${q.quote}»`, 9.8, MUTED);
    flow.y += 4;
  });
  return doc.output('blob');
}

export function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}
