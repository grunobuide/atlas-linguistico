import { api } from '../api/client.js';
import { citeHtml, escapeHtml } from '../components/LinguisticDatum.js';
import { trackButtons } from '../components/AudioPlayer.js';
import { ICON } from '../components/ui.js';
import { t } from '../i18n/index.js';

/**
 * Leitor de páginas: texto extraído (ou transcrito por OCR) ao lado da página original.
 * Abre por cima da tela atual; ←/→ trocam de página, Esc fecha.
 */

const AR_MARKS = /[ً-ٰٟـ]/;
const ALEF = { 'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ٱ': 'ا' };

function foldChar(c) {
  if (ALEF[c]) return 'ا';
  const base = c.normalize('NFD')[0].toLowerCase();
  return base.length === 1 ? base : c;
}

/** Destaca os termos ignorando caixa, acentos latinos e vogais árabes. */
export function highlight(text, terms) {
  if (!terms?.length) return escapeHtml(text);
  let folded = '';
  const map = [];
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (AR_MARKS.test(c)) continue;
    if (/\s/.test(c)) {
      if (folded.endsWith(' ')) continue;
      folded += ' ';
    } else folded += foldChar(c);
    map.push(i);
  }
  const ranges = [];
  for (const term of terms) {
    const ft = [...term].map(foldChar).join('');
    if (!ft) continue;
    for (let k = folded.indexOf(ft); k !== -1; k = folded.indexOf(ft, k + ft.length)) {
      let end = map[k + ft.length - 1] + 1;
      while (end < text.length && AR_MARKS.test(text[end])) end++;
      ranges.push([map[k], end]);
    }
  }
  if (!ranges.length) return escapeHtml(text);
  ranges.sort((a, b) => a[0] - b[0]);
  let html = '';
  let pos = 0;
  for (const [a, b] of ranges) {
    if (a < pos) continue;
    html += escapeHtml(text.slice(pos, a)) + `<mark>${escapeHtml(text.slice(a, b))}</mark>`;
    pos = b;
  }
  return html + escapeHtml(text.slice(pos));
}

const st = {
  el: null,
  materialId: null,
  page: 1,
  terms: [],
  data: null,
  sections: null,
  showImage: false,
  showToc: false,
  showTracks: false,
  tracks: null,
  busy: false,
  error: null,
  onChange: null
};

export function openReader({ materialId, page = 1, terms = [], onChange = null }) {
  Object.assign(st, {
    materialId, page, terms, onChange,
    data: null, sections: null, showImage: false, showToc: false, showTracks: false, tracks: null,
    busy: false, error: null
  });
  if (!st.el) {
    st.el = document.createElement('div');
    st.el.className = 'fixed inset-0 z-40 bg-paper overflow-y-auto';
    st.el.style.paddingBottom = 'var(--player-h, 0px)';
    st.el.setAttribute('role', 'dialog');
    st.el.setAttribute('aria-modal', 'true');
    st.el.addEventListener('click', onClick);
    st.el.addEventListener('change', onChangeInput);
    document.body.appendChild(st.el);
    document.addEventListener('keydown', onKey);
    document.body.style.overflow = 'hidden';
  }
  load();
}

/** Fecha o leitor (também quando a navegação muda de tela). */
export function closeReader() {
  close();
}

function close() {
  if (!st.el) return;
  st.el.remove();
  st.el = null;
  document.removeEventListener('keydown', onKey);
  document.body.style.overflow = '';
  if (st.dirty && st.onChange) st.onChange();
  st.dirty = false;
}

async function load() {
  st.error = null;
  render();
  try {
    st.data = await api(`/api/catalog/materials/${st.materialId}/pages/${st.page}`);
    if (!st.data.text && st.data.material.origin !== 'ldb') st.showImage = true;
  } catch (err) {
    st.error = err.message;
  }
  render();
  st.el?.scrollTo({ top: 0 });
}

function go(page) {
  const max = st.data?.material.pages || page;
  if (!page || page < 1 || page > max || page === st.page) return;
  st.page = page;
  load();
}

async function transcribe() {
  st.busy = true;
  st.error = null;
  render();
  try {
    st.data = await api(`/api/catalog/materials/${st.materialId}/pages/${st.page}/ocr`, {
      method: 'POST',
      timeout: 600000
    });
    st.dirty = true;
  } catch (err) {
    st.error = t('Transcription failed: {error}', { error: err.message });
  }
  st.busy = false;
  render();
}

