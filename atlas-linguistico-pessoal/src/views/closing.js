import { api } from '../api/client.js';
import { escapeHtml, tutorMark, tutorText } from '../components/LinguisticDatum.js';
import { ICON } from '../components/ui.js';
import { formHtml } from './topics.js';
import { whenText } from './practice.js';
import { dictationFacts, spokenFacts, spokenTokensHtml } from '../components/Recorder.js';
import { fmtDate, inText, t, tn } from '../i18n/index.js';

/**
 * Encerramento de uma sessão (investigação ou leitura de lição): o balanço do tutor (servidor:
 * atlas/learn/closing.py).
 *
 * Separa o que o estudante formulou do que só foi apresentado, aponta dificuldades e sugere
 * a próxima atividade. Cada item pode ser corrigido; a correção volta ao tutor nas próximas
 * sessões do tema. O balanço não conta como evidência: o mapa vem dos exercícios.
 */

const btn = 'btn sm';
const btnPrimary = 'btn primary';

const GROUPS = () => [
  ['discoveries', t('What the session worked on'), ''],
  ['demonstrated', t('You formulated'), t('Nothing formulated in your own words yet: the ideas came from hints or from the tutor.')],
  ['introduced', t('Presented, not yet formulated by you'), ''],
  ['difficulties', t('Difficulties observed'), t('No difficulty showed up in the answers.')]
];
/** De onde veio o que foi só apresentado (as chaves são do servidor). */
const VIA = () => ({
  pista: t('came from a hint'), // i18n-ok
  tutor: t("came from the tutor's feedback"),
  'síntese': t("came from the book's synthesis"), // i18n-ok
  glosa: t('came from a gloss looked up') // i18n-ok
});
const isReading = (s) => s?.mode === 'reading' && s.topic.path_id;

const st = { el: null, nav: null, id: null, session: null, editing: null, saving: false, error: null, poll: null };

export async function mountClosing(el, nav, { sessionId } = {}) {
  clearTimeout(st.poll);
  Object.assign(st, { el, nav, id: sessionId, session: null, editing: null, saving: false, error: null });
  el.dataset.closing = sessionId;
  el.onclick = onClick;
  el.onsubmit = onSubmit;
  el.innerHTML = `<p class="small ink2">${t('Opening the wrap-up…')}</p>`;
  await load();
}

/** Esta tela ainda é a que está aberta? (a navegação troca o dataset da raiz) */
const current = () => st.el?.dataset.closing === st.id;

/** Lê a sessão; enquanto o balanço está na fila ou sendo feito, mostra o andamento e lê de novo. */
async function load() {
  clearTimeout(st.poll);
  try {
    st.session = await api(`/api/sessions/${encodeURIComponent(st.id)}`);
    st.error = null;
  } catch (err) {
    st.error = err.message;
  }
  if (!current()) return;
  const s = st.session;
  if (s?.status === 'active') return st.nav.session(s.id, { replace: true });
  if (s?.status === 'closing') {
    st.el.innerHTML = waiting(s);
    st.poll = setTimeout(load, 2000);
    return;
  }
  render();
}

function waiting(s) {
  const n = s.answer_count;
  const j = s.job;
  const line = j?.queued
    ? `${j.waiting_for ? t('The wrap-up is queued, after {task}.', { task: escapeHtml(j.waiting_for) }) : t('The wrap-up is queued.')} ${t('You can leave this screen: it gets ready on its own and shows up in the map and in the language profile.')}`
    : tn('The tutor is reading your answer to write the wrap-up…', 'The tutor is reading your {n} answers to write the wrap-up…', n);
  return `<div class="max-w-[960px] flex flex-col gap-5">
    <header class="flex flex-col gap-2">
      <p class="eyebrow">${escapeHtml(s.topic.language.name)} · ${t('closing')}</p>
      <h1 class="h1 xl">${escapeHtml(s.topic.title)}</h1>
    </header>
    <div class="card p-5 flex flex-col gap-3">
      <p class="small ink2" role="status">${line}</p>
      <div class="bar"><i style="width: 35%"></i></div>
    </div>
    <div class="flex flex-wrap gap-2">
      <button data-go="back" class="${btn}">${isReading(s) ? t('Back to the path') : t('Back to the topic')}</button>
      ${j?.queued ? `<button data-go="cancel" class="${btn}">${t('End without a wrap-up')}</button>` : ''}
    </div>
  </div>`;
}

