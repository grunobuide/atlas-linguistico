/**
 * Línguas da interface (Fase 15): inglês por padrão, português e espanhol.
 *
 * O texto das telas fica no código em inglês, e cada catálogo (pt.js, es.js) dá a tradução de
 * cada frase: t('Library') → "Biblioteca". Uma frase sem tradução aparece em inglês (e, em
 * desenvolvimento, fica em window.__i18nMissing). `npm run i18n` confere os catálogos.
 *
 * - t(msg, params): {nome} é trocado por params.nome, como está (o HTML de params é de quem chama);
 * - tn(one, other, n, params): o plural, com {n} já formatado; no catálogo, [um, vários];
 * - datas e números pelo Intl, na língua escolhida (fmtDate, fmtNumber, relDays).
 *
 * A escolha fica guardada no servidor (vale para as mensagens dele e para o tutor) e, para a
 * primeira tela, também no navegador.
 */

import pt from './pt.js';
import es from './es.js';

export const LANGS = [
  { code: 'en', name: 'English', locale: 'en' },
  { code: 'pt', name: 'Português', locale: 'pt-BR' }, // i18n-ok
  { code: 'es', name: 'Español', locale: 'es' }
];
const CATALOGS = { pt, es };
const STORAGE_KEY = 'atlas.lang';

const valid = (code) => LANGS.some((l) => l.code === code);

function stored() {
  try {
    const code = localStorage.getItem(STORAGE_KEY);
    return valid(code) ? code : null;
  } catch {
    return null;
  }
}

let current = stored() || 'en';
document.documentElement.lang = locale();

export function lang() {
  return current;
}

export function locale() {
  return LANGS.find((l) => l.code === current).locale;
}

/** Troca a língua da interface (quem chama redesenha a tela). Devolve se mudou. */
export function setLang(code) {
  if (!valid(code) || code === current) return false;
  current = code;
  try {
    localStorage.setItem(STORAGE_KEY, code);
  } catch {
    /* sem armazenamento: vale até recarregar */
  }
  document.documentElement.lang = locale();
  return true;
}

const missing = (window.__i18nMissing = window.__i18nMissing || new Set());

function lookup(msg) {
  if (current === 'en') return undefined;
  const value = CATALOGS[current][msg];
  if (value === undefined && import.meta.env?.DEV) missing.add(`${current}: ${msg}`);
  return value;
}

function fill(s, params) {
  return params ? s.replace(/\{(\w+)\}/g, (m, k) => (k in params ? String(params[k]) : m)) : s;
}

export function t(msg, params) {
  const value = lookup(msg);
  return fill(typeof value === 'string' ? value : msg, params);
}

export function tn(one, other, n, params = {}) {
  const value = lookup(one);
  const [s1, s2] = Array.isArray(value) ? value : [one, other];
  return fill(n === 1 ? s1 : s2, { ...params, n: fmtNumber(n) });
}

/** O nome de uma língua no meio da frase: "os livros de norueguês", "the Norwegian books". */
export function inText(name) {
  return current === 'en' ? name : name.toLocaleLowerCase(locale());
}

export function fmtNumber(x, opts) {
  return typeof x === 'number' ? x.toLocaleString(locale(), opts) : String(x);
}

/** Data curta ("12 de mar.", "Mar 12"): sem o ponto da abreviação. */
export function fmtDate(iso, opts = { day: 'numeric', month: 'short' }) {
  return new Date(iso).toLocaleDateString(locale(), opts).replace('.', '');
}

export function fmtTime(iso) {
  return new Date(iso).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
}

/** "hoje", "ontem", "há 3 dias" (até `within` dias) ou a data, para o que já passou. */
export function relDays(iso, within = 7) {
  if (!iso) return '';
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
  if (days < 1) return t('today');
  if (days < 2) return t('yesterday');
  if (days < within) return new Intl.RelativeTimeFormat(locale(), { numeric: 'always' }).format(-days, 'day');
  return fmtDate(iso);
}

/** "agora há pouco", "há 5 min", "há 3 h", "há 2 dias". */
export function relTime(iso) {
  if (!iso) return '';
  const rtf = new Intl.RelativeTimeFormat(locale(), { style: 'short' });
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (min < 1) return t('just now');
  if (min < 60) return rtf.format(-min, 'minute');
  const h = Math.round(min / 60);
  return h < 48 ? rtf.format(-h, 'hour') : rtf.format(-Math.round(h / 24), 'day');
}

/** Os textos fixos do index.html: data-i18n (texto), data-i18n-title, -aria e -placeholder. */
export function translateStatic(root = document) {
  for (const el of root.querySelectorAll('[data-i18n]')) el.textContent = t(el.dataset.i18n);
  for (const el of root.querySelectorAll('[data-i18n-aria]')) el.setAttribute('aria-label', t(el.dataset.i18nAria));
  for (const el of root.querySelectorAll('[data-i18n-title]')) el.title = t(el.dataset.i18nTitle);
  for (const el of root.querySelectorAll('[data-i18n-placeholder]')) el.placeholder = t(el.dataset.i18nPlaceholder);
  document.title = t('Personal Linguistic Atlas');
}
