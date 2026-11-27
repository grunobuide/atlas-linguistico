import { api } from '../api/client.js';
import { escapeHtml } from '../components/LinguisticDatum.js';
import { formHtml } from './topics.js';
import { whenText } from './practice.js';
import { fmtDate, fmtTime, t, tn } from '../i18n/index.js';
import { evBadge } from '../components/ui.js';

/**
 * Memória: o estado de cada tema com as evidências que o sustentam, numa tabela (item × estado,
 * com as datas das sessões que mostram cada um).
 * Os estados vêm das respostas registradas (servidor: atlas/learn/memory.py), não de pontos.
 */

export const STATES = () => ({
  presented: {
    label: t('Presented'),
    desc: t('Topic built from the books, with no answers of yours yet.')
  },
  aided: {
    label: t('Practiced with help'),
    desc: t('Hypotheses and exercises done, with hints or still few independent right answers.')
  },
  demonstrated: {
    label: t('Demonstrated'),
    desc: t("Examples of the phenomenon right on the first try, without a hint.")
  },
  retrieved: {
    label: t('Retrieved after an interval'),
    desc: t('Right on the first try after at least a day without seeing the example.')
  }
});

const MODES = () => ({ practice: t('Practice'), review: t('Review'), discovery: t('Discovery'), reading: t('Reading') });
const GRADE = () => ({
  3: ['ok', t('first try')],
  2: ['almost', t('with the hint')],
  1: ['miss', t('to review')]
});

/** O estado das evidências de um tema: o círculo (vazio, meio, cheio, com anel) e o rótulo. */
export function stateBadge(state, { bare = false } = {}) {
  const s = STATES()[state] || STATES().presented;
  return evBadge(state, s.label, { title: s.desc, bare });
}

const shortDate = (iso) => fmtDate(iso, { day: 'numeric', month: 'short' });

function dateTime(iso) {
  return `${shortDate(iso)}, ${fmtTime(iso)}`;
}

/** Por que o tema está no estado (quantos exemplos, e o que falta para o próximo). */
export function why(tp) {
  const c = tp.counts;
  if (tp.state === 'retrieved')
    return tn('{n} example right on the first try after an interval (minimum {need}).', '{n} examples right on the first try after an interval (minimum {need}).', c.retrieved, { need: tp.need });
  if (tp.state === 'demonstrated') {
    const missing = tp.need - c.retrieved;
    return `${tn('{n} example right on the first try, without a hint.', '{n} examples right on the first try, without a hint.', c.demonstrated + c.retrieved)} ${tn('For “retrieved”: {n} right answer on the first try after an interval.', 'For “retrieved”: {n} right answers on the first try after an interval.', missing)}`;
  }
  if (tp.state === 'aided') {
    const have = c.demonstrated + c.retrieved;
    return tn('{have} of {n} example of the phenomenon right on the first try, without a hint, for “demonstrated”.', '{have} of {n} examples of the phenomenon right on the first try, without a hint, for “demonstrated”.', tp.need, { have });
  }
  return t('Investigate the phenomenon or practice to start recording evidence.');
}

/** Uma sessão com as respostas que registrou; `topicTitle` no perfil da língua (sessões de vários temas). */
export function sessionRow(s, dir, { topicTitle } = {}) {
  const c = s.counts;
  const parts = [
    c.first && t('{n} first try', { n: c.first }),
    c.hint && t('{n} with the hint', { n: c.hint }),
    c.wrong && t('{n} to review', { n: c.wrong }),
    c.retrieved && t('{n} after an interval', { n: c.retrieved }),
    s.hypotheses.length &&
      (s.mode === 'reading'
        ? tn('{n} answer', '{n} answers', s.hypotheses.length)
        : tn('{n} hypothesis', '{n} hypotheses', s.hypotheses.length)),
    s.read_aloud && tn('{n} line read aloud', '{n} lines read aloud', s.read_aloud),
    s.dictated && tn('{n} line written in dictation', '{n} lines written in dictation', s.dictated)
  ].filter(Boolean);
  const grades = GRADE();
  const chips = s.items
    .map((it) => {
      const [cls, label] = grades[it.grade] || grades[1];
      return `<span class="tag ${cls}" title="${escapeHtml(`${label}${it.retrieved ? `, ${t('after an interval')}` : ''}${it.spoken ? `, ${t('said aloud')}` : ''}`)}">${formHtml(it.text, dir, 'text-[15px]')}${it.retrieved ? '<span aria-hidden="true">↺</span>' : ''}</span>`;
    })
    .join(' ');
  const hyps = s.hypotheses
    .map((h) => `<blockquote class="youq !py-2 !px-3 small">“${escapeHtml(h)}”</blockquote>`)
    .join('');
  return `<li class="py-3 flex flex-col gap-2">
    <p class="small"><span class="font-medium">${MODES()[s.mode] || s.mode}</span>${
      topicTitle ? ` · <button data-m="topic" data-id="${s.topic_id}" class="hover:text-[var(--accent)]">${escapeHtml(topicTitle)}</button>` : ''
    } · <span class="muted">${escapeHtml(dateTime(s.started_at))} · ${parts.join(' · ') || t('no answers')}</span>${
      s.closed
        ? ` · <button data-m="closing" data-id="${escapeHtml(s.id)}" class="link">${t('See the wrap-up')}</button>`
        : s.active
          ? ` · <span class="muted">${t('in progress')}</span> <button data-m="session" data-id="${escapeHtml(s.id)}" class="link">${t('Resume')}</button>`
          : ''
    }</p>
    ${chips ? `<p class="flex flex-wrap gap-1.5">${chips}</p>` : ''}
    ${hyps}
  </li>`;
}