async function toggleTracks() {
  st.showTracks = !st.showTracks;
  if (st.showTracks && !st.tracks) {
    render();
    try {
      st.tracks = await api(`/api/catalog/materials/${st.materialId}/audio`);
    } catch (err) {
      st.tracks = { tracks: [], errors: [err.message] };
    }
  }
  render();
}

async function toggleToc() {
  st.showToc = !st.showToc;
  if (st.showToc && !st.sections) {
    try {
      st.sections = await api(`/api/catalog/materials/${st.materialId}/sections`);
    } catch {
      st.sections = [];
    }
  }
  render();
}

function onClick(e) {
  const b = e.target.closest('[data-r]');
  if (!b) return;
  const action = b.dataset.r;
  if (action === 'close') close();
  else if (action === 'prev') go(st.data?.prev);
  else if (action === 'next') go(st.data?.next);
  else if (action === 'image') {
    st.showImage = !st.showImage;
    render();
  } else if (action === 'toc') toggleToc();
  else if (action === 'tracks') toggleTracks();
  else if (action === 'goto') {
    st.showToc = false;
    go(Number(b.dataset.page));
  } else if (action === 'ocr') transcribe();
}

function onChangeInput(e) {
  if (e.target.id === 'reader-page') go(Number(e.target.value));
}

function onKey(e) {
  if (!st.el || e.target.closest?.('input, textarea, select')) return;
  if (e.key === 'Escape') close();
  else if (e.key === 'ArrowRight') go(st.data?.next);
  else if (e.key === 'ArrowLeft') go(st.data?.prev);
}

function tracksPanel(m) {
  if (!st.showTracks) return '';
  const a = st.tracks;
  if (!a) return `<p class="small muted">${t('Listing the tracks…')}</p>`;
  const book = m?.title || '';
  const rows = a.tracks
    .map((tr) => {
      const where = [tr.disc ? `CD ${tr.disc}` : '', tr.num ? t('track {n}', { n: tr.num }) : '', tr.lesson != null ? t('lesson {n}', { n: tr.lesson }) : '']
        .filter(Boolean)
        .join(' · ');
      return `<li><button data-track="${tr.id}" data-track-title="${escapeHtml(tr.title)}" data-track-meta="${escapeHtml(book)}"
        class="w-full text-left flex justify-between gap-3 px-1 py-0.5 rounded hover:bg-[var(--accent-soft)]">
        <span dir="auto" class="truncate inline-flex items-center gap-1.5"><span class="inline-flex w-3 h-3" aria-hidden="true">${ICON.play}</span>${escapeHtml(tr.title)}</span>
        <span class="shrink-0 text-ink3">${escapeHtml(where)}${tr.converted ? ` · ${t('converted')}` : ''}</span></button></li>`;
    })
    .join('');
  return `<nav class="panel p-3 max-h-80 overflow-y-auto text-xs space-y-2">
    ${a.tracks.length ? `<ul class="space-y-0.5">${rows}</ul>` : `<p>${t('No track could be listed.')}</p>`}
    ${(a.errors || []).map((e) => `<p class="text-[var(--almost)]">${escapeHtml(e)}</p>`).join('')}
  </nav>`;
}

const btn = 'btn xs';

