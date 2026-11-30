import { api } from '../api/client.js';
import { escapeHtml, glossHtml, itemChip, sourceChip, tutorMark, tutorText } from '../components/LinguisticDatum.js';
import { ICON, langTag } from '../components/ui.js';
import { openReader } from './reader.js';
import { stateBadge } from './memory.js';
import { whenText } from './practice.js';
import { clipButton } from '../components/AudioPlayer.js';
import { relDays, t, tn } from '../i18n/index.js';

/**
 * Temas: o estudante descreve um fenômeno; o servidor busca nos livros, extrai exemplos
 * conferidos na página e prepara a atividade de descoberta e os exercícios.
 *
 * - mountTopicsHome: lista dos temas de exploração (na Home; o tema novo nasce em start.js)
 * - mountTopic: página do tema (estado na memória, perguntas aos livros, exemplos com livro e
 *   página, ações)
 */

const STAGES = () => ({
  plan: t('Planning the search in the books'),
  ocr: t('Transcribing pages whose script is illegible in the PDF'),
  units: t('Extracting examples from the pages'),
  corpus: t('Looking for the examples in whole sentences (Language-DB-V1)'),
  extract: t("Reading the lesson's texts and vocabulary"),
  scope: t('Delimiting the topic'),
  check: t('Checking whether the examples belong to the topic'),
  activity: t('Preparing the discovery activity')
});

const btn = 'btn sm';
const btnPrimary = 'btn primary';

let pollTimer = null;

/** Acompanha a construção em andamento (de um tema, ou a que roda); chama onTick(job) até terminar. */
function watchJob(onTick, topicId = null) {
  clearTimeout(pollTimer);
  const tick = async () => {
    let job;
    try {
      job = await api(`/api/topics/job${topicId ? `?topic_id=${topicId}` : ''}`);
    } catch (err) {
      job = { running: false, error: err.message };
    }
    const alive = onTick(job);
    if (job.running && alive !== false) pollTimer = setTimeout(tick, 1500);
  };
  tick();
}

export function jobText(job) {
  if (!job?.running) return '';
  if (job.queued) return job.waiting_for ? t('Queued, after {task}…', { task: job.waiting_for }) : t('Queued…');
  const stage = STAGES()[job.stage] || t('Starting');
  const count = job.total ? ` · ${t('{i} of {n}', { i: Math.min(job.done + 1, job.total), n: job.total })}` : '';
  return `${stage}${count}…`;
}

// ---------------------------------------------------------------- Home

/** Os temas de exploração na Home (um tema novo nasce na configuração da sessão, em start.js). */
export async function mountTopicsHome(el, { onOpen }) {
  el.innerHTML = `
    <h2 class="hidden h3 mb-2">${t('Exploration topics')}</h2>
    <div id="topic-list" class="border-b border-rule empty:border-0"></div>`;
  const list = el.querySelector('#topic-list');

  const renderList = (topics, job) => {
    el.querySelector('h2').classList.toggle('hidden', !topics.length);
    list.innerHTML = topics
      .map((tp) => {
        const building = job?.running && job.topic_id === tp.id;
        const state = building
          ? `<span class="text-ink2">${escapeHtml(jobText(job))}</span>`
          : tp.status === 'new'
            ? `<span class="text-ink2">${t('queued…')}</span>`
          : tp.status === 'error'
            ? `<span class="text-[var(--miss)]">${t('could not be built')}</span>`
            : `${tn('{units} examples from {n} book', '{units} examples from {n} books', tp.books, { units: tp.units })}${tp.practiced_at ? ` · ${t('practiced {when}', { when: relDays(tp.practiced_at, 30) })}` : ''}`;
        return `
          <button data-topic="${tp.id}" class="w-full text-left grid grid-cols-1 sm:grid-cols-[110px_minmax(0,1fr)_auto] gap-x-4 gap-y-0.5 items-baseline py-3.5 border-t border-rule hover:text-[var(--accent)]">
            <span class="eyebrow">${escapeHtml(tp.language.name)}</span>
            <span class="font-medium" dir="auto">${escapeHtml(tp.title)}</span>
            <span class="small muted sm:text-right">${state}</span>
          </button>`;
      })
      .join('');
  };

  const refresh = async () => {
    let topics = [];
    try {
      topics = await api('/api/topics');
    } catch {
      list.innerHTML = '';
      return;
    }
    renderList(topics, null);
    if (topics.some((tp) => tp.status === 'building' || tp.status === 'new')) {
      watchJob((job) => {
        if (!document.body.contains(list)) return false;
        renderList(topics, job);
        if (!job.running) refresh();
      });
    }
  };
  refresh();

  list.addEventListener('click', (e) => {
    const b = e.target.closest('[data-topic]');
    if (b) onOpen(Number(b.dataset.topic));
  });
}