function itemHtml(group, it, i, dir) {
  const editing = st.editing === `${group}:${i}`;
  const meta = [];
  if (group === 'demonstrated') {
    meta.push(t('step {n}', { n: it.step + 1 }));
    if (it.aided) meta.push(`<span class="text-[var(--almost)]">${t('with the hint')}</span>`);
    if (it.quote) meta.push(t('you wrote “{text}”', { text: escapeHtml(it.quote) }));
    if (it.checked) meta.push(t('checked against the book'));
  }
  if (group === 'difficulties' && it.checked) {
    meta.push(t('checked against the book'));
  }
  const via = VIA()[it.via];
  if (group === 'introduced' && via) meta.push(via);
  const correction = it.correction
    ? `<p class="youq !py-2 !px-3 small mt-2"><span class="you-h block mb-0.5">${t('Your correction:')}</span>${escapeHtml(it.correction)}</p>`
    : '';
  const form = editing
    ? `<form data-c="${group}:${i}" class="mt-2 space-y-2">
        <textarea name="correction" rows="2" class="field sm"
          placeholder="${escapeHtml(t('What did the tutor get wrong?'))}">${escapeHtml(it.correction || '')}</textarea>
        <div class="flex gap-2">
          <button type="submit" class="btn sm primary" ${st.saving ? 'disabled' : ''}>${t('Save correction')}</button>
          <button type="button" data-c-cancel class="${btn}">${t('Cancel')}</button>
        </div>
      </form>`
    : `<button type="button" data-c-edit="${group}:${i}" class="fix">${ICON.pencil}${it.correction ? t('Edit your correction') : t('Correct the tutor')}</button>`;
  return `<li class="it">
    <div class="min-w-0 flex-1">
      <p class="text-[15px] leading-[23px]">${withForms(it.text, dir)}</p>
      ${meta.length ? `<p class="small muted mt-1">${meta.join(' · ')}</p>` : ''}
      ${correction}${editing ? form : ''}
    </div>
    ${editing ? '' : form}
  </li>`;
}

/** Texto do tutor com as formas em escrita da direita para a esquerda isoladas. */
function withForms(text, dir) {
  const html = tutorText(text); // o modelo marca formas com *itálico*
  if (dir !== 'rtl') return html;
  return html.replace(/[֐-ࣿיִ-ﻼ][֐-ࣿיִ-ﻼً-ٟ\s]*/g, (m) => {
    const form = m.trimEnd();
    return `<span dir="rtl" class="tl rtl-text text-[19px]">${form}</span>${m.slice(form.length)}`;
  });
}