function render() {
  if (!st.el) return;
  const d = st.data;
  const m = d?.material;
  const ldb = m?.origin === 'ldb'; // coleção pública: sem página original; cada item com o crédito
  const imgUrl = `/api/catalog/materials/${st.materialId}/pages/${st.page}/image`;
  const sourceNote = ldb
    ? t('Language-DB-V1: a collection of open sources. Each item on the page cites its source and license.')
    : !d?.text
      ? t('This page has no extracted text.')
      : d.source === 'ocr'
        ? t('Transcribed by OCR ({model}).', { model: escapeHtml(d.ocr_model || t('local model')) })
        : t("Text from the PDF's layer.");

  const textBlock = d?.text
    ? `<article class="space-y-0.5 text-[0.95rem] leading-relaxed">${d.text
        .split('\n')
        .map((line) => `<p dir="auto" class="min-h-[0.9em] whitespace-pre-wrap">${highlight(line, st.terms)}</p>`)
        .join('')}</article>`
    : '';
  const credits = ldb && d?.items?.length
    ? `<section class="space-y-1.5 small muted">
        <h3 class="eyebrow">${t('Credits')}</h3>
        <ol class="space-y-1">${d.items
          .map((it) => {
            const first = (it.text || '').split('\n')[0].trim();
            const excerpt = first.length > 70 ? `${first.slice(0, 70)}…` : first;
            return `<li>${citeHtml(it)}${excerpt ? ` — <span dir="auto" class="text-ink">${escapeHtml(excerpt)}</span>` : ''}</li>`;
          })
          .join('')}</ol>
      </section>`
    : '';
  const imageBlock = st.showImage
    ? `<figure><img src="${imgUrl}" alt="${escapeHtml(t('Page {n} of the original', { n: st.page }))}" class="w-full h-auto rounded border border-rule bg-white"/></figure>`
    : '';
  const toc = st.showToc
    ? `<nav class="panel p-3 max-h-80 overflow-y-auto text-sm">
        ${
          st.sections === null
            ? t('Loading…')
            : st.sections.length
              ? `<ul class="space-y-1">${st.sections
                  .map(
                    (s) => `<li style="padding-left:${(s.level - 1) * 0.9}rem">${
                      s.page_start
                        ? `<button data-r="goto" data-page="${s.page_start}" dir="auto" class="text-left hover:text-[var(--accent)]">${escapeHtml(s.title)} <span class="text-ink3 text-xs">${t('p. {page}', { page: s.page_start })}</span></button>`
                        : `<span dir="auto" class="text-ink3">${escapeHtml(s.title)}</span>`
                    }</li>`
                  )
                  .join('')}</ul>`
              : t('This item has no table of contents.')
        }
      </nav>`
    : '';

  st.el.innerHTML = `
    <div class="max-w-[1240px] mx-auto px-4 sm:px-8 py-5 space-y-4">
      <header class="flex items-start justify-between gap-3 border-b border-rule pb-3">
        <div class="min-w-0">
          <p class="eyebrow">${escapeHtml(m?.language?.name || '')}${d?.section ? ` · <span dir="auto">${escapeHtml(d.section)}</span>` : ''}</p>
          <h2 dir="auto" class="h2">${escapeHtml(m?.title || t('Loading…'))}</h2>
        </div>
        <button data-r="close" class="${btn}">${t('Close')}</button>
      </header>

      <div class="flex flex-wrap items-center gap-2 text-xs">
        <button data-r="prev" class="${btn}" ${d?.prev ? '' : 'disabled'}>‹ ${t('Previous')}</button>
        <label class="flex items-center gap-1.5">${t('p.')}
          <input id="reader-page" type="number" min="1" max="${m?.pages || 1}" value="${st.page}"
            class="field sm !w-16 !min-h-0 !px-1.5 !py-1"/>
          ${t('of {n}', { n: m?.pages || '…' })}${d?.label && d.label !== String(st.page) ? ` <span class="text-ink3">${t('(printed {label})', { label: escapeHtml(d.label) })}</span>` : ''}
        </label>
        <button data-r="next" class="${btn}" ${d?.next ? '' : 'disabled'}>${t('Next')} ›</button>
        <span class="flex-1"></span>
        ${d?.audio ? `<button data-r="tracks" class="${btn}">${st.showTracks ? t('Hide tracks') : t('Tracks ({n})', { n: d.audio.total })}</button>` : ''}
        <button data-r="toc" class="${btn}">${st.showToc ? t('Hide contents') : t('Contents')}</button>
        ${ldb ? '' : `<button data-r="image" class="${btn}" ${d?.text ? '' : 'disabled'}>${st.showImage ? t('Text only') : t('Original page')}</button>`}
      </div>

      ${d?.audio?.tracks?.length ? trackButtons(d.audio, { book: m?.title || '', max: 12 }) : ''}
      ${tracksPanel(m)}
      ${toc}
      ${st.error ? `<div class="alert miss">${escapeHtml(st.error)}</div>` : ''}

      <div class="grid gap-6 ${textBlock && imageBlock ? 'lg:grid-cols-2' : ''}">
        ${textBlock}${imageBlock}
      </div>
      ${credits}

      <footer class="flex flex-wrap items-center gap-3 small muted border-t border-rule pt-3">
        <span>${d ? sourceNote : ''}</span>
        ${
          d && !ldb
            ? `<button data-r="ocr" class="${btn} ${d.text ? '' : 'primary'}" ${st.busy ? 'disabled' : ''}>${
                st.busy
                  ? t('Transcribing… (the first page can take a minute)')
                  : d.source === 'ocr'
                    ? t('Transcribe again')
                    : t('Transcribe with local AI')
              }</button>`
            : ''
        }
      </footer>
    </div>`;
}