// ---------------------------------------------------------------- a tabela das evidências

const COLS = ['presented', 'aided', 'demonstrated', 'retrieved'];

/** As sessões que sustentam cada estado (as datas da tabela; no mapa, `hypotheses` vem contado). */
export function sessionsFor(tp) {
  const asc = [...(tp.sessions || [])].sort((a, b) => a.started_at.localeCompare(b.started_at));
  const c = (s) => s.counts;
  const open = (s) => (Array.isArray(s.hypotheses) ? s.hypotheses.length : s.hypotheses || 0);
  return {
    presented: asc.slice(0, 1),
    aided: asc.filter((s) => c(s).hint || c(s).wrong || open(s) || s.read_aloud || s.dictated),
    demonstrated: asc.filter((s) => c(s).first),
    retrieved: asc.filter((s) => c(s).retrieved)
  };
}

export function dateLink(s) {
  const label = escapeHtml(shortDate(s.started_at));
  const m = s.closed ? 'closing' : s.active ? 'session' : '';
  return m
    ? `<button data-m="${m}" data-id="${escapeHtml(s.id)}" class="ref !text-ink2 underline decoration-[var(--rule2)] underline-offset-[3px] hover:!text-[var(--accent)] mr-2">${label}</button>`
    : `<span class="ref !text-ink2 mr-2">${label}</span>`;
}

function cell(tp, key, list) {
  if (list.length) return list.slice(-3).map(dateLink).join('') + (list.length > 3 ? `<span class="ref">+${list.length - 3}</span>` : '');
  if (key === 'retrieved' && (tp.due || tp.next_due))
    return `<span class="ref">${tp.due ? escapeHtml(t('{n} to review now', { n: tp.due })) : escapeHtml(t('due {when}', { when: shortDate(tp.next_due) }))}</span>`;
  return '<span class="ref" aria-label="—">—</span>';
}

function topicRow(tp, open) {
  const dir = tp.language.dir || 'ltr';
  const per = sessionsFor(tp);
  const states = STATES();
  const sel = open ? ' bg-sunk' : '';
  const cells = COLS.map(
    (k) => `<div class="mt-cell${sel}"><span class="md:hidden eyebrow block mb-1">${escapeHtml(states[k].label)}</span>${cell(tp, k, per[k])}</div>`
  ).join('');
  const detail = open
    ? `<div class="mt-detail${sel}">
        <div class="bg-raised rounded-lg p-4 flex flex-col gap-2">
          <div class="flex flex-wrap items-center justify-between gap-3">
            ${stateBadge(tp.state)}
            <button data-m="topic" data-id="${tp.topic_id}" class="btn quiet sm !px-0">${t('Open the topic')}</button>
          </div>
          <p class="small ink2">${escapeHtml(why(tp))}</p>
          ${tp.sessions.length ? `<p class="eyebrow mt-2">${tn('Evidence: {n} session', 'Evidence: {n} sessions', tp.sessions.length)}</p>
          <ul class="divide-y divide-[var(--rule)]">${tp.sessions.map((s) => sessionRow(s, dir)).join('')}</ul>` : ''}
        </div>
      </div>`
    : '';
  return `<div class="mt-item${sel}">
      <button data-m="row" data-id="${tp.topic_id}" aria-expanded="${open}" class="text-left w-full group">
        <span class="block font-medium group-hover:text-[var(--accent)]" dir="auto">${escapeHtml(tp.title)}</span>
        <span class="block small muted">${stateBadge(tp.state, { bare: true })} ${tp.due ? `<span class="text-[var(--almost)]">${escapeHtml(t('{n} to review now', { n: tp.due }))}</span>` : ''}</span>
      </button>
    </div>${cells}${detail}`;
}

const view = { el: null, data: null, lang: '', open: null };