function nextHtml(s, actions = '') {
  const n = s.next;
  const reading = isReading(s);
  const lesson = n.lesson
    ? [
        `${t('Next lesson: {title}.', { title: escapeHtml(n.lesson.title) })} ${n.lesson.reading ? t('It is already prepared.') : t("The tutor prepares it from the book's pages.")}`,
        'next-lesson',
        n.lesson.reading ? t('Read the next lesson') : t('Open the path')
      ]
    : null;
  const missing = n.missing
    ? ` ${tn('({n} right answer on the first try missing for “demonstrated”)', '({n} right answers on the first try missing for “demonstrated”)', n.missing)}`
    : '';
  const map = {
    review: [tn('{n} example from this topic is due for review now.', '{n} examples from this topic are due for review now.', n.due), 'review', t('Review')],
    practice: [
      reading
        ? `${t("Practice the lesson's vocabulary: writing the words without a hint is what counts as evidence of mastery")}${missing}. ${t('The reading records comprehension and writing, not mastery.')}`
        : `${t('Practice the topic: forming the forms without a hint is what counts as evidence of mastery')}${missing}. ${t('The investigation records the hypotheses, not mastery.')}`,
      'practice',
      t('Practice')
    ],
    wait: [
      `${reading ? t("You have already demonstrated the lesson's vocabulary.") : t('You have already demonstrated the phenomenon.')} ${n.next_due ? `${t('The next review is {when}.', { when: escapeHtml(whenText(n.next_due)) })} ` : ''}${t('Getting it right after an interval marks “retrieved”.')}`,
      'memory',
      t('See the map')
    ],
    expand: reading
      ? [t("This is the path's last lesson, and its vocabulary has already been retrieved after an interval."), 'back', t('Open the path')]
      : [t('The phenomenon has already been retrieved after an interval. Looking for more examples in the books widens the topic.'), 'topic', t('Open the topic')],
    lesson
  };
  const [text, act, label] = map[n.kind] || map.practice;
  // depois de uma leitura, a lição seguinte fica à mão mesmo quando a sugestão é praticar
  const also = lesson && n.kind !== 'lesson'
    ? `<p class="small muted">${t('Or go on to {title}: {action}', { title: escapeHtml(n.lesson.title), action: `<button data-go="next-lesson" class="link">${lesson[2].toLocaleLowerCase()} →</button>` })}</p>`
    : '';
  return `<section class="cl" aria-labelledby="cl-next">
    <h2 id="cl-next" class="h3">${t('Next step')}</h2>
    <div class="flex flex-col gap-3">
      <p class="text-[15px] leading-[23px] ink2">${text}</p>
      ${also}
      <div class="flex flex-wrap gap-3">
        <button data-go="${act}" class="${btnPrimary}">${label}</button>
        ${actions}
      </div>
    </div>
  </section>`;
}

function stepsHtml(s, open) {
  const dir = s.topic.language.dir;
  const rows = s.steps
    .map(
      (x) => `<li class="py-3 space-y-1.5">
        <p class="small muted"><span class="font-medium text-ink">${t('Step {n}', { n: x.index + 1 })} · ${escapeHtml(x.title)}</span>${
          x.forms.length ? ` · ${x.forms.map((f) => formHtml(f.text, dir, 'text-[17px]')).join(' ')}` : ''
        }</p>
        ${x.hints.length ? `<p class="small" style="color: var(--almost)">${t('Hints opened:')} ${x.hints.map(escapeHtml).join(' · ')}</p>` : ''}
        <blockquote class="youq !py-2.5 !px-3.5 small" dir="auto">${escapeHtml(x.answer)}</blockquote>
        ${
          x.checked?.length
            ? `<p class="small flex flex-wrap gap-x-3 gap-y-1 items-baseline"><span class="text-ink3">${t('In the book:')}</span>${x.checked
                .map(
                  (c) => `<span class="${c.found ? 'text-[var(--ok)]' : 'text-[var(--almost)]'}">${formHtml(c.text, dir, 'text-[17px]')}${
                    c.translit ? ` <span class="tr">${escapeHtml(c.translit)}</span>` : ''
                  } ${c.found ? `✓ ${t('in your prediction')}` : `✗ ${t('different from your prediction')}`}</span>`
                )
                .join('')}</p>`
            : ''
        }
        ${x.tutor ? `<p class="small" style="color: var(--tutor)">${tutorMark()}<strong class="font-medium">${t('Tutor:')}</strong> ${tutorText(x.tutor)}</p>` : ''}
      </li>`
    )
    .join('');
  return `<section class="cl" aria-labelledby="cl-answers">
    <h2 id="cl-answers" class="h3">${t('Your answers ({n})', { n: s.steps.length })}</h2>
    <details class="plain" ${open ? 'open' : ''}>
      <summary class="link small">${open ? t('Your answers, step by step') : t('Show your answers, step by step')}</summary>
      <ul class="divide-y divide-[var(--rule)] mt-1">${rows}</ul>
    </details>
  </section>`;
}

