import { escapeHtml } from './LinguisticDatum.js';
import { t } from '../i18n/index.js';
import { ICON } from './ui.js';

/**
 * Áudio dos cursos: um player só, preso ao rodapé, que continua tocando enquanto se navega
 * (inclusive com o leitor aberto). Qualquer botão com data-track toca a faixa.
 *
 * Trechos (data-clip): os segundos da gravação em que um exemplo é dito, achados pela
 * transcrição local. Tocam direto, sem a barra, e pausam a faixa inteira se ela estiver tocando.
 * Trechos de linhas (data-line-clip, e data-line-to para o texto inteiro): o mesmo, para as
 * linhas dos textos de uma lição.
 */

let bar = null;
let current = null;

function setOffset(px) {
  document.documentElement.style.setProperty('--player-h', `${px}px`);
}

function ensureBar() {
  if (bar) return bar;
  bar = document.createElement('div');
  bar.className = 'fixed inset-x-0 bottom-0 z-50 border-t border-rule2 bg-raised';
  bar.setAttribute('role', 'region');
  bar.setAttribute('aria-label', t('Course audio'));
  bar.innerHTML = `
    <div class="relative max-w-[1240px] mx-auto px-4 sm:px-8 py-2 flex flex-col sm:flex-row sm:items-center gap-x-4 gap-y-1">
      <div class="min-w-0 sm:w-72 shrink-0 pr-10 sm:pr-0">
        <p data-pl="title" class="small font-medium truncate"></p>
        <p data-pl="meta" class="ref truncate"></p>
      </div>
      <audio data-pl="audio" controls preload="auto" class="w-full h-9 min-w-0"></audio>
      <button data-pl="close" class="play absolute right-3 top-2 sm:static !border-transparent" aria-label="${escapeHtml(t('Close the audio'))}">${ICON.close}</button>
    </div>`;
  const el = bar.querySelector('audio');
  el.addEventListener('waiting', () => status(t('Preparing the track…')));
  el.addEventListener('playing', () => status(''));
  el.addEventListener('error', onError);
  bar.querySelector('[data-pl="close"]').addEventListener('click', closePlayer);
  document.body.appendChild(bar);
  requestAnimationFrame(() => setOffset(bar.offsetHeight));
  return bar;
}

function status(text) {
  if (!bar || !current) return;
  const meta = bar.querySelector('[data-pl="meta"]');
  meta.textContent = text || current.meta;
  meta.style.color = '';
}

async function onError() {
  if (!current) return;
  let msg = t('Could not play this track.');
  try {
    const res = await fetch(`/api/audio/${current.id}`, { headers: { Range: 'bytes=0-0' } });
    const data = await res.json().catch(() => null);
    if (data?.detail) msg = data.detail;
  } catch {
    msg = t('The Isogloss server is unavailable.');
  }
  const meta = bar.querySelector('[data-pl="meta"]');
  meta.textContent = msg;
  meta.style.color = 'var(--miss)';
}

export function playTrack({ id, title, meta = '' }) {
  ensureBar();
  current = { id, title, meta };
  bar.querySelector('[data-pl="title"]').textContent = title || t('Track {n}', { n: id });
  bar.querySelector('[data-pl="meta"]').textContent = meta ? `${meta} · ${t('preparing…')}` : t('Preparing the track…');
  const el = bar.querySelector('audio');
  el.src = `/api/audio/${id}`;
  el.play().catch(() => {});
  setOffset(bar.offsetHeight);
}

export function closePlayer() {
  if (!bar) return;
  bar.querySelector('audio').pause();
  bar.remove();
  bar = null;
  current = null;
  setOffset(0);
}

let clip = null;

function clipState(btn, playing) {
  if (!btn) return;
  btn.classList.toggle('on', playing);
  btn.setAttribute('aria-pressed', String(playing));
  const icon = btn.querySelector('[data-play-icon]');
  if (icon) icon.innerHTML = playing ? ICON.pause : ICON.play;
}

/** Toca o trecho; devolve uma promessa que resolve quando ele termina (ou falha). */
export function playClip(id, btn = null, src = `/api/clips/${id}`) {
  clip?.audio.pause();
  clipState(clip?.btn, false);
  bar?.querySelector('audio')?.pause();
  const audio = new Audio(src);
  clip = { audio, btn };
  clipState(btn, true);
  return new Promise((resolve) => {
    audio.onended = () => {
      clipState(btn, false);
      resolve(true);
    };
    audio.onerror = async () => {
      clipState(btn, false);
      let msg = t('Could not play the excerpt.');
      try {
        const data = await (await fetch(src)).json();
        if (data?.detail) msg = data.detail;
      } catch {
        /* sem detalhe */
      }
      if (btn) btn.title = msg;
      resolve(false);
    };
    audio.play().catch(() => {
      clipState(btn, false);
      resolve(false);
    });
  });
}