// ---------------------------------------------------------------- página do tema

const view = {
  el: null, id: null, topic: null, job: null, error: null, nav: null, showHidden: false,
  showDoubted: false, qa: [], asking: false, draft: '', listen: null, makingPath: false
};
let checkTimer = null;

export async function mountTopic(el, id, nav) {
  Object.assign(view, { el, id, nav, topic: null, job: null, error: null, showHidden: false, showDoubted: false, qa: [], asking: false, draft: '', listen: null, makingPath: false });
  el.innerHTML = `<p class="small muted">${t('Loading topic…')}</p>`;
  el.onclick = onClick;
  el.onsubmit = onSubmit;
  el.oninput = (e) => {
    if (e.target.id === 'ask-input') view.draft = e.target.value;
  };
  await load();
}

/** Pergunta livre: o servidor busca as páginas do tema e o modelo responde citando-as. */
async function onSubmit(e) {
  if (e.target.id !== 'ask-form') return;
  e.preventDefault();
  const question = view.draft.trim();
  if (!question || view.asking) return;
  view.asking = true;
  view.draft = '';
  view.qa.unshift({ question, answer: null, error: null });
  render();
  try {
    view.qa[0].answer = await api(`/api/topics/${view.id}/ask`, { method: 'POST', body: { question }, timeout: 240000 });
  } catch (err) {
    view.qa[0].error = err.message;
  }
  view.asking = false;
  if (view.el.dataset.topic === String(view.id)) render();
}

async function load() {
  try {
    view.topic = await api(`/api/topics/${view.id}`);
    view.error = null;
  } catch (err) {
    view.error = err.message;
  }
  render();
  watchCheck();
  if (view.topic?.status === 'ready') loadListening();
  if (view.topic && (view.topic.status === 'building' || view.topic.status === 'new')) {
    watchJob((job) => {
      if (!document.body.contains(view.el) || view.el.dataset.topic !== String(view.id)) return false;
      view.job = job;
      if (!job.running) {
        view.job = job.error ? job : null;
        load();
        return false;
      }
      renderProgress();
    }, view.id);
  }
}

/** Conferência dos exemplos de um tema já montado (tarefa da fila): recarrega o tema até ela acabar. */
function watchCheck() {
  clearTimeout(checkTimer);
  if (!view.topic?.check?.running) return;
  const id = view.id;
  checkTimer = setTimeout(async () => {
    if (!document.body.contains(view.el) || view.el.dataset.topic !== String(id)) return;
    try {
      view.topic = await api(`/api/topics/${id}`);
    } catch {
      return;
    }
    render();
    watchCheck();
  }, 1500);
}

// ---------------------------------------------------------------- escuta

const LISTEN_STAGES = () => ({
  model: t('Loading speech recognition'),
  transcribe: t('Transcribing the tracks'),
  search: t('Looking for the examples in the recordings')
});
let listenTimer = null;

function stillHere() {
  return document.body.contains(view.el) && view.el.dataset.topic === String(view.id);
}

/** Estado da escuta do tema; acompanha a preparação enquanto ela roda. */
async function loadListening() {
  clearTimeout(listenTimer);
  const id = view.id;
  let st;
  try {
    st = await api(`/api/topics/${id}/listening`);
  } catch {
    return;
  }
  if (!stillHere() || view.id !== id) return;
  const wasRunning = view.listen?.job?.running;
  view.listen = st;
  if (st.job?.running) {
    renderListening();
    listenTimer = setTimeout(loadListening, 1500);
  } else if (wasRunning) {
    load(); // trechos novos nos exemplos
  } else {
    renderListening();
  }
}