/** Leitura em voz alta: a última tentativa de cada linha, como o reconhecedor a entendeu. */
function spokenHtml(s) {
  const lines = [...(s.spoken || [])].sort((a, b) => a.text - b.text || a.line - b.line);
  if (!lines.length) return '';
  const rtl = s.topic.language.dir === 'rtl';
  return `<section class="cl" aria-labelledby="cl-aloud">
    <h2 id="cl-aloud" class="h3">${t('Reading aloud')} <span class="muted font-normal">· ${tn('{n} line', '{n} lines', lines.length)}</span></h2>
    <div>
    <ul class="divide-y divide-[var(--rule)] mt-1">${lines
      .map(
        (x) => `<li class="py-2 space-y-0.5">
          <p class="tl ${rtl ? 'rtl-text text-[22px]' : 'text-[19px]'}" dir="${rtl ? 'rtl' : 'ltr'}">${spokenTokensHtml(x)}</p>
          <p class="small muted">${t('text {i}, line {n}', { i: x.text + 1, n: x.line + 1 })} · ${escapeHtml(spokenFacts(x))}${x.tries > 1 ? ` · ${tn('{n} try', '{n} tries', x.tries)}` : ''}</p>
        </li>`
      )
      .join('')}</ul>
    <p class="small muted mt-2">${t('What the speech recognizer understood: a hint about pronunciation, not a grade. It does not count as evidence in the map.')}</p>
    </div>
  </section>`;
}

/** Ditado: a última tentativa de cada linha, palavra por palavra. */
function dictationHtml(s) {
  const lines = [...(s.dictation || [])].sort((a, b) => a.text - b.text || a.line - b.line);
  if (!lines.length) return '';
  const rtl = s.topic.language.dir === 'rtl';
  return `<section class="cl" aria-labelledby="cl-dict">
    <h2 id="cl-dict" class="h3">${t('Dictation')} <span class="muted font-normal">· ${tn('{n} line', '{n} lines', lines.length)}</span></h2>
    <div>
    <ul class="divide-y divide-[var(--rule)] mt-1">${lines
      .map(
        (x) => `<li class="py-2 space-y-0.5">
          <p class="tl ${rtl ? 'rtl-text text-[22px]' : 'text-[19px]'}" dir="${rtl ? 'rtl' : 'ltr'}">${spokenTokensHtml(x, { written: true })}</p>
          <p class="small muted">${t('text {i}, line {n}', { i: x.text + 1, n: x.line + 1 })} · ${escapeHtml(dictationFacts(x))}${x.tries > 1 ? ` · ${tn('{n} try', '{n} tries', x.tries)}` : ''} · ${t('you wrote “{text}”', { text: `<span dir="auto">${escapeHtml(x.answer)}</span>` })}</p>
        </li>`
      )
      .join('')}</ul>
    <p class="small muted mt-2">${t("The code compares what you wrote with the book's line. It is listening practice; it does not count as evidence in the map.")}</p>
    </div>
  </section>`;
}

