// Indexes a book and answers lookups. Runs off the main thread so a 300-page
// book never freezes the tab.
import { tokens, sentences, keySentences } from './arabic.js';

let pages = [];
let idf = new Map();
let avgdl = 1;
let ready = false;

function looksLikeReferences(text) {
  const lines = text.split('\n').filter((l) => l.trim());
  if (lines.length < 8) return false;
  const short = lines.filter((l) => l.trim().length < 60).length / lines.length;
  const quotes = ((text.split('«').length - 1) + (text.split('»').length - 1)) / Math.max(1, text.length / 100);
  return short > 0.55 && (quotes > 0.6 || (text.split(':').length - 1) > 14);
}

function build(list, reqId) {
  pages = [];
  const df = new Map();
  let total = 0;
  for (let i = 0; i < list.length; i++) {
    const toks = tokens(list[i].text || '');
    pages.push({ n: list[i].n, text: list[i].text || '', toks, len: toks.length });
    total += toks.length;
    for (const w of new Set(toks)) df.set(w, (df.get(w) || 0) + 1);
    if (i % 40 === 0) self.postMessage({ type: 'progress', id: reqId, done: i, total: list.length });
  }
  const N = pages.length || 1;
  avgdl = total / N || 1;
  idf = new Map();
  for (const [w, d] of df) idf.set(w, Math.log(1 + (N - d + 0.5) / (d + 0.5)));
  ready = true;
}

function bm25(qTokens, limit) {
  const k1 = 1.35;
  const b = 0.72;
  const scores = [];
  for (let i = 0; i < pages.length; i++) {
    const p = pages[i];
    let s = 0;
    for (const w of qTokens) {
      const f = p.toks.filter((t) => t === w).length;
      if (!f) continue;
      const wIdf = idf.get(w) || 0;
      s += wIdf * ((f * (k1 + 1)) / (f + k1 * (1 - b + (b * p.len) / avgdl)));
    }
    if (s > 0) scores.push([s, i]);
  }
  scores.sort((a, b2) => b2[0] - a[0]);
  return scores.slice(0, limit);
}

function search(query, limit = 6, from = null, to = null) {
  if (!ready) return [];
  let q = tokens(query);
  if (!q.length) return [];
  const weights = new Map(q.map((t) => [t, idf.get(t) || 0]));
  const kept = q.filter((t) => (weights.get(t) || 0) >= 1.0);
  if (kept.length) q = kept;
  const qset = new Set(q);
  const rare = new Set(q.filter((t) => (idf.get(t) || 0) >= 3.0));
  const totalIdf = [...qset].reduce((a, t) => a + Math.max(idf.get(t) || 0.6, 0.6), 0) || 1;
  const hits = [];
  for (const [score, i] of bm25(q, Math.max(limit * 10, 60))) {
    const p = pages[i];
    if (from && p.n < from) continue;
    if (to && p.n > to) continue;
    const pt = new Set(p.toks);
    if (rare.size && ![...rare].some((t) => pt.has(t))) continue;
    const cov = [...qset].filter((t) => pt.has(t)).reduce((a, t) => a + (idf.get(t) || 0), 0) / totalIdf;
    let adj = score * (0.85 + 0.25 * cov);
    if (looksLikeReferences(p.text)) adj *= 0.55;
    hits.push({ page: p.n, text: p.text, score: adj, covered: [...qset].filter((t) => pt.has(t)).length });
    if (hits.length >= limit) break;
  }
  return hits;
}

function unknownTerms(query) {
  const out = [];
  for (const t of tokens(query)) {
    if ((idf.get(t) || 0) > 0) continue;
    const variants = [t.slice(1), t.slice(2), t.slice(3)];
    if (variants.some((v) => v.length >= 3 && (idf.get(v) || 0) > 0)) continue;
    if (!out.includes(t)) out.push(t);
  }
  return out;
}

function coverage(query, hits) {
  const q = [...new Set(tokens(query))].filter((t) => (idf.get(t) || 0) > 0);
  if (!q.length) return 1;
  const seen = new Set();
  for (const h of hits.slice(0, 5)) for (const t of tokens(h.text)) seen.add(t);
  const total = q.reduce((a, t) => a + (idf.get(t) || 1), 0) || 1;
  const got = q.filter((t) => seen.has(t)).reduce((a, t) => a + (idf.get(t) || 1), 0);
  return got / total;
}

function bestExcerpt(text, query, budget = 1400) {
  const sents = sentences(text);
  if (!sents.length) return text.slice(0, budget);
  const q = new Set(tokens(query));
  const scored = sents.map((s, i) => [tokens(s).filter((t) => q.has(t)).length, i]);
  scored.sort((a, b) => b[0] - a[0] || a[1] - b[1]);
  const picked = new Set();
  let size = 0;
  for (const [, i] of scored) {
    if (size >= budget) break;
    picked.add(i);
    size += sents[i].length + 1;
  }
  return [...picked].sort((a, b) => a - b).map((i) => sents[i]).join(' ');
}

self.onmessage = (e) => {
  const m = e.data;
  try {
    if (m.type === 'index') {
      build(m.pages, m.id);
      self.postMessage({ type: 'ready', id: m.id, pages: pages.length, terms: idf.size });
    } else if (m.type === 'search') {
      const hits = search(m.q, m.limit || 6, m.from, m.to);
      self.postMessage({
        type: 'hits', id: m.id, query: m.q,
        hits: hits.map((h) => ({ page: h.page, text: h.text, score: h.score })),
        unknown: unknownTerms(m.q),
        coverage: coverage(m.q, hits),
      });
    } else if (m.type === 'range') {
      const out = pages
        .filter((p) => p.n >= m.from && p.n <= m.to && p.text.trim())
        .map((p) => `[ص ${p.n}]\n${p.text}`);
      self.postMessage({ type: 'range', id: m.id, text: out.join('\n\n') });
    } else if (m.type === 'excerpt') {
      self.postMessage({ type: 'excerpt', id: m.id, text: bestExcerpt(m.text, m.q || '') });
    } else if (m.type === 'page') {
      const p = pages.find((x) => x.n === m.n);
      self.postMessage({ type: 'page', id: m.id, n: m.n, text: p ? p.text : '' });
    } else if (m.type === 'keysentences') {
      self.postMessage({ type: 'keysentences', id: m.id, list: keySentences(m.text, m.limit || 3) });
    }
  } catch (err) {
    self.postMessage({ type: 'error', id: m.id, error: String(err && err.message ? err.message : err) });
  }
};