/** Botão de um trecho: "▶ Ouvir o exemplo" (ou só ▶, compacto). */
export function clipButton(c, { label = t('Listen to the example'), compact = false } = {}) {
  if (!c) return '';
  const where = `${t('excerpt of “{track}”', { track: c.track })}${c.book ? ` (${c.book})` : ''}, ${c.start.toFixed(1)} s${c.linked ? '' : ` · ${t('track not linked to the page')}`}`;
  return compact
    ? `<button type="button" data-clip="${c.id}" title="${escapeHtml(t('Listen: {where}', { where }))}" aria-label="${escapeHtml(t('Listen to the example'))}"
        class="play align-middle"><span data-play-icon class="contents">${ICON.play}</span></button>`
    : `<button type="button" data-clip="${c.id}" title="${escapeHtml(where)}" class="btn xs"><span data-play-icon class="contents">${ICON.play}</span>${escapeHtml(label)}</button>`;
}

/** O trecho de uma linha de lição (▶), ou do texto inteiro (`to`: o trecho da última linha). */
export function lineClipButton(c, { to = null, label = '', title = t('Listen to the line') } = {}) {
  if (!c) return '';
  const attrs = `data-line-clip="${c.id}"${to ? ` data-line-to="${to}"` : ''}`;
  return label
    ? `<button type="button" ${attrs} title="${escapeHtml(title)}" aria-pressed="false" class="btn sm"><span data-play-icon class="contents">${ICON.play}</span>${escapeHtml(label)}</button>`
    : `<button type="button" ${attrs} title="${escapeHtml(title)}" aria-label="${escapeHtml(title)}" aria-pressed="false" class="play"><span data-play-icon class="contents">${ICON.play}</span></button>`;
}

/** Toca qualquer [data-track], [data-clip] ou [data-line-clip] da página. Chamar uma vez. */
export function installAudio() {
  document.addEventListener('click', (e) => {
    const lc = e.target.closest('[data-line-clip]');
    if (lc) {
      e.preventDefault();
      e.stopPropagation();
      const id = Number(lc.dataset.lineClip);
      const to = lc.dataset.lineTo;
      playClip(id, lc, `/api/line-clips/${id}${to ? `?to=${to}` : ''}`);
      return;
    }
    const c = e.target.closest('[data-clip]');
    if (c) {
      e.preventDefault();
      e.stopPropagation();
      playClip(Number(c.dataset.clip), c);
      return;
    }
    const b = e.target.closest('[data-track]');
    if (!b) return;
    e.preventDefault();
    e.stopPropagation();
    clip?.audio.pause();
    playTrack({ id: Number(b.dataset.track), title: b.dataset.trackTitle, meta: b.dataset.trackMeta || '' });
  }, true);
}

/** De onde vem a ligação entre a página e a faixa, dito ao estudante. */
export function basisText(a) {
  if (!a) return '';
  if (a.basis === 'page') return t('the page points to {ref}', { ref: a.ref });
  if (a.basis === 'lesson') return t('tracks of lesson {n}, by the file names', { n: a.lesson });
  return '';
}

/** Botões das faixas ligadas a uma página: "♪ Ouvir · [faixa] [faixa]". */
export function trackButtons(a, { book = '', max = 6, more = '' } = {}) {
  if (!a?.tracks?.length) return '';
  const meta = [book, basisText(a)].filter(Boolean).join(' · ');
  const shown = a.tracks.slice(0, max);
  const rest = a.tracks.length - shown.length;
  return `<div class="flex flex-wrap items-center gap-2">
    <span class="small muted">${t('Listen')}</span>
    ${shown
      .map(
        (tr) => `<button type="button" data-track="${tr.id}" data-track-title="${escapeHtml(tr.title)}" data-track-meta="${escapeHtml(meta)}"
          class="chip" title="${escapeHtml(meta)}">${ICON.audio}<span class="t">${escapeHtml(tr.title)}</span></button>`
      )
      .join('')}
    ${rest > 0 ? (more ? more.replace('{n}', rest) : `<span class="ref">+${rest}</span>`) : ''}
    <span class="ref">${escapeHtml(basisText(a))}</span>
  </div>`;
}
