import { api, offlineHint } from '../api/client.js';
import { escapeHtml } from '../components/LinguisticDatum.js';
import { ICON, langTag } from '../components/ui.js';
import { fmtNumber, inText, relTime, t, tn } from '../i18n/index.js';
import { openReader } from './reader.js';

/**
 * Biblioteca: catálogo real vindo do servidor (a pasta da biblioteca, varrida por `isogloss scan`) e busca
 * no texto dos livros já extraídos. O estado vive no módulo e sobrevive à navegação.
 */

const PAGE = 50;
const HITS = 20;

const state = {
  mode: 'catalog', // catalog | content
  filters: { lang: '', category: '', status: '', q: '' },
  summary: null,
  items: [],
  total: 0,
  facets: { category: {}, status: {} },
  loading: false,
  error: null,
  openId: null,
  details: {},
  sections: {},
  audio: {},
  content: { q: '', material: null, items: [], total: 0, materials: [], terms: [], loading: false, error: null },
  jobs: { scan: null, extract: null },
  ldb: null // Language-DB-V1: as fontes abertas, com licença e atribuição (GET /api/ldb)
};

const STATUS_STYLE = {
  extracted: 'ok',
  ready: 'ok',
  needs_ocr: 'almost',
  pending: '',
  needs_tool: '',
  available: '',
  error: 'miss',
  downloading: 'opacity-70'
};

const ROLE_LABEL = () => ({
  primary: t('main'),
  alternate: t('other format'),
  companion: t('accompanies'),
  track: t('track'),
  part: t('part'),
  page: t('page')
});

const JOB_URL = { scan: '/api/catalog/scan', extract: '/api/content/extract' };

const nf = { format: (x) => fmtNumber(x) };
const pct = (x) => `${fmtNumber(x * 100, { maximumFractionDigits: x < 0.1 ? 1 : 0 })}%`;
const fmtGB = (bytes) => `${fmtNumber(bytes / 1e9, { maximumFractionDigits: 1 })} GB`;
const fmtSize = (bytes) => (bytes >= 1e9 ? fmtGB(bytes) : `${fmtNumber(Math.max(1, Math.round(bytes / 1e6)))} MB`);

let root = null;
const $ = (sel) => root?.querySelector(sel);

/** Abre a biblioteca já filtrada por uma língua (vindo do perfil da língua). */
export function presetLibraryLang(code) {
  if (state.filters.lang === code && state.mode === 'catalog') return;
  state.mode = 'catalog';
  state.filters.lang = code;
  state.items = [];
  state.openId = null;
}

export function mountLibrary(el) {
  root = el;
  root.innerHTML = skeleton();
  bindStatic();
  if (!state.summary) loadSummary();
  else renderHeader();
  if (state.mode === 'catalog') {
    if (!state.items.length) loadItems({ reset: true });
    else renderResults();
  } else if (state.content.q && !state.content.items.length) searchContent({ reset: true });
  else renderContent();
  renderJobs();
  if (state.ldb) renderLdb();
  else loadLdb();
}

async function loadLdb() {
  try {
    state.ldb = await api('/api/ldb');
  } catch {
    return;
  }
  renderLdb();
}