function listeningLine() {
  const l = view.listen;
  if (!l || !l.with_audio) return '';
  const job = l.job;
  let body;
  if (!l.available) {
    body = `<span>${t('Listening unavailable: {reason}.', { reason: escapeHtml(l.reason || '') })}</span>`;
  } else if (job?.running) {
    const count = job.total ? ` · ${t('{i} of {n}', { i: Math.min(job.done + 1, job.total), n: job.total })}` : '';
    const text = job.queued ? jobText(job) : `${LISTEN_STAGES()[job.stage] || t('Loading speech recognition')}${count}…`;
    body = `<span role="status">${escapeHtml(text)}</span>
      <button data-act="cancel-job" data-job="${job.id}" class="link">${t('cancel')}</button>`;
  } else {
    const missing = l.tracks - l.transcribed;
    const found = l.searched
      ? `<span>${tn('Recording excerpt found for {found} of {n} example from books with audio', 'Recording excerpt found for {found} of {n} examples from books with audio', l.with_audio, { found: l.with_clip })}${l.with_clip ? t(' · they enter practice as listening') : ''}.</span>`
      : `<span>${tn('{n} example comes from books with recordings.', '{n} examples come from books with recordings.', l.with_audio)}</span>`;
    const label = l.searched ? t('Update listening') : t('Prepare listening');
    const cost = missing
      ? ` (${tn('transcribe {n} track', 'transcribe {n} tracks', missing)})`
      : l.new_units
        ? ` (${tn('{n} new example', '{n} new examples', l.new_units)})`
        : '';
    const showButton = !l.searched || missing || l.new_units;
    body = `${found}${showButton ? ` <button data-act="listen" class="link">${label}${cost}</button>` : ''}
      ${job?.error ? `<span style="color: var(--miss)">${escapeHtml(job.error)}</span>` : ''}`;
  }
  return `<p id="topic-listening" class="small ink2 flex flex-wrap items-center gap-x-2 gap-y-1"><span class="inline-flex text-[var(--accent)]" aria-hidden="true">${ICON.audio}</span> ${body}</p>`;
}

function renderListening() {
  const line = view.el.querySelector('#topic-listening');
  const html = listeningLine();
  if (line) line.outerHTML = html || '<p id="topic-listening" hidden></p>';
}

async function onClick(e) {
  const b = e.target.closest('[data-act]');
  if (!b) return;
  const act = b.dataset.act;
  const topic = view.topic;
  if (act === 'back') return topic?.path ? view.nav.path(topic.path.id) : view.nav.home();
  if (act === 'read' || act === 'reread') {
    if (act === 'reread' && !confirm(t('Starting over ends the reading in progress (with a wrap-up of the answers you have already given) and starts another one.'))) return;
    b.disabled = true;
    return view.nav.read(topic.id, { restart: act === 'reread' }).catch((err) => {
      view.error = t('Could not open the reading: {error}', { error: err.message });
      render();
    });
  }
  if (act === 'retry' && topic.path) {
    // lição de percurso: prepara de novo pelas páginas da lição
    b.disabled = true;
    try {
      await api(`/api/paths/${topic.path.id}/lessons/${topic.path.lesson}`, { method: 'POST', body: { rebuild: true } });
      view.topic.status = 'building';
      view.job = { running: true };
      render();
      load();
    } catch (err) {
      view.error = err.message;
      render();
    }
    return;
  }
  if (act === 'discover' || act === 'restart') {
    if (act === 'restart' && !confirm(t('Starting over ends the investigation in progress (with a wrap-up of the answers you have already given) and starts another one.'))) return;
    b.disabled = true;
    return view.nav.discover(topic, { restart: act === 'restart' }).catch((err) => {
      view.error = t('Could not open the investigation: {error}', { error: err.message });
      render();
    });
  }
  if (act === 'cancel-job') {
    b.disabled = true;
    await api(`/api/jobs/${b.dataset.job}/cancel`, { method: 'POST', body: {} }).catch(() => null);
    return;
  }
  if (act === 'practice') return view.nav.practice(topic.id);
  if (act === 'open-path') return view.nav.path(Number(b.dataset.id));
  if (act === 'make-path') {
    view.error = null;
    view.makingPath = true;
    render();
    try {
      const p = await api('/api/paths', { method: 'POST', body: { topic_id: topic.id } });
      view.makingPath = false;
      return view.nav.path(p.id);
    } catch (err) {
      view.makingPath = false;
      view.error = t('Could not make the path: {error}', { error: err.message });
      return render();
    }
  }
  if (act === 'memory') return view.nav.memory();
  if (act === 'language') return view.nav.language(topic.language.code);
  if (act === 'source') {
    return openReader({
      materialId: Number(b.dataset.material),
      page: Number(b.dataset.page),
      terms: b.dataset.term ? [b.dataset.term] : []
    });
  }
  if (act === 'hide' || act === 'restore') {
    const unitId = Number(b.dataset.unit);
    const hidden = act === 'hide';
    await api(`/api/topics/${topic.id}/units/${unitId}`, { method: 'PATCH', body: { hidden } });
    const u = topic.units.find((x) => x.id === unitId);
    // restaurado, o exemplo fica confirmado como do tema (a conferência não o põe mais de lado)
    if (u) Object.assign(u, hidden ? { hidden } : { hidden, doubt: null, confirmed: true });
    return render();
  }
  if (act === 'check') {
    b.disabled = true;
    try {
      view.topic.check = await api(`/api/topics/${topic.id}/check`, { method: 'POST', body: {} });
      view.error = null;
    } catch (err) {
      view.error = t('Could not check the examples: {error}', { error: err.message });
    }
    render();
    return watchCheck();
  }
  if (act === 'toggle-doubted') {
    view.showDoubted = !view.showDoubted;
    return render();
  }
  if (act === 'listen') {
    b.disabled = true;
    try {
      await api(`/api/topics/${topic.id}/listening`, { method: 'POST', body: {} });
    } catch (err) {
      view.listen = { ...view.listen, job: { running: false, error: err.message } };
      return renderListening();
    }
    return loadListening();
  }
  if (act === 'toggle-hidden') {
    view.showHidden = !view.showHidden;
    return render();
  }
  if (act === 'more' || act === 'retry') {
    b.disabled = true;
    try {
      await api(`/api/topics/${topic.id}/build`, { method: 'POST', body: { max_pages: 8 } });
      view.topic.status = 'building';
      view.job = { running: true };
      render();
      load();
    } catch (err) {
      view.error = err.message;
      render();
    }
    return;
  }
  if (act === 'delete') {
    if (!confirm(t('Delete the topic “{title}” and its practice history?', { title: topic.title }))) return;
    await api(`/api/topics/${topic.id}`, { method: 'DELETE' }).catch(() => null);
    return view.nav.home();
  }
}