function renderMemory() {
  const { el, data } = view;
  const states = STATES();
  const langs = data.languages.filter((l) => !view.lang || l.language.code === view.lang);
  const filter =
    data.languages.length > 1
      ? `<div class="seg" role="group" aria-label="${escapeHtml(t('Language'))}">
          <button data-m="lang" data-id="" aria-pressed="${!view.lang}">${t('All')}</button>
          ${data.languages.map((l) => `<button data-m="lang" data-id="${escapeHtml(l.language.code)}" aria-pressed="${view.lang === l.language.code}">${escapeHtml(l.language.name)}</button>`).join('')}
        </div>`
      : '';
  const review = data.due
    ? `<div class="card p-5 flex flex-wrap items-center justify-between gap-4">
        <p>${tn('{n} example to review now, before it is forgotten.', '{n} examples to review now, before they are forgotten.', data.due, { n: `<span class="font-semibold">${data.due}</span>` })}</p>
        <button data-m="review" class="btn primary">${t('Review')}</button>
      </div>`
    : `<p class="small muted">${
        data.next_due
          ? `${t('Nothing to review now.')} ${t('The next review is {when}.', { when: escapeHtml(whenText(data.next_due)) })}`
          : t('Examples enter the spaced review after you practice them in a topic.')
      }</p>`;
  const head = `<div class="mt-head eyebrow">${t('Item')}</div>${COLS.map((k) => `<div class="mt-head">${evBadge(k, states[k].label)}</div>`).join('')}`;
  const body = langs
    .map(
      (l) => `<div class="mt-grp">
          <span class="eyebrow">${escapeHtml(l.language.name)}</span>
          <button data-m="language" data-id="${escapeHtml(l.language.code)}" class="link small">${t('Language profile')}</button>
        </div>
        ${l.topics.map((tp) => topicRow(tp, view.open === tp.topic_id)).join('')}`
    )
    .join('');
  el.innerHTML = `
    <div class="flex flex-col gap-7">
      <div class="flex flex-wrap gap-6 justify-between items-end">
        <div class="flex flex-col gap-2.5 max-w-[680px]">
          <h1 class="h1">${t('Memory')}</h1>
          <p class="ink2 text-[17px] leading-[26px]">${t('What you have met, practised, shown on your own and recalled later, with the sessions that show it. There is no overall level; each item has its own evidence.')}</p>
        </div>
        ${filter}
      </div>
      ${review}
      ${
        body
          ? `<div class="mt" role="table" aria-label="${escapeHtml(t('Evidence table'))}">${head}${body}</div>
             <p class="small muted">${t('Dates link to the session. “Due” is a suggestion for recall, not a deadline; nothing is lost if you skip it.')}</p>`
          : `<p>${t('There are no topics yet. {action} from your books.', { action: `<button data-m="home" class="link">${t('Build the first one')}</button>` })}</p>`
      }
      <details class="border-t border-rule pt-4">
        <summary class="small muted select-none">${t('How the states are defined')}</summary>
        <ul class="flex flex-col gap-2 mt-3">${Object.entries(states)
          .map(([k, s]) => `<li class="grid sm:grid-cols-[220px_minmax(0,1fr)] gap-x-4 gap-y-0.5 items-baseline">${evBadge(k, s.label)}<span class="small ink2">${escapeHtml(s.desc)}</span></li>`)
          .join('')}</ul>
        <p class="small muted mt-3 prose-w">${t('The exercises that form the form and classify by feature count as evidence of the phenomenon; the meaning exercise counts only in topics without them. Each example has its own review interval (FSRS), which grows with each right answer.')}</p>
      </details>
    </div>`;
}

export async function mountMemory(el, nav) {
  Object.assign(view, { el, data: null, open: null });
  el.innerHTML = `<p class="small muted">${t('Loading…')}</p>`;
  el.onclick = (e) => {
    const b = e.target.closest('[data-m]');
    if (!b) return;
    const m = b.dataset.m;
    if (m === 'row') {
      const id = Number(b.dataset.id);
      view.open = view.open === id ? null : id;
      renderMemory();
      el.querySelector(`[data-m="row"][data-id="${id}"]`)?.focus();
    } else if (m === 'lang') {
      view.lang = b.dataset.id;
      renderMemory();
    } else if (m === 'topic') nav.topic(Number(b.dataset.id));
    else if (m === 'closing') nav.closing(b.dataset.id);
    else if (m === 'session') nav.session(b.dataset.id);
    else if (m === 'language') nav.language(b.dataset.id);
    else if (m === 'review') nav.review();
    else if (m === 'home') nav.home();
  };
  try {
    view.data = await api('/api/memory');
  } catch (err) {
    el.innerHTML = `<div class="alert miss">${escapeHtml(err.message)}</div>`;
    return;
  }
  if (!view.data.languages.some((l) => l.language.code === view.lang)) view.lang = '';
  renderMemory();
}
