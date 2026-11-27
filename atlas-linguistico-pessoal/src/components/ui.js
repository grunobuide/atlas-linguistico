/**
 * Peças da interface Marginalia (Fase 18) usadas por várias telas: ícones, o selo do estado das
 * evidências e o tema (claro, escuro ou o do sistema).
 */

import { t } from '../i18n/index.js';

const escapeHtml = (str) =>
  String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

const svg = (body, size = 12, extra = '') =>
  `<svg width="${size}" height="${size}" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" ${extra}>${body}</svg>`;

export const ICON = {
  play: `<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3.5 2.2v7.6L9.8 6z" fill="currentColor"/></svg>`,
  pause: `<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3.2 2.2h2v7.6h-2zM6.8 2.2h2v7.6h-2z" fill="currentColor"/></svg>`,
  /** livro seu: fica nesta máquina */
  lock: svg('<rect x="2" y="5.3" width="8" height="5.4" rx="1"/><path d="M3.8 5.3V3.8a2.2 2.2 0 0 1 4.4 0v1.5"/>'),
  /** item da coleção aberta (licença sempre à vista) */
  db: svg('<ellipse cx="6" cy="2.8" rx="3.8" ry="1.4"/><path d="M2.2 2.8v6.4c0 .8 1.7 1.4 3.8 1.4s3.8-.6 3.8-1.4V2.8M2.2 6c0 .8 1.7 1.4 3.8 1.4S9.8 6.8 9.8 6"/>'),
  /** gravação de um curso */
  audio: svg('<path d="M2 4.5v3h2l3 2.5v-8L4 4.5z"/><path d="M8.6 4.2a2.6 2.6 0 0 1 0 3.6"/>'),
  ext: svg('<path d="M4.5 2.5h5v5M9.5 2.5 3 9"/>', 10),
  pencil: svg('<path d="M8.5 2 10 3.5 4.5 9H3V7.5z"/>', 13),
  chevron: svg('<path d="M2.5 4.5 6 8l3.5-3.5"/>'),
  check: svg('<path d="m2.5 6.3 2.2 2.2 4.8-5"/>'),
  retry: svg('<path d="M9.6 6A3.6 3.6 0 1 1 8.5 3.4M9.6 1.8v2.1H7.5"/>'),
  plus: svg('<path d="M6 2.5v7M2.5 6h7"/>'),
  close: svg('<path d="m3 3 6 6M9 3 3 9"/>'),
  arrow: svg('<path d="M2.5 6h7M6.8 3.3 9.5 6 6.8 8.7"/>'),
  search: svg('<circle cx="5.2" cy="5.2" r="3.4"/><path d="m7.8 7.8 2.4 2.4"/>', 14)
};

/** Os estados do mapa de memória → o preenchimento do círculo (sem cor, sem nível). */
const EV_CLASS = { nearby: 'e0', untouched: 'e0', presented: 'e1', aided: 'e2', practiced: 'e2', demonstrated: 'e3', retrieved: 'e4' };

/** O selo do estado das evidências: o círculo e o rótulo (ou só o círculo, com o rótulo para leitores de tela). */
export function evBadge(state, label, { title = '', bare = false } = {}) {
  const cls = EV_CLASS[state] || 'e1';
  const tip = title ? ` title="${escapeHtml(title)}"` : '';
  return bare
    ? `<span class="ev ${cls}"${tip}><i></i><span class="sr-only">${escapeHtml(label)}</span></span>`
    : `<span class="ev ${cls}"${tip}><i></i>${escapeHtml(label)}</span>`;
}

// ------------------------------------------------------------------ a língua no atributo lang

/**
 * O catálogo usa ISO 639-3 (ara, nor, cmn); o atributo `lang` pede BCP 47, com o código de duas
 * letras quando existe (ar, no, zh-Hans). Com a etiqueta certa, `.tl:lang(ar)` escolhe a fonte da
 * escrita e o leitor de tela, a voz.
 */
const LANG_TAG = {
  ara: 'ar', nor: 'no', ces: 'cs', cmn: 'zh-Hans', dan: 'da', deu: 'de', ell: 'el', eus: 'eu', fas: 'fa',
  fra: 'fr', gle: 'ga', hbs: 'sh', hin: 'hi', hun: 'hu', ita: 'it', jpn: 'ja', kor: 'ko', pol: 'pl',
  rus: 'ru', spa: 'es', swa: 'sw', swe: 'sv', tur: 'tr', ukr: 'uk', urd: 'ur', vie: 'vi', eng: 'en',
  fin: 'fi', por: 'pt'
};

/**
 * As serifas das escritas que não vêm com a página (o kit Marginalia: só as das línguas que o
 * estudante tem). A família entra na primeira vez que um texto dessa língua aparece.
 */
const SCRIPT_FONT = {
  ja: 'Noto+Serif+JP:wght@400;500',
  zh: 'Noto+Serif+SC:wght@400;500',
  ko: 'Noto+Serif+KR:wght@400;500',
  hi: 'Noto+Serif+Devanagari:wght@400;500',
  mr: 'Noto+Serif+Devanagari:wght@400;500',
  ne: 'Noto+Serif+Devanagari:wght@400;500'
};
const loadedFonts = new Set();

function needFont(tag) {
  const family = SCRIPT_FONT[tag.split('-')[0]];
  if (!family || loadedFonts.has(family) || typeof document === 'undefined') return;
  loadedFonts.add(family);
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = `https://fonts.googleapis.com/css2?family=${family}&display=swap`;
  document.head.append(link);
}

/** A etiqueta BCP 47 de uma língua do catálogo (uma etiqueta já pronta passa como está). */
export function langTag(code) {
  if (!code) return '';
  const tag = LANG_TAG[code] || code;
  needFont(tag);
  return tag;
}

// ------------------------------------------------------------------ tema

const THEME_KEY = 'atlas.theme';

export function theme() {
  try {
    const v = localStorage.getItem(THEME_KEY);
    return v === 'light' || v === 'dark' ? v : '';
  } catch {
    return '';
  }
}

/** '' segue o sistema; 'light' ou 'dark' fixa o tema. */
export function setTheme(value) {
  const v = value === 'light' || value === 'dark' ? value : '';
  try {
    if (v) localStorage.setItem(THEME_KEY, v);
    else localStorage.removeItem(THEME_KEY);
  } catch {
    /* sem armazenamento: vale até recarregar */
  }
  if (v) document.documentElement.dataset.theme = v;
  else delete document.documentElement.dataset.theme;
}

export const THEMES = () => [
  ['', t('Same as the system')],
  ['light', t('Light')],
  ['dark', t('Dark')]
];