function cancelBuild() {
  return view.job?.id
    ? `<button data-act="cancel-job" data-job="${view.job.id}" class="link">${t('Cancel')}</button>`
    : '';
}

function renderProgress() {
  const line = view.el.querySelector('#topic-progress');
  if (line) line.textContent = jobText(view.job) || t('Building…');
  const cancel = view.el.querySelector('#topic-cancel');
  if (cancel && !cancel.firstElementChild) cancel.innerHTML = cancelBuild();
}

/** O chip da página de um exemplo (abre o leitor com a forma destacada). */
function sourceButton(u) {
  const s = u.source;
  if (!s?.material_id) return '';
  const term = u.evidence === 'translit' ? u.translit : u.text;
  return sourceChip(s, {
    short: Boolean(s.item),
    attrs: `data-act="source" data-material="${s.material_id}" data-page="${s.page}" data-term="${escapeHtml(term)}"`
  });
}

/** Uma forma na língua estudada: serifa, na escrita da língua (a árabe, maior e da direita). */
export function formHtml(text, dir, size = 'text-2xl', lang = '') {
  const l = lang ? ` lang="${escapeHtml(langTag(lang))}"` : '';
  return dir === 'rtl'
    ? `<span dir="rtl"${l} class="tl rtl-text ${size}">${escapeHtml(text)}</span>`
    : `<span dir="auto"${l} class="tl ${size} leading-snug">${escapeHtml(text)}</span>`;
}

function pageButton(p) {
  return sourceChip(p, { attrs: `data-act="source" data-material="${p.material_id}" data-page="${p.page}"` });
}

/** As evidências do tema (na coluna ao lado): o estado, a revisão e o caminho para a memória. */
function memoryLine(tp) {
  const m = tp.memory;
  if (!m) return '';
  const review = m.due
    ? `<button data-act="practice" class="btn sm self-start">${tn('{n} example to review', '{n} examples to review', m.due)}</button>`
    : m.next_due
      ? `<p class="small ink2">${t('next review {when}', { when: escapeHtml(whenText(m.next_due)) })}</p>`
      : '';
  return `<section class="flex flex-col gap-2.5">
    <h2 class="eyebrow">${t('Your evidence')}</h2>
    ${stateBadge(m.state)}
    ${review}
    <button data-act="memory" class="link small text-left">${t('See the evidence in Memory')}</button>
  </section>`;
}

function askSection() {
  const items = view.qa
    .map((x) => {
      const body = x.error
        ? `<div class="alert miss">${escapeHtml(x.error)}</div>`
        : !x.answer
          ? `<p class="small ink2" role="status">${t("Looking through the topic's pages…")}</p>`
          : `<div class="tutor flex flex-col gap-2">
              <div class="tutor-h">${tutorMark()}${t('Tutor · not verified')}</div>
              <p class="text-[15px] leading-[23px] whitespace-pre-line">${tutorText(x.answer.text)}</p>
              ${x.answer.sources?.length ? `<div class="flex flex-wrap items-center gap-2"><span class="small muted">${t('Pages consulted:')}</span> ${x.answer.sources.map(pageButton).join('')}</div>` : ''}
            </div>`;
      return `<li class="py-3 flex flex-col gap-2">
        <p class="youq !py-2.5 !px-3.5 small" dir="auto">${escapeHtml(x.question)}</p>
        ${body}
      </li>`;
    })
    .join('');
  return `<section class="flex flex-col gap-3" aria-labelledby="ask-h">
      <h2 id="ask-h" class="h3">${t('Ask the books')}</h2>
      <form id="ask-form" class="flex gap-2">
        <label for="ask-input" class="sr-only">${t('Ask the books')}</label>
        <input id="ask-input" type="text" autocomplete="off" dir="auto" value="${escapeHtml(view.draft)}"
          placeholder="${escapeHtml(t("A question about the phenomenon; the answer cites the topic's pages"))}" class="field flex-1 min-w-0" />
        <button type="submit" class="btn" ${view.asking ? 'disabled' : ''}>${view.asking ? t('Consulting…') : t('Ask')}</button>
      </form>
      ${items ? `<ul class="divide-y divide-[var(--rule)]">${items}</ul>` : ''}
    </section>`;
}

