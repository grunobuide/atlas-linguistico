import { t } from '../i18n/index.js';
import { ICON, langTag } from './ui.js';

export function escapeHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/** Texto do tutor: escapado, com **negrito** e *itálico* de markdown leve viram marcação. */
export function tutorText(str) {
  return escapeHtml(str)
    .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
}

/**
 * Glosa no estilo de Leipzig: os rótulos gramaticais (PL, PRS, 1SG…) em versalete, o resto como
 * está. Uma maiúscula sozinha (o "I" do inglês) e os nomes próprios ficam de fora.
 */
export function glossHtml(gloss) {
  return escapeHtml(gloss).replace(
    /(?<![\p{L}\p{N}])((?:[0-9]+\p{Lu}*|\p{Lu}{2,})[\p{Lu}0-9]*)(?![\p{L}\p{N}])/gu,
    '<span class="abbr">$1</span>'
  );
}

/** Marcador do que o tutor propôs (não verificado no livro): o losango vazado. */
export const tutorMark = () => `<span class="mk t" role="img" aria-label="${escapeHtml(t('tutor, not verified'))}"></span>`;
/** Marcador do que veio da fonte e foi conferido pelo código: o quadrado cheio. */
export const verifiedMark = () => `<span class="mk v" role="img" aria-label="${escapeHtml(t('from the source, verified'))}"></span>`;

/** Language-DB-V1: o item citado ({source, ref, license, author, url}) como "Tatoeba nº 12345". */
export function citeLabel(c) {
  return /^\d+$/.test(String(c.ref)) ? t('{source} no. {ref}', { source: c.source, ref: c.ref }) : `${c.source}: ${c.ref}`;
}

/** A linha de crédito de um item da coleção pública: o item (link para a fonte), o autor e a licença. */
export function citeHtml(c) {
  const label = escapeHtml(citeLabel(c));
  const link = c.url ? `<a href="${escapeHtml(c.url)}" target="_blank" rel="noopener noreferrer">${label} ↗</a>` : label;
  return `<span class="ref">Language-DB-V1 · ${link}${c.author ? ` · ${escapeHtml(c.author)}` : ''} · ${escapeHtml(c.license)}</span>`;
}

/**
 * O chip de fonte de um exemplo: abre a página no leitor (data-source-*, tratado por quem monta a
 * tela). O cadeado é um livro seu (fica nesta máquina); o cilindro, a coleção aberta. `attrs`
 * troca os atributos de dados (as telas antigas usam data-act="source").
 */
export function sourceChip(src, { term = '', short = false, attrs } = {}) {
  if (!src?.material_id) return '';
  const page = src.label && src.label !== String(src.page) ? src.label : src.page;
  const where = t('p. {page}', { page: escapeHtml(String(page)) });
  const label = short ? where : `${escapeHtml(src.title || t('book'))} · ${where}`;
  const data =
    attrs ||
    `data-source-material="${src.material_id}" data-source-page="${src.page}" data-source-term="${escapeHtml(term)}"`;
  return `<button type="button" class="chip" ${data} title="${escapeHtml(t('Open the page in the reader'))}">${
    src.origin === 'ldb' ? ICON.db : ICON.lock
  }<span class="t">${label}</span>${ICON.ext}</button>`;
}

/** O chip de um item do Language-DB-V1 (a fonte e o número, a licença), com o link para o original. */
export function itemChip(c) {
  if (!c) return '';
  const text = `<span class="t">${escapeHtml(citeLabel(c))}</span><span class="lic">· ${escapeHtml(c.license)}</span>`;
  const by = c.author ? ` title="${escapeHtml(t('by {author}', { author: c.author }))}"` : '';
  return c.url
    ? `<a class="chip" href="${escapeHtml(c.url)}" target="_blank" rel="noopener noreferrer"${by}>${ICON.db}${text}${ICON.ext}</a>`
    : `<span class="chip"${by}>${ICON.db}${text}</span>`;
}

/** Os chips de fonte de um exemplo: a página (no leitor) e, da coleção aberta, o item citado. */
export function sourceChips(src, term) {
  if (!src) return '';
  const chips = [src.item ? itemChip(src.item) : '', sourceChip(src, { term, short: Boolean(src.item) })].filter(Boolean);
  return chips.length ? `<div class="flex flex-wrap gap-2">${chips.join('')}</div>` : '';
}

/**
 * Dado linguístico: forma original (serifa, na escrita da língua), transliteração, glosa
 * (opcional) e tradução, com a fonte. A forma foi achada na página pelo código (verificada); a
 * glosa e a tradução são do tutor (losango vazado). `item.source` ({material_id, title, page,
 * label, origin, item}) vira o chip que abre a página no leitor e, quando o exemplo vem do
 * Language-DB-V1, o chip do item citado (fonte, número, licença).
 */
export function renderLinguisticDatum(item, index, showGlosses, { lang } = {}) {
  const src = item.source;
  const rtl = Boolean(item.rtl);
  const side = rtl ? 'items-end text-right' : 'items-start';
  const langAttr = lang ? ` lang="${escapeHtml(langTag(lang))}"` : '';
  return `
    <div class="grid grid-cols-[28px_minmax(0,1fr)] gap-3.5 py-3.5 border-t border-rule">
      <span class="ref pt-2.5">${index + 1}</span>
      <div class="flex flex-col gap-1.5 min-w-0 ${side}">
        <p class="tl tl-md ${rtl ? 'rtl-text' : ''} ${item.jp ? 'jp-text' : ''}"${langAttr} ${rtl ? 'dir="rtl"' : 'dir="auto"'}>${escapeHtml(item.text)}</p>
        ${item.translit ? `<p class="tr text-[15px]" dir="ltr">${escapeHtml(item.translit)}</p>` : ''}
        ${
          item.related?.text
            ? `<p class="small ink2" dir="ltr">${escapeHtml(item.related.label || t('base form'))}:
                <span class="tl text-[17px] ${rtl ? 'rtl-text' : ''}"${langAttr} ${rtl ? 'dir="rtl"' : ''}>${escapeHtml(item.related.text)}</span>${
                  item.related.translit && item.related.translit !== item.related.text ? ` <span class="tr">${escapeHtml(item.related.translit)}</span>` : ''
                }</p>`
            : ''
        }
        ${showGlosses && item.gloss ? `<p class="gl tut small" dir="ltr">${tutorMark()}${glossHtml(item.gloss)}</p>` : ''}
        ${item.translation ? `<p class="trn tut text-[15px]" dir="ltr">${tutorMark()}‘${escapeHtml(item.translation)}’</p>` : ''}
        ${sourceChips(src, item.text)}
      </div>
    </div>
  `;
}