function render() {
  const el = st.el;
  if (!st.session) {
    el.innerHTML = `<div class="max-w-[760px] flex flex-col gap-3">
      <div class="alert miss">${t('Could not make the wrap-up: {error}', { error: escapeHtml(st.error || t('session not found')) })}</div>
      <button data-go="home" class="${btn}">${t('Back to the start')}</button>
    </div>`;
    return;
  }
  const s = st.session;
  const dir = s.topic.language.dir;
  const sm = s.summary;
  const when = fmtDate(s.ended_at, { day: 'numeric', month: 'long' });
  const groups = sm
    ? GROUPS().map(([key, title, empty]) => {
        const items = sm[key] || [];
        if (!items.length && !empty) return '';
        return `<section class="cl" aria-labelledby="cl-${key}">
          <h2 id="cl-${key}" class="h3">${title}</h2>
          ${items.length ? `<ul>${items.map((it, i) => itemHtml(key, it, i, dir)).join('')}</ul>` : `<p class="small ink2 pt-1">${empty}</p>`}
        </section>`;
      }).join('')
    : `<p class="note p-4 small ink2">${
        s.error === 'Cancelada' // i18n-ok: valor do servidor
          ? `${t('Ended without a wrap-up.')} ${t('Your answers were recorded.')}`
          : s.error
          ? `${t('The tutor could not make the wrap-up ({error}).', { error: escapeHtml(s.error) })} ${t('Your answers were recorded.')}`
          : t('Without a model configured, the wrap-up only has the record of your answers.')
      }</p>`;
  const actions = `
        <button data-go="back" class="btn">${isReading(s) ? t('Back to the path') : t('Back to the topic')}</button>
        ${isReading(s) ? `<button data-go="topic" class="btn">${t("The lesson's vocabulary")}</button>` : ''}
        <button data-go="language" class="btn quiet">${t('{language} profile', { language: escapeHtml(inText(s.topic.language.name)) })}</button>
        <button data-go="memory" class="btn quiet">${t('Memory')}</button>`;
  el.innerHTML = `
    <div class="max-w-[960px] flex flex-col">
      <header class="flex flex-col gap-2 pb-8">
        <p class="eyebrow">
          <button data-go="language" class="eyebrow hover:!text-[var(--accent)]">${escapeHtml(s.topic.language.name)}</button> · ${t('closing')} · ${escapeHtml(when)}
        </p>
        <h1 class="h1 xl">${escapeHtml(s.topic.title)}</h1>
        <p class="ink2 prose-w">${t('A record of this session, not a score. If the tutor got something wrong, correct it here: the tutor takes your corrections into account in the next sessions.')}</p>
      </header>
      ${st.error ? `<div class="alert miss mb-4">${escapeHtml(st.error)}</div>` : ''}
      ${groups}
      ${s.steps?.length ? stepsHtml(s, !sm) : ''}
      ${spokenHtml(s)}
      ${dictationHtml(s)}
      ${nextHtml(s, actions)}
      ${sm ? `<p class="small muted border-t border-rule pt-4 prose-w">${tutorMark()}${t('Wrap-up made by {model}, from your answers and the hints you opened. It does not count as evidence in the map, which comes from the exercises.', { model: escapeHtml(s.model || t('the tutor')) })} ${isReading(s) ? t("Correcting an item teaches the tutor in this lesson's next sessions.") : t("Correcting an item teaches the tutor in the topic's next sessions.")}</p>` : ''}
    </div>`;
}

function onClick(e) {
  const go = e.target.closest('[data-go]')?.dataset.go;
  if (go) {
    const s = st.session;
    if (go === 'home') return st.nav.home();
    if (go === 'cancel' && s?.job) {
      // tira o balanço da fila: a sessão fica registrada só com as respostas
      return api(`/api/jobs/${s.job.id}/cancel`, { method: 'POST', body: {} }).then(load, load);
    }
    if (go === 'topic') return st.nav.topic(s.topic.id);
    if (go === 'back') return isReading(s) ? st.nav.path(s.topic.path_id) : st.nav.topic(s.topic.id);
    if (go === 'next-lesson') {
      const l = s.next?.lesson;
      if (!l) return;
      if (l.reading && l.topic_id) {
        return st.nav.read(l.topic_id).catch(() => st.nav.path(l.path_id));
      }
      return st.nav.path(l.path_id);
    }
    if (go === 'practice') return st.nav.practice(s.topic.id);
    if (go === 'review') return st.nav.review();
    if (go === 'memory') return st.nav.memory();
    if (go === 'language') return st.nav.language(s.topic.language.code);
  }
  const edit = e.target.closest('[data-c-edit]');
  if (edit) {
    st.editing = edit.dataset.cEdit;
    render();
    st.el.querySelector('form[data-c] textarea')?.focus();
    return;
  }
  if (e.target.closest('[data-c-cancel]')) {
    st.editing = null;
    render();
  }
}

async function onSubmit(e) {
  const form = e.target.closest('form[data-c]');
  if (!form) return;
  e.preventDefault();
  const [group, index] = form.dataset.c.split(':');
  st.saving = true;
  try {
    st.session = await api(`/api/sessions/${encodeURIComponent(st.session.id)}`, {
      method: 'PATCH',
      body: { group, index: Number(index), correction: form.correction.value }
    });
    st.editing = null;
    st.error = null;
  } catch (err) {
    st.error = t('Could not save the correction: {error}', { error: err.message });
  } finally {
    st.saving = false;
    render();
  }
}