/** Um exemplo do tema: a forma (e a transliteração), a glosa e a tradução do tutor, a fonte. */
function unitRow(u, dir, hidden = false) {
  const lang = view.topic?.language.code || '';
  const rtl = dir === 'rtl';
  const rel = u.related
    ? `<p class="small ink2">${escapeHtml(u.related.label || t('base form'))}: ${formHtml(u.related.text, dir, 'text-[17px]', lang)}${
        u.related.translit && u.related.translit !== u.related.text ? ` <span class="tr">${escapeHtml(u.related.translit)}</span>` : ''
      }</p>`
    : '';
  const translit = u.translit && u.translit !== u.text ? `<span class="tr text-[15px]">${escapeHtml(u.translit)}</span>` : '';
  const evidence =
    u.evidence === 'translit' && rtl
      ? `<p class="small text-[var(--almost)]">${t('The page only gives the transliteration; the script was proposed by the model.')}</p>`
      : '';
  if (hidden) {
    return `<li class="grid grid-cols-1 md:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)_auto] gap-x-5 gap-y-2 items-center py-4 border-t border-rule">
      <div class="flex flex-col ${rtl ? 'md:items-end md:text-right' : ''}">${formHtml(u.text, dir, rtl ? 'text-[24px] !text-ink2' : 'text-[20px] !text-ink2', lang)}${translit}</div>
      <div class="flex flex-col gap-1.5">
        ${u.doubt ? `<p class="small"><span class="tag">${t('Reason')}</span> ${escapeHtml(u.doubt)}</p>` : `<p class="small muted">${t('Removed by you')}</p>`}
        ${sourceButton(u) ? `<div class="flex flex-wrap gap-2">${sourceButton(u)}</div>` : ''}
      </div>
      <button data-act="restore" data-unit="${u.id}" class="btn sm">${u.doubt ? t('Belongs to the topic') : t('Restore')}</button>
    </li>`;
  }
  const chips = [u.source?.item ? itemChip(u.source.item) : '', sourceButton(u)].filter(Boolean).join('');
  return `
    <li class="grid grid-cols-[minmax(0,1fr)_auto] md:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)_auto] gap-x-5 gap-y-2 items-start py-4 border-t border-rule">
      <div class="flex flex-col min-w-0 col-start-1 row-start-1 ${rtl ? 'md:items-end md:text-right' : ''}">
        ${formHtml(u.text, dir, rtl ? 'text-[27px]' : 'text-[22px]', lang)}
        ${translit}
        ${u.label ? `<span class="small muted">${escapeHtml(u.label)}</span>` : ''}
      </div>
      <div class="flex flex-col gap-1.5 min-w-0 md:pt-1.5 col-start-1 col-span-2 row-start-2 md:col-start-2 md:col-span-1 md:row-start-1">
        ${u.gloss ? `<p class="gl tut small" dir="ltr">${tutorMark()}${glossHtml(u.gloss)}</p>` : ''}
        ${u.translation ? `<p class="trn tut text-[15px]" dir="ltr">${u.gloss ? '' : tutorMark()}‘${escapeHtml(u.translation)}’</p>` : ''}
        ${rel}
        ${u.note ? `<p class="small" style="color: var(--tutor)">${escapeHtml(u.note)}</p>` : ''}
        ${evidence}
        ${chips ? `<div class="flex flex-wrap gap-2 mt-1">${chips}</div>` : ''}
      </div>
      <div class="flex items-center gap-1 md:pt-1 col-start-2 row-start-1 md:col-start-3">
        ${u.clip ? clipButton(u.clip, { compact: true }) : ''}
        <button data-act="hide" data-unit="${u.id}" class="btn quiet xs !text-ink3 hover:!text-[var(--miss)]">${t('Remove')}</button>
      </div>
    </li>`;
}