/** Language-DB-V1: a coleção pública, à parte da biblioteca pessoal; cada fonte com a licença. */
function renderLdb() {
  const el = $('#lib-ldb');
  if (!el || !state.ldb) return;
  const sources = state.ldb.sources;
  const total = sources.reduce((n, s) => n + s.items, 0);
  const link = (url, label) =>
    `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="link">${escapeHtml(label)}</a>`;
  const rows = sources
    .map((s) => {
      const host = s.homepage.replace(/^https?:\/\//, '');
      const mats = s.materials
        .map(
          (m) =>
            `<li><button data-read="${m.id}" class="link text-left">${escapeHtml(m.title)}</button></li>`
        )
        .join('');
      const state_ = s.built_at
        ? `${tn('{n} entry', '{n} entries', s.items)} · ${t('built {when}', { when: relTime(s.built_at) })}`
        : t('Not built yet: on the server, run {cmd}.', { cmd: `<code class="font-mono">isogloss ldb fetch ${s.id}</code> · <code class="font-mono">isogloss ldb build ${s.id}</code>` });
      return `<li class="py-3 border-t border-rule flex flex-col gap-1">
        <div class="flex justify-between items-baseline gap-3"><p class="small font-medium">${escapeHtml(s.name)} <span class="ref">${escapeHtml(s.version)}</span></p><span class="ref">${link(s.license_url, s.license)}</span></div>
        <p class="ref">${link(s.homepage, host)}</p>
        <p class="small muted">${escapeHtml(s.attribution)}</p>
        <p class="small muted">${state_}</p>
        ${mats ? `<ul class="small flex flex-col gap-0.5 mt-1">${mats}</ul>` : ''}
      </li>`;
    })
    .join('');
  const licences = [...new Set(sources.map((s) => s.license))];
  el.innerHTML = `
    <div class="card p-5 flex flex-col gap-3">
      <h2 class="h2 flex items-center gap-2"><span class="inline-flex text-ink2" aria-hidden="true">${ICON.db}</span>${escapeHtml(state.ldb.collection)}</h2>
      <p class="small ink2">${t('A public collection built only from openly licensed sources, kept apart from your personal library. Every example taken from it cites the item, its author and its license.')}</p>
      ${licences.length ? `<div class="flex flex-wrap gap-1.5">${licences.map((l) => `<span class="tag">${escapeHtml(l)}</span>`).join('')}</div>` : ''}
      ${total ? `<p class="ref">${tn('{n} entry', '{n} entries', total)}</p>` : ''}
      <ul class="flex flex-col">${rows}</ul>
    </div>`;
}

function skeleton() {
  const tab = (mode, label) =>
    `<button data-mode="${mode}" class="pb-2 -mb-px border-b-2 ${
      state.mode === mode ? 'border-[var(--accent)] text-ink' : 'border-transparent text-ink3 hover:text-ink'
    }">${label}</button>`;
  const content = state.mode === 'content';
  return `
    <div id="library-view" class="flex flex-wrap gap-x-14 gap-y-10 items-start">
     <div class="flex-[999_1_640px] min-w-0 flex flex-col gap-6">
      <section class="space-y-3">
        <div class="flex flex-wrap items-end justify-between gap-3">
          <div class="flex flex-col gap-2">
            <h1 class="h1 xl">${t('Library')}</h1>
            <p class="ink2 prose-w">${t('Every example in Isogloss points back to one of these sources. Your own books stay on this machine; the open collection is shared, with its licences.')}</p>
          </div>
          <button id="lib-scan" class="btn sm">${t('Update catalog')}</button>
        </div>
        <p id="lib-summary" class="small ink2">${t('Loading catalog…')}</p>
        <p id="lib-job-status" class="text-xs font-mono text-[var(--accent)] hidden"></p>
        <nav class="flex gap-5 text-sm border-b border-rule">
          ${tab('catalog', t('Catalog'))}${tab('content', t('Search the books'))}
        </nav>
      </section>

      <section class="space-y-3">
        <div class="flex flex-col sm:flex-row gap-3">
          <label class="sr-only" for="lib-lang">${t('Language')}</label>
          <select id="lib-lang" class="field sm sm:w-64">
            <option value="">${t('All languages')}</option>
          </select>
          <label class="sr-only" for="lib-q">${t('Search')}</label>
          <input id="lib-q" type="search" dir="auto" value="${escapeHtml(content ? state.content.q : state.filters.q)}"
            placeholder="${escapeHtml(content ? t('Search the text of the books — e.g. {examples}', { examples: 'كتب, broken plural, kremfløte' }) : t('Search by title, collection or author'))}"
            class="field sm flex-1" />
        </div>
        <div id="lib-pilot" class="flex flex-wrap items-center gap-2"></div>
        ${
          content
            ? `<div id="lib-extract-line" class="small muted"></div>`
            : `<div id="lib-facet-category" class="flex flex-wrap items-center gap-2"></div>
               <div id="lib-facet-status" class="flex flex-wrap items-center gap-2"></div>`
        }
      </section>

      <section id="lib-results" aria-live="polite"></section>
     </div>
     <aside id="lib-ldb" class="flex-[1_1_300px] min-w-0" aria-label="Language-DB-V1"></aside>
    </div>
  `;
}

function bindStatic() {
  $('#lib-lang').addEventListener('change', (e) => setFilter('lang', e.target.value));
  let timer;
  $('#lib-q').addEventListener('input', (e) => {
    clearTimeout(timer);
    const value = e.target.value.trim();
    timer = setTimeout(() => (state.mode === 'content' ? setContentQuery(value) : setFilter('q', value)), 300);
  });
  $('#lib-scan').addEventListener('click', () => startJob('scan'));
  $('#library-view').addEventListener('click', onClick);
}

function onClick(e) {
  const cancel = e.target.closest('[data-cancel-job]');
  if (cancel) {
    cancel.disabled = true;
    return api(`/api/jobs/${cancel.dataset.cancelJob}/cancel`, { method: 'POST', body: {} }).catch(() => null);
  }
  const tab = e.target.closest('[data-mode]');
  if (tab) return setMode(tab.dataset.mode);
  const chip = e.target.closest('[data-facet]');
  if (chip) return setFilter(chip.dataset.facet, chip.dataset.value);
  const pilot = e.target.closest('[data-pilot]');
  if (pilot) return setFilter('lang', pilot.dataset.pilot);
  const read = e.target.closest('[data-read]');
  if (read) {
    return openReader({
      materialId: Number(read.dataset.read),
      page: Number(read.dataset.page || 1),
      terms: state.mode === 'content' ? state.content.terms : [],
      onChange: refreshAfterChange
    });
  }
  const extract = e.target.closest('[data-extract]');
  if (extract) return startJob('extract', { material_ids: [Number(extract.dataset.extract)] });
  if (e.target.closest('#lib-extract-lang')) return startJob('extract', { langs: extractLangs() });
  const book = e.target.closest('[data-hitbook]');
  if (book) {
    const id = Number(book.dataset.hitbook) || null;
    state.content.material = state.content.material === id ? null : id;
    return searchContent({ reset: true });
  }
  if (e.target.closest('#lib-more')) return loadItems({ reset: false });
  if (e.target.closest('#lib-cmore')) return searchContent({ reset: false });
  const row = e.target.closest('[data-material]');
  if (row) return toggleDetail(Number(row.dataset.material));
}

function setMode(mode) {
  if (state.mode === mode) return;
  state.mode = mode;
  mountLibrary(root);
}

function setFilter(key, value) {
  if (state.filters[key] === value) return;
  state.filters[key] = value;
  state.openId = null;
  if (key === 'lang') {
    // tipo e estado dependem da língua; zera para não cair numa lista vazia
    state.filters.category = '';
    state.filters.status = '';
    state.content.material = null;
    $('#lib-lang').value = value;
  }
  renderHeader();
  if (state.mode === 'content') {
    if (key === 'lang') searchContent({ reset: true });
  } else loadItems({ reset: true });
}

function setContentQuery(q) {
  if (state.content.q === q) return;
  state.content.q = q;
  state.content.material = null;
  searchContent({ reset: true });
}

function extractLangs() {
  if (state.filters.lang) return [state.filters.lang];
  return (state.summary?.languages || []).filter((l) => l.pilot).map((l) => l.code);
}

// ------------------------------------------------------------------ dados

async function loadSummary() {
  try {
    state.summary = await api('/api/catalog/summary');
    state.error = null;
  } catch (err) {
    state.error = err;
  }
  renderHeader();
  if (state.mode === 'catalog') renderResults();
  else renderContent();
}

let requestSeq = 0;
async function loadItems({ reset }) {
  const seq = ++requestSeq;
  state.loading = true;
  if (reset) state.items = [];
  renderResults();
  try {
    const data = await api('/api/catalog/materials', {
      params: { ...state.filters, limit: PAGE, offset: reset ? 0 : state.items.length }
    });
    if (seq !== requestSeq) return; // resposta de um filtro antigo
    state.items = reset ? data.items : [...state.items, ...data.items];
    state.total = data.total;
    state.facets = data.facets;
    state.error = null;
  } catch (err) {
    if (seq !== requestSeq) return;
    state.error = err;
  }
  state.loading = false;
  renderHeader();
  renderResults();
}

let contentSeq = 0;
async function searchContent({ reset }) {
  const c = state.content;
  const seq = ++contentSeq;
  if (!c.q) {
    Object.assign(c, { items: [], total: 0, materials: [], terms: [], error: null, loading: false });
    return renderContent();
  }
  c.loading = true;
  if (reset) c.items = [];
  renderContent();
  try {
    const data = await api('/api/content/search', {
      params: {
        q: c.q,
        lang: state.filters.lang,
        material_id: c.material,
        limit: HITS,
        offset: reset ? 0 : c.items.length
      }
    });
    if (seq !== contentSeq) return;
    c.items = reset ? data.items : [...c.items, ...data.items];
    c.total = data.total;
    if (!c.material) c.materials = data.materials;
    c.terms = data.terms;
    c.error = data.error || null;
  } catch (err) {
    if (seq !== contentSeq) return;
    c.error = err.message;
  }
  c.loading = false;
  renderContent();
}

async function toggleDetail(id) {
  state.openId = state.openId === id ? null : id;
  renderResults();
  if (state.openId && !state.details[id]) await loadDetail(id);
}

async function loadDetail(id) {
  try {
    const d = await api(`/api/catalog/materials/${id}`);
    state.details[id] = d;
    if (d.sections_count) state.sections[id] = await api(`/api/catalog/materials/${id}/sections`);
    if (d.has_audio) state.audio[id] = await api(`/api/catalog/materials/${id}/audio`, { timeout: 60000 }).catch(() => null);
  } catch (err) {
    state.details[id] = { error: err.message };
  }
  renderResults();
}

/** Depois de OCR ou extração: recarrega números e o detalhe aberto. */
async function refreshAfterChange() {
  state.details = {};
  state.sections = {};
  await loadSummary();
  if (state.mode === 'catalog') {
    loadItems({ reset: true });
    if (state.openId) loadDetail(state.openId);
  } else searchContent({ reset: true });
}

async function startJob(name, body) {
  try {
    state.jobs[name] = await api(JOB_URL[name], { method: 'POST', body });
  } catch (err) {
    state.jobs[name] = { running: false, error: err.message };
  }
  pollJob(name);
}

async function pollJob(name) {
  renderJobs();
  if (!state.jobs[name]?.running) return;
  setTimeout(async () => {
    try {
      state.jobs[name] = await api(JOB_URL[name]);
    } catch (err) {
      state.jobs[name] = { running: false, error: err.message };
    }
    if (!state.jobs[name].running && !state.jobs[name].error) await refreshAfterChange();
    pollJob(name);
  }, 1200);
}

// ------------------------------------------------------------------ render

function labels() {
  return state.summary?.labels || { categories: {}, statuses: {}, kinds: {} };
}

function renderJobs() {
  const el = $('#lib-job-status');
  if (!el) return;
  const { scan, extract } = state.jobs;
  const running = scan?.running || extract?.running;
  const btn = $('#lib-scan');
  btn.disabled = !!running;
  btn.textContent = scan?.running ? t('Scanning…') : t('Update catalog');
  root.querySelectorAll('[data-extract], #lib-extract-lang').forEach((b) => (b.disabled = !!running));

  const job = [scan, extract].find((j) => j?.running) || extract || scan;
  if (!job) return el.classList.add('hidden');
  el.classList.remove('hidden');
  const stage = {
    list: t('Listing files'),
    probe: t('Checking downloads'),
    analyze: t('Analyzing PDFs'),
    extract: t('Extracting text')
  }[job.stage] || t('Preparing');
  const count = job.total ? ` ${nf.format(job.done)}/${nf.format(job.total)}` : '';
  const cancel = job.id ? ` <button data-cancel-job="${job.id}" class="underline decoration-dotted hover:text-ink">${t('cancel')}</button>` : '';
  if (job.queued) el.innerHTML = `${escapeHtml(job.waiting_for ? t('Queued, after {task}…', { task: job.waiting_for }) : t('Queued…'))}${cancel}`;
  else if (job.running) el.innerHTML = `${escapeHtml(`${stage}…${count}`)}${cancel}`;
  else if (job.status === 'cancelled' || job.status === 'interrupted') el.textContent = job.error;
  else if (job.error) el.textContent = t('Failed: {error}', { error: job.error });
  else if (job === scan && scan.result)
    el.textContent = t('Scan finished: {probed} new or changed files, {analyzed} PDFs analyzed.', {
      probed: nf.format(scan.result.probed),
      analyzed: nf.format(scan.result.analyzed)
    });
  else if (job === extract && extract.result)
    el.textContent = extract.result.materials
      ? `${t('Extraction finished: {materials} items, {pages} pages', { materials: nf.format(extract.result.materials), pages: nf.format(extract.result.pages) })}${extract.result.errors ? t(', {n} with errors', { n: extract.result.errors }) : ''}.`
      : t('Nothing new to extract.');
}

function renderHeader() {
  const s = state.summary;
  const summaryEl = $('#lib-summary');
  if (!summaryEl) return;
  if (!s) {
    summaryEl.innerHTML = state.error?.offline
      ? `${t('The Isogloss server is not running.')} ${offlineHint()}`
      : t('Loading catalog…');
    return;
  }
  const tot = s.totals;
  const langs = s.languages.filter((l) => l.code).length;
  summaryEl.innerHTML = `
    ${t('{materials} items in {langs} languages', { materials: nf.format(tot.materials), langs })} ·
    ${tot.bytes_complete < tot.bytes_total ? `${t('{done} of {total} downloaded', { done: fmtGB(tot.bytes_complete), total: fmtGB(tot.bytes_total) })} ·` : ''}
    ${t('{pages} searchable pages', { pages: nf.format(tot.text_pages || 0) })}
    ${s.last_scan?.finished_at ? `· ${t('catalog updated {when}', { when: relTime(s.last_scan.finished_at) })}` : ''}
  `;

  const select = $('#lib-lang');
  if (select.options.length <= 1) {
    select.insertAdjacentHTML(
      'beforeend',
      s.languages
        .map(
          (l) =>
            `<option value="${escapeHtml(l.code || '')}">${escapeHtml(l.name)}${l.pilot ? t(' · pilot') : ''} (${nf.format(l.downloaded)}/${nf.format(l.total)})</option>`
        )
        .join('')
    );
  }
  select.value = state.filters.lang;

  const pilots = s.languages.filter((l) => l.pilot);
  $('#lib-pilot').innerHTML = pilots.length
    ? `<span class="w-16 eyebrow">${t('Pilot:')}</span>` +
      pilots
        .map(
          (l) => `<button type="button" data-pilot="${escapeHtml(l.code)}" aria-pressed="${state.filters.lang === l.code}" class="btn xs ${
            state.filters.lang === l.code ? '!border-[var(--accent)] !bg-[var(--accent-soft)]' : ''
          }"><span lang="${escapeHtml(langTag(l.code))}" class="tl !text-[15px] !leading-none" ${l.dir === 'rtl' ? 'dir="rtl"' : ''}>${escapeHtml(l.endonym || '')}</span> ${escapeHtml(l.name)}</button>`
        )
        .join('')
    : '';

  if (state.mode === 'catalog') {
    $('#lib-facet-category').innerHTML = facetRow('category', t('Type'), labels().categories);
    $('#lib-facet-status').innerHTML = facetRow('status', t('Status'), labels().statuses);
  } else renderExtractLine();
}

function renderExtractLine() {
  const el = $('#lib-extract-line');
  const s = state.summary;
  if (!el || !s) return;
  const scope = state.filters.lang
    ? s.languages.filter((l) => l.code === state.filters.lang)
    : s.languages.filter((l) => l.pilot);
  const sum = (key) => scope.reduce((n, l) => n + (l.statuses[key] || 0), 0);
  const pages = scope.reduce((n, l) => n + (l.text_pages || 0), 0);
  const where = state.filters.lang ? '' : t(' (pilot languages)');
  const pending = sum('ready');
  el.innerHTML = `
    ${t('{n} searchable books{where} · {pages} pages', { n: nf.format(sum('extracted')), where, pages: nf.format(pages) })}
    ${pending ? ` · ${t('{n} with text awaiting extraction', { n: nf.format(pending) })} <button id="lib-extract-lang" class="ml-1 px-2 py-0.5 rounded border border-[var(--accent)] text-[var(--accent)] hover:bg-[var(--accent-soft)]">${t('Extract now')}</button>` : ''}
    ${sum('needs_ocr') ? ` · ${t('{n} scanned (page-by-page transcription in the reader)', { n: nf.format(sum('needs_ocr')) })}` : ''}
  `;
  renderJobs();
}

function facetRow(facet, title, names) {
  const counts = state.facets[facet] || {};
  const order = Object.keys(names).filter((k) => counts[k]);
  const current = state.filters[facet];
  const chip = (value, label, n) => {
    const active = current === value;
    return `<button type="button" data-facet="${facet}" data-value="${escapeHtml(value)}" aria-pressed="${active}">${escapeHtml(label)}${
        n !== undefined ? `<span class="ml-1.5 opacity-70">${nf.format(n)}</span>` : ''
      }</button>`;
  };
  return `<span class="w-16 eyebrow">${title}</span>
    <div class="seg sm" role="group" aria-label="${escapeHtml(title)}">${chip('', t('All'))}${order.map((k) => chip(k, names[k], counts[k])).join('')}</div>`;
}

function metaLine(m) {
  const L = labels();
  const parts = [escapeHtml(m.collection)];
  if (m.variety) parts.push(escapeHtml(m.variety));
  parts.push(escapeHtml(L.categories[m.category] || m.category));
  parts.push(escapeHtml(m.format.toUpperCase()));
  if (m.pages) parts.push(`${nf.format(m.pages)} p.`);
  else if (m.file_count > 1 && m.kind !== 'document') parts.push(tn('{n} file', '{n} files', m.file_count));
  if (m.toc_entries) parts.push(t('with table of contents'));
  if (m.has_audio && m.kind === 'document') parts.push(t('with audio'));
  if (m.meta_language && m.meta_language.code !== m.lang) {
    parts.push(t('in {language}', { language: `${escapeHtml(inText(m.meta_language.name))}${m.meta_lang_source === 'heuristic' ? '?' : ''}` }));
  }
  if (!state.filters.lang && m.language) parts.unshift(`<strong class="font-medium text-ink">${escapeHtml(m.language.name)}</strong>`);
  return parts.join(' · ');
}

function statusBadge(m) {
  const label = labels().statuses[m.status] || m.status;
  const extra = m.status === 'downloading' && m.download === 'partial' ? t(' (partial)') : '';
  return `<span class="tag shrink-0 ${STATUS_STYLE[m.status] || ''}">${escapeHtml(label + extra)}</span>`;
}

function coverageNote(d) {
  if (d.script_coverage === null || d.script_coverage === undefined || !d.language) return '';
  const name = escapeHtml(inText(d.language.name));
  if (d.script_coverage < 0.005)
    return t('{language} script missing from the extracted text — the examples are images or in a font without a mapping; use “{action}” in the reader.', {
      language: name,
      action: t('Transcribe with local AI')
    });
  return t('{language} script: {pct} of the extracted letters.', { language: name, pct: pct(d.script_coverage) });
}

const actionBtn =
  'px-2.5 py-1 rounded-md border border-rule hover:bg-[var(--accent-soft)] disabled:opacity-40';

function detailBlock(m) {
  const d = state.details[m.id];
  if (!d) return `<div class="pl-1 pt-2 small muted">${t('Loading…')}</div>`;
  if (d.error) return `<div class="pl-1 pt-2 text-xs text-[var(--miss)]">${escapeHtml(d.error)}</div>`;
  const files = d.files
    .map(
      (f) => `<li class="flex justify-between gap-3">
        <span class="font-mono break-all">${escapeHtml(f.name)}</span>
        <span class="shrink-0 text-ink3">${escapeHtml(ROLE_LABEL()[f.role] || f.role)} · ${fmtSize(f.size)} · ${f.download === 'complete' ? t('ok') : f.download === 'partial' ? t('partial') : t('empty')}</span>
      </li>`
    )
    .join('');
  const facts = [
    d.doc_title && t('Internal title: {title}', { title: escapeHtml(d.doc_title) }),
    d.doc_author && t('Author: {author}', { author: escapeHtml(d.doc_author) }),
    d.text_layer && t('Text layer: {value}', { value: { text: t('yes'), mixed: t('partial'), scan: t('no (scanned)') }[d.text_layer] }),
    d.text_pages && t('{n} of {total} pages with text', { n: nf.format(d.text_pages), total: nf.format(d.pages || 0) }),
    d.ocr_pages && t('{n} transcribed by OCR', { n: nf.format(d.ocr_pages) }),
    d.analysis_error && t('Error: {error}', { error: escapeHtml(d.analysis_error) }),
    d.extract_error && t('Extraction error: {error}', { error: escapeHtml(d.extract_error) })
  ].filter(Boolean);
  const dups = d.duplicates.filter((x) => x.id !== d.id);

  const readable =
    d.kind === 'document' && (d.format === 'ldb' || (['pdf', 'epub'].includes(d.format) && d.download === 'complete'));
  const canExtract = readable && ['ready', 'needs_ocr'].includes(d.status) && !d.extracted_at;
  const actions = readable
    ? `<div class="flex flex-wrap gap-2">
        <button data-read="${d.id}" class="${actionBtn} border-[var(--accent)] text-[var(--accent)]">${t('Read')}</button>
        ${canExtract ? `<button data-extract="${d.id}" class="${actionBtn}">${d.status === 'needs_ocr' ? t('Extract table of contents and labels') : t('Extract text')}</button>` : ''}
      </div>`
    : '';

  const secs = state.sections[d.id] || [];
  const toc = secs.length
    ? `<details class="group" ${secs.length <= 12 ? 'open' : ''}>
        <summary class="cursor-pointer text-ink3">${t('Table of contents ({n} entries)', { n: nf.format(secs.length) })}</summary>
        <ul class="mt-1 space-y-0.5 max-h-72 overflow-y-auto">${secs
          .map(
            (s) => `<li style="padding-left:${(s.level - 1) * 0.9}rem">${
              s.page_start
                ? `<button data-read="${d.id}" data-page="${s.page_start}" dir="auto" class="text-left hover:text-[var(--accent)]">${escapeHtml(s.title)} <span class="text-ink3">p. ${s.page_start}</span></button>`
                : `<span dir="auto">${escapeHtml(s.title)}</span>`
            }</li>`
          )
          .join('')}</ul>
      </details>`
    : '';

  const note = coverageNote(d);
  const au = state.audio[d.id];
  const tracks = au?.tracks?.length
    ? `<details class="group" ${au.tracks.length <= 12 ? 'open' : ''}>
        <summary class="cursor-pointer text-ink3">${t('Audio tracks ({n})', { n: nf.format(au.tracks.length) })}</summary>
        <ul class="mt-1 space-y-0.5 max-h-72 overflow-y-auto">${au.tracks
          .map(
            (trk) => `<li><button data-track="${trk.id}" data-track-title="${escapeHtml(trk.title)}" data-track-meta="${escapeHtml(d.title)}"
              class="w-full text-left flex justify-between gap-3 px-1 rounded hover:bg-[var(--accent-soft)]">
              <span dir="auto" class="truncate">▶ ${escapeHtml(trk.title)}</span>
              <span class="shrink-0 text-ink3">${[trk.disc ? `CD ${trk.disc}` : '', trk.lesson != null ? t('lesson {n}', { n: trk.lesson }) : ''].filter(Boolean).join(' · ')}</span>
            </button></li>`
          )
          .join('')}</ul>
      </details>`
    : au?.errors?.length
      ? `<p class="text-[var(--almost)]">${t('Audio: {error}', { error: escapeHtml(au.errors[0]) })}</p>`
      : '';
  return `
    <div class="panel mt-3 p-3 space-y-2 text-xs">
      ${actions}
      <p class="font-mono text-ink3 break-all">${escapeHtml(d.rel_dir || t('(root)'))}</p>
      ${facts.length ? `<p>${facts.join(' · ')}</p>` : ''}
      ${note ? `<p class="${d.script_coverage < 0.005 ? 'text-[var(--almost)]' : 'text-ink3'}">${note}</p>` : ''}
      ${toc}
      ${tracks}
      <ul class="space-y-1">${files}</ul>
      ${dups.length ? `<p class="text-ink3">${t('Same file in: {list}', { list: dups.map((x) => escapeHtml(x.collection)).join(', ') })}</p>` : ''}
    </div>`;
}

function errorBox(err) {
  return `<div class="card p-5 text-sm space-y-1">
    <p class="font-medium">${escapeHtml(err.message || err)}</p>
    ${err.offline ? `<p class="text-ink3">${offlineHint()}</p>` : ''}
  </div>`;
}

function renderResults() {
  const el = $('#lib-results');
  if (!el || state.mode !== 'catalog') return;
  if (state.error && !state.items.length) return (el.innerHTML = errorBox(state.error));
  if (!state.items.length) {
    el.innerHTML = `<p class="small ink2">${state.loading ? t('Loading…') : t('No items with these filters.')}</p>`;
    return;
  }
  const rows = state.items
    .map(
      (m) => `
      <li class="py-3.5">
        <button data-material="${m.id}" aria-expanded="${state.openId === m.id}" class="w-full text-left group">
          <div class="flex items-start justify-between gap-3">
            <h3 dir="auto" class="h3 leading-snug group-hover:text-[var(--accent)] ${m.status === 'downloading' ? 'text-ink3' : ''}">${escapeHtml(m.title)}</h3>
            ${statusBadge(m)}
          </div>
          <p class="mt-1 small muted">${metaLine(m)}</p>
        </button>
        ${state.openId === m.id ? detailBlock(m) : ''}
      </li>`
    )
    .join('');
  const remaining = state.total - state.items.length;
  el.innerHTML = `
    <p class="small muted mb-1">${tn('{n} item', '{n} items', state.total)}</p>
    <ul class="divide-y divide-[var(--rule)] border-y border-rule">${rows}</ul>
    ${remaining > 0 ? `<div class="pt-4 flex justify-center">
      <button id="lib-more" ${state.loading ? 'disabled' : ''} class="btn sm">
        ${state.loading ? t('Loading…') : t('Load more ({i} of {n})', { i: nf.format(Math.min(PAGE, remaining)), n: nf.format(remaining) })}
      </button></div>` : ''}
  `;
  renderJobs();
}

function snippetHtml(segments) {
  return segments.map((s) => (s.hit ? `<mark>${escapeHtml(s.text)}</mark>` : escapeHtml(s.text))).join('');
}

function renderContent() {
  const el = $('#lib-results');
  if (!el || state.mode !== 'content') return;
  renderExtractLine();
  const c = state.content;
  if (state.error?.offline) return (el.innerHTML = errorBox(state.error));
  if (!c.q) {
    el.innerHTML = `<p class="small ink2">${t('The search finds parts of words: {a} finds {b}, “bok” finds “lærebok”. Use quotes for phrases.', {
      a: '<span dir="rtl" class="rtl-text">كتب</span>',
      b: '<span dir="rtl" class="rtl-text">يكتبون</span>'
    })}</p>`;
    return;
  }
  if (c.error && !c.items.length) return (el.innerHTML = `<p class="text-sm text-[var(--miss)]">${escapeHtml(c.error)}</p>`);
  if (!c.items.length) {
    el.innerHTML = `<p class="small ink2">${c.loading ? t('Searching…') : t('No pages found.')}</p>`;
    return;
  }
  const books = c.materials.length > 1 || c.material
    ? `<div class="flex flex-wrap gap-1.5 text-xs mb-3">${c.materials
        .map(
          (b) => `<button data-hitbook="${b.id}" dir="auto" class="px-2 py-0.5 rounded border ${
            c.material === b.id ? 'border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]' : 'border-rule hover:border-[var(--accent)]'
          }">${escapeHtml(b.title)} <span class="text-ink3">${nf.format(b.hits)}</span></button>`
        )
        .join('')}</div>`
    : '';
  const rows = c.items
    .map(
      (it) => `
      <li class="py-3">
        <button data-read="${it.material_id}" data-page="${it.page}" class="w-full text-left group space-y-1">
          <p class="small muted"><span dir="auto" class="font-medium text-ink group-hover:text-[var(--accent)]">${escapeHtml(it.title)}</span>
            · p. ${escapeHtml(it.label || String(it.page))}${it.source === 'ocr' ? ' · OCR' : ''}${!state.filters.lang && it.language ? ` · ${escapeHtml(it.language.name)}` : ''}</p>
          <p dir="auto" class="text-sm leading-relaxed">${snippetHtml(it.snippet)}</p>
        </button>
      </li>`
    )
    .join('');
  const remaining = c.total - c.items.length;
  el.innerHTML = `
    <p class="small muted mb-2">${tn('{n} page', '{n} pages', c.total)}${c.material ? '' : ` ${t('in {n} books', { n: `${nf.format(c.materials.length)}${c.materials.length === 30 ? '+' : ''}` })}`}</p>
    ${books}
    <ul class="divide-y divide-[var(--rule)] border-y border-rule">${rows}</ul>
    ${remaining > 0 ? `<div class="pt-4 flex justify-center">
      <button id="lib-cmore" ${c.loading ? 'disabled' : ''} class="btn sm">
        ${c.loading ? t('Loading…') : t('More results ({n} left)', { n: nf.format(remaining) })}
      </button></div>` : ''}
  `;
}

/** Linha-resumo para a Home. */
export async function librarySummaryLine() {
  try {
    const s = state.summary || (state.summary = await api('/api/catalog/summary'));
    const st = s.totals.statuses;
    return t('{materials} items · {searchable} searchable ({pages} pages) · {pending} to extract · {scanned} scanned', {
      materials: nf.format(s.totals.materials),
      searchable: nf.format(st.extracted || 0),
      pages: nf.format(s.totals.text_pages || 0),
      pending: nf.format(st.ready || 0),
      scanned: nf.format(st.needs_ocr || 0)
    });
  } catch (err) {
    return err.offline ? t('The Isogloss server is down — catalog unavailable.') : t('Catalog unavailable.');
  }
}