/** A conferência dos exemplos: em andamento, ou o convite para um tema montado antes dela. */
function checkLine(tp) {
  const job = tp.check;
  if (job?.running) {
    return `<p class="small ink2" role="status">${escapeHtml(jobText(job))}
      <button data-act="cancel-job" data-job="${job.id}" class="link ml-2">${t('Cancel')}</button></p>`;
  }
  const failed = job?.status === 'error' && job.error ? `<div class="alert miss">${t('The check failed: {error}', { error: escapeHtml(job.error) })}</div>` : '';
  if (tp.scope) return failed;
  return `${failed}<div class="note p-4 flex flex-col gap-2">
      <p class="small ink2">${t('This topic was built before the check existed: the tutor says which neighbouring phenomena are not part of the topic, and the code sets aside the examples the page shows under them.')}</p>
      <button data-act="check" class="${btn} self-start">${t('Check the examples')}</button>
    </div>`;
}

/** O alcance do tema: a forma de cada exemplo e os fenômenos vizinhos que ficam de fora. */
function scopeLine(tp) {
  const s = tp.scope;
  if (!s) return '';
  const out = (s.contrasts || []).map((c) => `${escapeHtml(c.label)} (${c.terms.map((x) => `“${escapeHtml(x)}”`).join(', ')})`);
  const base = s.base_label ? t(', next to the base form ({base})', { base: escapeHtml(s.base_label) }) : '';
  const outside = out.length ? ` ${t('Outside the topic: {list}.', { list: out.join('; ') })}` : '';
  return `<p class="small ink2">${t('Each example is {form}', { form: escapeHtml(s.form_label) })}${base}.${outside}</p>`;
}

/** As lições de percurso que apresentam este tema como um ponto de gramática (learn/lesson_points.py). */
function lessonsLine(tp) {
  const items = tp.in_lessons || [];
  if (!items.length) return '';
  return `<section class="flex flex-col gap-2">
    <h2 class="eyebrow">${t('In the lessons')}</h2>
    ${items
      .map(
        (x) => `<div class="flex flex-col gap-1.5"><p class="small">${t('Point of {lesson}, from the path {path}:', { lesson: escapeHtml(x.lesson_title), path: `<button data-act="open-path" data-id="${x.path_id}" class="link">${escapeHtml(x.path_title)}</button>` })}</p>
          ${sourceChip({ material_id: x.material_id, page: x.page, label: x.label, title: `“${x.heading}”` }, { attrs: `data-act="source" data-material="${x.material_id}" data-page="${x.page}" data-term="${escapeHtml(x.heading)}"` })}</div>`
      )
      .join('')}
  </section>`;
}

/** Os percursos de que o tema faz parte, ou o convite para fazer um a partir dele. */
function pathsLine(tp) {
  const steps = tp.in_paths || [];
  const own = steps.find((s) => s.origin);
  const others = steps.filter((s) => !s.origin);
  const parts = others.map(
    (s) => `<li class="small">${t('Step {i} of {n} of the path {path}', { i: s.n, n: s.total, path: `<button data-act="open-path" data-id="${s.id}" class="link">${escapeHtml(s.title)}</button>` })}</li>`
  );
  if (own) {
    parts.unshift(
      `<li class="small">${own.status === 'planning' ? t('A path from this topic is being planned:') : t('Path from this topic:')} <button data-act="open-path" data-id="${own.id}" class="link">${escapeHtml(own.status === 'planning' ? t('follow') : own.title)}</button></li>`
    );
  }
  if (!parts.length) return '';
  return `<section class="flex flex-col gap-2">
    <h2 class="eyebrow">${t('Paths')}</h2>
    <ul class="flex flex-col gap-1.5">${parts.join('')}</ul>
  </section>`;
}

/** As fontes do tema (na coluna ao lado): um chip por livro, com quantos exemplos deu. */
function sourcesAside(tp) {
  const list = tp.sources.filter((s) => s.units > 0);
  if (!list.length) return '';
  return `<section class="flex flex-col gap-2">
    <h2 class="eyebrow">${t('Sources')}</h2>
    ${list
      .map(
        (s) => `<button type="button" class="chip self-start" data-act="source" data-material="${s.material_id}" data-page="${s.page_list[0]}">${
          s.origin === 'ldb' ? ICON.db : ICON.lock
        }<span class="t">${escapeHtml(s.title)}</span><span class="lic">· ${tn('{n} ex.', '{n} ex.', s.units)}</span></button>`
      )
      .join('')}
  </section>`;
}

function render() {
  const el = view.el;
  el.dataset.topic = String(view.id);
  const tp = view.topic;
  if (!tp) {
    el.innerHTML = `<div class="max-w-[760px] flex flex-col gap-3"><div class="alert miss">${escapeHtml(view.error || t('Topic not found'))}</div>
      <button data-act="back" class="${btn} self-start">${t('Back')}</button></div>`;
    return;
  }
  const dir = tp.language.dir;
  const visible = tp.units.filter((u) => !u.hidden);
  const hidden = tp.units.filter((u) => u.hidden && !u.doubt); // removidos pelo estudante
  const doubted = tp.units.filter((u) => u.hidden && u.doubt); // postos de lado pela conferência
  const building = tp.status === 'building' || tp.status === 'new';
  const books = tp.sources.filter((s) => s.units > 0).length;
  const pagesRead = tp.sources.reduce((n, s) => n + s.pages, 0);
  const canPractice = visible.some((u) => u.related || u.translation);
  const lesson = tp.kind === 'lesson';

  // investigação em andamento (com respostas): retomar de onde parou, ou recomeçar
  const going = tp.session?.answer_count ? tp.session : null;
  const reading = tp.session;
  const investigate = lesson
    ? !tp.reading
      ? ''
      : reading
        ? `<button data-act="read" class="${btnPrimary}">${t('Resume reading')} <span class="font-normal opacity-80">· ${t('step {i} of {n}', { i: Math.min(reading.step_index + 1, reading.step_count), n: reading.step_count })}</span></button>
           <button data-act="reread" class="btn">${t('Start over')}</button>`
        : `<button data-act="read" class="${btnPrimary}">${t('Read the lesson')}</button>`
    : !(tp.discovery && visible.length >= 4)
    ? ''
    : going
      ? `<button data-act="discover" class="${btnPrimary}">${t('Resume the investigation')} <span class="font-normal opacity-80">· ${t('step {i} of {n}', { i: going.step_index + 1, n: going.step_count })}</span></button>
         <button data-act="restart" class="btn">${t('Start over')}</button>`
      : `<button data-act="discover" class="${btnPrimary}">${t('Investigate the phenomenon')}</button>`;
  const primaryElsewhere = Boolean(investigate);
  const makePath = !lesson && tp.status === 'ready' && !(tp.in_paths || []).some((s) => s.origin);
  const actions = building
    ? ''
    : `<div class="flex flex-wrap gap-3 mt-1.5">
        ${investigate}
        ${canPractice ? `<button data-act="practice" class="${primaryElsewhere ? 'btn' : btnPrimary}">${t('Practice')}</button>` : ''}
        ${makePath ? `<button data-act="make-path" class="btn" ${view.makingPath ? 'disabled' : ''} title="${escapeHtml(t('The tutor proposes what supports this topic and what comes next; each step is checked in the books.'))}">${view.makingPath ? t('Queueing the plan…') : t('Make a path from this topic')}</button>` : ''}
        ${lesson ? '' : `<button data-act="more" class="btn quiet">${t('Find more examples')}</button>`}
      </div>`;

  const status = building
    ? `<div class="card p-5 flex flex-col gap-2">
         <p class="small" id="topic-progress" role="status">${escapeHtml(jobText(view.job) || t('Building the topic…'))}</p>
         <div class="bar"><i style="width: 35%"></i></div>
         <p class="small muted">${t('You can leave this screen: the building continues on the server.')} <span id="topic-cancel">${cancelBuild()}</span></p>
       </div>`
    : tp.error
      ? `<div class="alert miss flex flex-col gap-2">
           <p>${escapeHtml(tp.error)}</p>
           ${tp.status === 'error' ? `<button data-act="retry" class="${btn} self-start">${t('Try again')}</button>` : ''}
         </div>`
      : '';

  const sources = tp.sources.length
    ? `<details>
        <summary class="small muted">${t('Pages consulted:')} ${tn('{pages} in {n} book', '{pages} in {n} books', tp.sources.length, { pages: pagesRead })} · ${t('searched for {queries}', { queries: tp.queries.map((q) => `“${escapeHtml(q)}”`).join(', ') })}</summary>
        <ul class="mt-3 flex flex-col gap-2">
          ${tp.sources
            .map(
              (s) => `<li class="flex flex-wrap items-center gap-1.5"><span class="small">${escapeHtml(s.title)}</span> ${s.page_list
                .map((p) => `<button type="button" data-act="source" data-material="${s.material_id}" data-page="${p}" class="chip">${t('p. {page}', { page: p })}</button>`)
                .join('')} <span class="small muted">(${tn('{n} example', '{n} examples', s.units)})</span></li>`
            )
            .join('')}
        </ul>
        <div class="mt-3">${scopeLine(tp)}</div>
      </details>`
    : '';

  const counts = !building && visible.length
    ? `<p class="small muted">${lesson ? tn('{n} word or expression from the lesson', '{n} words and expressions from the lesson', visible.length) : tn('{units} examples from {n} book', '{units} examples from {n} books', books, { units: visible.length })}${tp.attempts ? ` · ${tn('{n} answer recorded', '{n} answers recorded', tp.attempts)}` : ''}</p>`
    : '';

  el.innerHTML = `
    <div class="flex flex-wrap gap-x-14 gap-y-10 items-start">
      <div class="flex-[999_1_640px] min-w-0 flex flex-col gap-10">
        <div class="flex flex-col gap-3">
          <button data-act="back" class="small muted hover:text-[var(--accent)] self-start">← ${tp.path ? escapeHtml(tp.path.title) : t('Today')}</button>
          <p class="eyebrow"><button data-act="language" class="eyebrow hover:!text-[var(--accent)]">${escapeHtml(tp.language.name)}</button> · ${lesson ? t('lesson') : t('topic')}</p>
          <h1 class="h1 xl" dir="auto">${escapeHtml(tp.title)}</h1>
          ${
            tp.summary
              ? `<div class="tutor flex flex-col gap-1.5 max-w-[720px]">
                  <div class="tutor-h">${tutorMark()}${t("Tutor's summary · not verified")}</div>
                  <p class="text-[15px] leading-[23px]">${escapeHtml(tp.summary)}</p>
                </div>`
              : ''
          }
          ${counts}
          ${actions}
        </div>

        ${status}
        ${view.error ? `<div class="alert miss">${escapeHtml(view.error)}</div>` : ''}
        ${building || lesson || tp.status !== 'ready' ? '' : checkLine(tp)}
        ${building ? '' : listeningLine() || '<p id="topic-listening" hidden></p>'}

        ${
          visible.length
            ? `<section aria-labelledby="ex-h">
                <h2 id="ex-h" class="h2 mb-2">${lesson ? t("The lesson's vocabulary") : t('Verified examples')} <span class="muted font-normal">· ${visible.length}</span></h2>
                <ul class="border-b border-rule">${visible.map((u) => unitRow(u, dir)).join('')}</ul>
                <p class="small muted mt-2.5 prose-w">${t('The forms were found on the cited page by the code (verified); glosses, translations and notes come from the tutor.')}</p>
              </section>`
            : ''
        }

        ${
          doubted.length
            ? `<section aria-labelledby="sa-h" class="flex flex-col gap-2">
                <div class="flex flex-wrap justify-between items-baseline gap-4">
                  <h2 id="sa-h" class="h3">${t('Set aside by the check')} <span class="muted font-normal">· ${doubted.length}</span></h2>
                  <button data-act="toggle-doubted" class="link small" aria-expanded="${view.showDoubted}">${view.showDoubted ? t('Hide') : t('Show')}</button>
                </div>
                <p class="small ink2 prose-w">${t('The page does not show these as part of the topic: each one says why. They are not used in practice unless you say they belong to the topic.')}</p>
                ${view.showDoubted ? `<ul class="border-b border-rule">${doubted.map((u) => unitRow(u, dir, true)).join('')}</ul>` : ''}
              </section>`
            : ''
        }

        ${
          hidden.length
            ? `<section class="flex flex-col gap-1">
                <button data-act="toggle-hidden" class="small muted hover:text-[var(--accent)] self-start">${view.showHidden ? tn('Hide {n} removed example', 'Hide {n} removed examples', hidden.length) : tn('Show {n} removed example', 'Show {n} removed examples', hidden.length)}</button>
                ${view.showHidden ? `<ul class="border-b border-rule">${hidden.map((u) => unitRow(u, dir, true)).join('')}</ul>` : ''}
              </section>`
            : ''
        }

        ${!building && visible.length ? askSection() : ''}

        ${
          building
            ? ''
            : `<footer class="flex flex-col gap-3 border-t border-rule pt-4">
                ${sources}
                ${tp.model && visible.length ? `<p class="small muted prose-w">${tp.scope ? t('The forms were checked in the text of each page, and their relevance to the topic by the section of the page and by the label; glosses, translations and notes come from the model {model} and may contain errors — remove whatever is not useful.', { model: escapeHtml(tp.model) }) : t('The forms were checked in the text of each page; glosses, translations and notes come from the model {model} and may contain errors — remove whatever is not useful.', { model: escapeHtml(tp.model) })}</p>` : ''}
                ${lesson ? '' : `<button data-act="delete" class="small muted hover:text-[var(--miss)] self-start">${t('Delete topic')}</button>`}
              </footer>`
        }
      </div>

      <aside class="flex-[1_1_280px] flex flex-col gap-8 lg:pt-2" aria-label="${escapeHtml(t('About this topic'))}">
        ${!building && visible.length ? memoryLine(tp) : ''}
        ${lesson ? '' : lessonsLine(tp)}
        ${building || lesson ? '' : pathsLine(tp)}
        ${sourcesAside(tp)}
      </aside>
    </div>`;
}
