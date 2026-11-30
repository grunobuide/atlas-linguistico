import { api } from '../api/client.js';
import { escapeHtml } from '../components/LinguisticDatum.js';
import { ICON } from '../components/ui.js';
import { stateBadge } from './memory.js';
import { openReader } from './reader.js';
import { t, tn } from '../i18n/index.js';

/**
 * Percursos (servidor: atlas/learn/paths.py, lessons.py e topic_paths.py): a aprendizagem
 * progressiva segue um livro de curso lição por lição, ou uma sequência de temas montada a partir
 * de um tema explorado.
 *
 * - curso: cada lição é lida numa sessão (textos com glosas, faixas do curso, perguntas de
 *   compreensão e uma escrita curta); o vocabulário da lição entra na memória.
 * - tema: o modelo propõe os passos (o que sustenta o tema, o tema, o que vem depois) e o servidor
 *   confere cada um nos livros; cada passo vira um tema, montado quando o estudante chega nele, e
 *   conta como feito quando a investigação dele é encerrada.
 *
 * - mountPaths: os percursos e a escolha de um livro para começar outro
 * - mountPath: as lições (ou os passos) de um percurso
 */

const btn = 'btn sm';
const btnPrimary = 'btn primary';
const btnOutline = 'btn sm';

const STAGES = () => ({
  ocr: t('Transcribing pages whose script is illegible in the PDF'),
  extract: t("Reading the lesson's texts and vocabulary"),
  activity: t('Translating the lines and preparing the questions')
});
const TOPIC_STAGES = () => ({
  plan: t('Planning the search in the books'),
  ocr: t('Transcribing pages whose script is illegible in the PDF'),
  units: t('Reading the pages and checking the examples'),
  check: t('Checking whether the examples belong to the topic'),
  activity: t('Preparing the investigation')
});
const PLAN_STAGES = () => ({
  plan: t('The tutor is proposing the steps'),
  check: t('Checking each step in the books')
});
const ROLE = () => ({ base: t('Base'), tema: t('The explored topic'), extensao: t('Extension') }); // i18n-ok: chaves do servidor
const CATEGORY = () => ({ curso: t('course'), leitura: t('reading'), escrita: t('writing') });

function jobLine(job, stages = STAGES()) {
  if (!job?.running) return '';
  if (job.queued) return job.waiting_for ? t('Queued, after {task}…', { task: job.waiting_for }) : t('Queued…');
  const stage = stages[job.stage] || t('Starting');
  const count = job.total > 1 ? ` · ${t('{i} of {n}', { i: Math.min(job.done + 1, job.total), n: job.total })}` : '';
  return `${stage}${count}…`;
}

// ---------------------------------------------------------------- lista de percursos

const L = { el: null, nav: null, paths: [], langs: [], lang: null, candidates: null, error: null, busy: false };

export async function mountPaths(el, nav) {
  Object.assign(L, { el, nav, error: null, busy: false, candidates: null });
  el.dataset.paths = '1';
  el.onclick = onListClick;
  el.onchange = (e) => {
    if (e.target.id === 'path-lang') {
      L.lang = e.target.value;
      loadCandidates();
    }
  };
  el.innerHTML = `<p class="small ink2">${t('Loading the paths…')}</p>`;
  try {
    const [paths, summary] = await Promise.all([api('/api/paths'), api('/api/catalog/summary')]);
    L.paths = paths;
    L.langs = summary.languages.filter((l) => l.code && l.text_pages > 0);
  } catch (err) {
    L.error = err.message;
  }
  if (!L.lang || !L.langs.some((l) => l.code === L.lang)) L.lang = L.paths[0]?.lang || L.langs[0]?.code || null;
  renderList();
  loadCandidates();
}

async function loadCandidates() {
  if (!L.lang) return;
  L.candidates = null;
  renderList();
  try {
    L.candidates = await api('/api/paths/candidates', { params: { lang: L.lang } });
  } catch (err) {
    L.candidates = [];
    L.error = err.message;
  }
  if (L.el?.dataset.paths) renderList();
}

function topicPathRow(p) {
  const cur = p.lesson;
  const next =
    p.status === 'planning'
      ? t('Planning…')
      : p.status === 'error'
        ? t('The plan failed')
        : cur
          ? cur.session
            ? t('Continue · {title}', { title: escapeHtml(cur.title) })
            : p.read
              ? t('Next step · {title}', { title: escapeHtml(cur.title) })
              : t('Start · {title}', { title: escapeHtml(cur.title) })
          : t('All steps investigated');
  return `<li class="py-3 flex flex-wrap items-baseline justify-between gap-2">
    <div class="min-w-0">
      <button data-p="open" data-id="${p.id}" class="h2 hover:text-[var(--accent)] text-left">${escapeHtml(p.title)}</button>
      <p class="small muted">${escapeHtml(p.language.name)} · ${t('from a topic')}${
        p.lessons ? ` · ${tn('{read} of {n} step investigated', '{read} of {n} steps investigated', p.lessons, { read: p.read })}` : ''
      }</p>
    </div>
    <button data-p="open" data-id="${p.id}" class="btn sm">${next}</button>
  </li>`;
}

function pathRow(p) {
  if (p.kind === 'topic') return topicPathRow(p);
  const cur = p.lesson;
  const next = cur
    ? cur.session
      ? t('Continue · {title}', { title: escapeHtml(cur.title) })
      : p.read
        ? t('Next · {title}', { title: escapeHtml(cur.title) })
        : t('Start · {title}', { title: escapeHtml(cur.title) })
    : t('All lessons read');
  return `<li class="py-3 flex flex-wrap items-baseline justify-between gap-2">
    <div class="min-w-0">
      <button data-p="open" data-id="${p.id}" class="h2 hover:text-[var(--accent)] text-left">${escapeHtml(p.title)}</button>
      <p class="small muted">${escapeHtml(p.language.name)} · ${tn('{read} of {n} lesson read', '{read} of {n} lessons read', p.lessons, { read: p.read })}</p>
    </div>
    <button data-p="open" data-id="${p.id}" class="btn sm">${next}</button>
  </li>`;
}

function candidatesHtml() {
  if (!L.langs.length) {
    return `<p class="small ink2">${t('No language has books with extracted text yet. Read the books in the Library first.')}</p>`;
  }
  const select = `<select id="path-lang" aria-label="${escapeHtml(t('Language'))}" class="field sm !w-auto">
    ${L.langs.map((l) => `<option value="${escapeHtml(l.code)}" ${l.code === L.lang ? 'selected' : ''}>${escapeHtml(l.name)}</option>`).join('')}
  </select>`;
  let body;
  if (L.candidates === null) body = `<p class="small ink2">${t('Looking for books with lessons…')}</p>`;
  else if (!L.candidates.length)
    body = `<p class="small ink2">${t('No book in this language has lessons that can be followed (a course with a table of contents or lesson titles in the text).')}</p>`;
  else
    body = `<ul class="divide-y divide-[var(--rule)]">${L.candidates
      .map(
        (c) => `<li class="py-2.5 flex flex-wrap items-center justify-between gap-2">
          <div class="min-w-0">
            <p class="text-sm font-medium">${escapeHtml(c.title)}</p>
            <p class="small muted">${escapeHtml(CATEGORY()[c.category] || c.category)} · ${tn('{n} lesson', '{n} lessons', c.lessons)} · ${tn('{n} page', '{n} pages', c.pages)}${
              c.tracks ? ` · ${tn('{n} audio track', '{n} audio tracks', c.tracks)}` : ''
            }</p>
          </div>
          ${
            c.path_id
              ? `<button data-p="open" data-id="${c.path_id}" class="${btn}">${t('Open the path')}</button>`
              : `<button data-p="create" data-id="${c.material_id}" class="${btnOutline}" ${L.busy ? 'disabled' : ''}>${t('Follow this book')}</button>`
          }
        </li>`
      )
      .join('')}</ul>`;
  return `<div class="space-y-3">
    <div class="flex flex-wrap items-center gap-3">${select}<span class="small muted">${t('Books you can follow lesson by lesson')}</span></div>
    ${body}
  </div>`;
}

function renderList() {
  const el = L.el;
  if (!el?.dataset.paths) return;
  el.innerHTML = `
    <div class="max-w-[860px] space-y-8">
      <header class="space-y-2">
        <h1 class="h1 xl">${t('Paths')}</h1>
        <p class="small ink2">${t('A path follows a course book lesson by lesson: read the texts with glosses on demand, listen to the tracks, answer comprehension questions and write a little. The vocabulary of each lesson enters spaced review.')}</p>
        <p class="small ink2">${t('A path can also start from a topic you have explored: the tutor proposes what supports it and what comes after it, and each step is checked in the books. Open the topic and choose “{action}”.', { action: t('Make a path from this topic') })}</p>
      </header>
      ${L.error ? `<div class="alert miss">${escapeHtml(L.error)}</div>` : ''}
      ${
        L.paths.length
          ? `<section><ul class="divide-y divide-[var(--rule)] border-y border-rule">${L.paths.map(pathRow).join('')}</ul></section>`
          : ''
      }
      <section class="space-y-3">
        <h2 class="eyebrow">${L.paths.length ? t('Start another path') : t('Start a path')}</h2>
        ${candidatesHtml()}
      </section>
    </div>`;
}

async function onListClick(e) {
  const b = e.target.closest('[data-p]');
  if (!b) return;
  if (b.dataset.p === 'open') return L.nav.path(Number(b.dataset.id));
  if (b.dataset.p === 'create') {
    L.busy = true;
    renderList();
    try {
      const p = await api('/api/paths', { method: 'POST', body: { material_id: Number(b.dataset.id) } });
      L.busy = false;
      return L.nav.path(p.id);
    } catch (err) {
      L.busy = false;
      L.error = t('Could not start the path: {error}', { error: err.message });
      renderList();
    }
  }
}

// ---------------------------------------------------------------- um percurso

const P = { el: null, nav: null, id: null, path: null, error: null, busy: null, poll: null };

export async function mountPath(el, id, nav) {
  clearTimeout(P.poll);
  Object.assign(P, { el, nav, id, path: null, error: null, busy: null });
  el.dataset.path = String(id);
  el.onclick = onPathClick;
  el.innerHTML = `<p class="small ink2">${t('Opening the path…')}</p>`;
  await loadPath();
}

const pathOpen = () => P.el?.dataset.path === String(P.id);

async function loadPath() {
  clearTimeout(P.poll);
  try {
    P.path = await api(`/api/paths/${P.id}`);
  } catch (err) {
    P.error = err.message;
  }
  if (!pathOpen()) return;
  renderPath();
  // uma lição (ou o plano, ou o tema de um passo) sendo preparada: acompanha até ficar pronta
  const p = P.path;
  const items = p?.kind === 'topic' ? p.steps : p?.lessons || [];
  if (p?.status === 'planning' || p?.job || items.some((x) => x.job || x.status === 'building')) P.poll = setTimeout(loadPath, 2000);
}

// ---------------------------------------------------------------- percurso a partir de um tema

function stepActions(x) {
  const busy = P.busy === x.n;
  if (x.job) {
    return `<div class="flex flex-wrap items-center gap-2">
      <span class="small ink2" role="status">${escapeHtml(jobLine(x.job, TOPIC_STAGES()))}</span>
      <button data-l="cancel" data-job="${x.job.id}" class="small muted hover:text-[var(--miss)]">${t('Cancel')}</button>
    </div>`;
  }
  if (x.status === 'building') return `<span class="small ink2" role="status">${t('Building the topic…')}</span>`;
  if (x.status === 'error') {
    return `<div class="space-y-1">
      <p class="text-xs text-[var(--miss)]">${escapeHtml(x.error || t('Building the topic failed'))}</p>
      <div class="flex flex-wrap gap-2">
        <button data-l="step" data-n="${x.n}" class="${btn}" ${busy ? 'disabled' : ''}>${t('Try again')}</button>
        <button data-l="topic" data-topic="${x.topic_id}" class="${btn}">${t('Open the topic')}</button>
      </div>
    </div>`;
  }
  if (x.status !== 'ready') {
    const current = x.n === P.path.current;
    return `<button data-l="step" data-n="${x.n}" class="${current ? btnPrimary : btnOutline}" ${busy ? 'disabled' : ''}>${busy ? t('Queueing…') : t('Build the topic')}</button>`;
  }
  const investigate = x.discovery
    ? x.session
      ? `<button data-l="investigate" data-topic="${x.topic_id}" class="${btnPrimary}">${t('Continue the investigation')} <span class="font-normal opacity-80">· ${t('step {i} of {n}', { i: Math.min(x.session.step_index + 1, x.session.step_count), n: x.session.step_count })}</span></button>`
      : `<button data-l="investigate" data-topic="${x.topic_id}" class="${x.investigated ? btnOutline : btnPrimary}" ${busy ? 'disabled' : ''}>${x.investigated ? t('Investigate again') : t('Investigate')}</button>`
    : '';
  return `<div class="flex flex-wrap items-center gap-2">
    ${investigate}
    ${x.units >= 3 && x.investigated ? `<button data-l="practice" data-topic="${x.topic_id}" class="${btn}">${t('Practice')}</button>` : ''}
    <button data-l="topic" data-topic="${x.topic_id}" class="${btn}">${x.discovery ? t('Examples ({n})', { n: x.units }) : t('Open the topic')}</button>
    ${x.discovery ? '' : `<span class="small muted">${t("too few examples to investigate: find more on the topic's page")}</span>`}
  </div>`;
}

function stepRow(x, current) {
  const ch = x.chapter;
  const meta = [
    x.pages ? `${tn('{n} page in the books', '{n} pages in the books', x.pages)}${x.books > 1 ? ` (${tn('{n} book', '{n} books', x.books)})` : ''}` : '',
    x.investigated ? (x.investigated === 1 ? t('investigated') : t('investigated {n} times', { n: x.investigated })) : '',
    x.due ? `<span class="text-[var(--almost)]">${tn('{n} example to review', '{n} examples to review', x.due)}</span>` : ''
  ].filter(Boolean);
  const isCurrent = x.n === current;
  const done = Boolean(x.investigated);
  return `<li class="st" id="step-${x.n}" ${isCurrent ? 'aria-current="step"' : ''}>
    <span class="route ${x.status === 'ready' ? '' : 'dash'}" aria-hidden="true"></span>
    <span class="st-dot ${isCurrent ? 'here' : done ? 'done' : ''}" aria-hidden="true"></span>
    <div class="pb-7 flex flex-col gap-2 min-w-0">
    <p class="eyebrow">${x.n} · ${ROLE()[x.role] || x.role}</p>
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <h2 class="h3">${escapeHtml(x.title)}</h2>
      ${x.state && (x.investigated || x.state !== 'presented') ? stateBadge(x.state) : ''}
    </div>
    ${x.why ? `<p class="small ink2">${escapeHtml(x.why)}</p>` : ''}
    <p class="small muted flex flex-wrap gap-x-3">${meta.map((m) => `<span>${m}</span>`).join('')}${
      ch
        ? `<button type="button" data-l="chapter" data-material="${ch.material_id}" data-page="${ch.page}" class="chip" title="${escapeHtml(ch.book)}">${ch.origin === 'ldb' ? ICON.db : ICON.lock}<span class="t">${escapeHtml(ch.title)} · ${t('p. {page}', { page: escapeHtml(ch.label) })}</span>${ICON.ext}</button>`
        : ''
    }</p>
    ${stepActions(x)}
    </div>
  </li>`;
}

function renderTopicPath(p) {
  const planning = p.status === 'planning';
  const status = planning
    ? `<div class="space-y-1">
        <p class="small ink2" role="status">${escapeHtml(jobLine(p.job, PLAN_STAGES()) || t('Planning the path…'))}</p>
        <p class="small muted">${t('The tutor proposes the steps and the server checks each one in the books. You can leave this screen: the plan continues on the server.')}${
          p.job ? ` <button data-l="cancel" data-job="${p.job.id}" class="hover:text-[var(--miss)] underline">${t('Cancel')}</button>` : ''
        }</p>
      </div>`
    : p.error
      ? `<div class="alert miss space-y-2">
          <p>${escapeHtml(p.error)}</p>
          ${p.origin ? `<button data-l="replan" class="${btn}">${p.steps.length ? t('Redo the plan') : t('Try again')}</button>` : ''}
        </div>`
      : '';
  const origin = p.origin
    ? `<button data-l="topic" data-topic="${p.origin.id}" class="link">${escapeHtml(p.origin.title)}</button>`
    : t('a deleted topic');
  return `
    <div class="max-w-[860px] space-y-6">
      <button data-l="paths" class="small muted hover:text-[var(--accent)]">← ${t('Paths')}</button>
      <header class="space-y-2 border-b border-rule pb-5">
        <p class="eyebrow"><button data-l="language" class="eyebrow hover:!text-[var(--accent)]">${escapeHtml(p.language.name)}</button> · ${t('path from a topic')}</p>
        <h1 class="h1 xl">${escapeHtml(p.title)}</h1>
        ${p.summary ? `<p class="text-ink3">${escapeHtml(p.summary)}</p>` : ''}
        <p class="small muted">${t('From {origin}', { origin })}${
          p.steps.length ? ` · ${tn('{read} of {n} step investigated', '{read} of {n} steps investigated', p.steps.length, { read: p.read })}` : ''
        }.${
          p.steps.length && p.model
            ? ` ${t('The steps were proposed by the model {model} and checked in the books: each one has pages that deal with it. Each step becomes a topic, built when you reach it.', { model: escapeHtml(p.model) })}`
            : ''
        }</p>
      </header>
      ${status}
      ${P.error ? `<div class="alert miss">${escapeHtml(P.error)}</div>` : ''}
      ${p.steps.length ? `<ol class="pt-2">${p.steps.map((x) => stepRow(x, p.current)).join('')}</ol>` : ''}
      <footer class="border-t border-rule pt-4 flex flex-wrap gap-4">
        ${p.steps.length && !planning && p.origin ? `<button data-l="replan" class="small muted hover:text-[var(--accent)]">${t('Redo the plan')}</button>` : ''}
        <button data-l="delete" class="small muted hover:text-[var(--miss)]">${t('Delete path')}</button>
      </footer>
    </div>`;
}

function lessonActions(x) {
  const busy = P.busy === x.n;
  if (x.job) {
    return `<div class="flex flex-wrap items-center gap-2">
      <span class="small ink2" role="status">${escapeHtml(jobLine(x.job))}</span>
      <button data-l="cancel" data-job="${x.job.id}" class="small muted hover:text-[var(--miss)]">${t('Cancel')}</button>
    </div>`;
  }
  if (x.status === 'building') return `<span class="small ink2" role="status">${t('Preparing…')}</span>`;
  if (x.status === 'error') {
    return `<div class="space-y-1">
      <p class="text-xs text-[var(--miss)]">${escapeHtml(x.error || t('Preparation failed'))}</p>
      <button data-l="prepare" data-n="${x.n}" data-rebuild="1" class="${btn}" ${busy ? 'disabled' : ''}>${t('Try again')}</button>
    </div>`;
  }
  if (x.status !== 'ready') {
    return `<button data-l="prepare" data-n="${x.n}" class="${btnOutline}" ${busy ? 'disabled' : ''}>${busy ? t('Queueing…') : t('Prepare the lesson')}</button>`;
  }
  const read = x.reading
    ? x.session
      ? `<button data-l="read" data-topic="${x.topic_id}" class="${btnPrimary}">${t('Continue reading')} <span class="font-normal opacity-80">· ${t('step {i} of {n}', { i: Math.min(x.session.step_index + 1, x.session.step_count), n: x.session.step_count })}</span></button>`
      : `<button data-l="read" data-topic="${x.topic_id}" class="${x.read ? btnOutline : btnPrimary}" ${busy ? 'disabled' : ''}>${x.read ? t('Read again') : t('Read the lesson')}</button>`
    : '';
  return `<div class="flex flex-wrap items-center gap-2">
    ${read}
    ${x.units ? `<button data-l="practice" data-topic="${x.topic_id}" class="${x.read ? btnPrimary : btn}">${t('Practice the vocabulary')}</button>` : ''}
    <button data-l="topic" data-topic="${x.topic_id}" class="${btn}">${t('Vocabulary')}${x.units ? ` (${x.units})` : ''}</button>
  </div>`;
}

function lessonRow(x, current) {
  const meta = [
    x.pages[0] === x.pages[1] ? `p. ${x.pages[0]}` : `pp. ${x.pages[0]}–${x.pages[1]}`,
    x.tracks ? tn('{n} track', '{n} tracks', x.tracks) : '',
    x.read ? (x.read === 1 ? t('read (lesson)') : t('read {n} times', { n: x.read })) : '',
    x.due ? `<span class="text-[var(--almost)]">${tn('{n} word to review', '{n} words to review', x.due)}</span>` : ''
  ].filter(Boolean);
  const isCurrent = x.n === current;
  return `<li class="st" id="lesson-${x.n}" ${isCurrent ? 'aria-current="step"' : ''}>
    <span class="route ${x.status === 'ready' ? '' : 'dash'}" aria-hidden="true"></span>
    <span class="st-dot ${isCurrent ? 'here' : x.read ? 'done' : ''}" aria-hidden="true"></span>
    <div class="pb-7 flex flex-col gap-2 min-w-0">
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <h2 class="h3">${escapeHtml(x.title)}</h2>
      ${x.state && x.read ? stateBadge(x.state) : ''}
    </div>
    <p class="small muted flex flex-wrap gap-x-3">${meta.map((m) => `<span>${m}</span>`).join('')}${
      P.path?.material ? `<button data-l="source" data-page="${x.pages[0]}" class="link">${t('open in the book ↗')}</button>` : ''
    }</p>
    ${
      (x.points || []).length
        ? `<p class="small muted flex flex-wrap gap-x-2 gap-y-0.5"><span>${t('Points:')}</span>${x.points
            .map((pt) =>
              pt.topic_id
                ? `<button data-l="topic" data-topic="${pt.topic_id}" class="link">${escapeHtml(pt.title)}${pt.investigated ? ' ✓' : ''}</button>`
                : `<span>${escapeHtml(pt.title)}</span>`
            )
            .join('<span aria-hidden="true">·</span>')}</p>`
        : ''
    }
    ${lessonActions(x)}
    </div>
  </li>`;
}

function renderPath() {
  const el = P.el;
  const p = P.path;
  if (!p) {
    el.innerHTML = `<div class="max-w-[860px] space-y-3">
      <p class="text-sm text-[var(--miss)]">${escapeHtml(P.error || t('Path not found'))}</p>
      <button data-l="paths" class="${btn}">${t('Paths')}</button>
    </div>`;
    return;
  }
  if (p.kind === 'topic') {
    el.innerHTML = renderTopicPath(p);
    return;
  }
  el.innerHTML = `
    <div class="max-w-[860px] space-y-6">
      <button data-l="paths" class="small muted hover:text-[var(--accent)]">← ${t('Paths')}</button>
      <header class="space-y-2 border-b border-rule pb-5">
        <p class="eyebrow"><button data-l="language" class="eyebrow hover:!text-[var(--accent)]">${escapeHtml(p.language.name)}</button> · ${t('path')}</p>
        <h1 class="h1 xl">${escapeHtml(p.title)}</h1>
        <p class="small muted">${tn('{read} of {n} lesson read', '{read} of {n} lessons read', p.lessons.length, { read: p.read })}. ${t("Preparing a lesson reads its pages in the book: the texts and the vocabulary are checked in the page's text; translations, questions and glosses come from the model.")}</p>
      </header>
      ${P.error ? `<div class="alert miss">${escapeHtml(P.error)}</div>` : ''}
      <ol class="pt-2">${p.lessons.map((x) => lessonRow(x, p.current)).join('')}</ol>
      <footer class="border-t border-rule pt-4">
        <button data-l="delete" class="small muted hover:text-[var(--miss)]">${t('Delete path')}</button>
      </footer>
    </div>`;
}

async function onPathClick(e) {
  const b = e.target.closest('[data-l]');
  if (!b) return;
  const act = b.dataset.l;
  const p = P.path;
  if (act === 'paths') return P.nav.paths();
  if (act === 'language') return P.nav.language(p.lang);
  if (act === 'topic') return P.nav.topic(Number(b.dataset.topic));
  if (act === 'practice') return P.nav.practice(Number(b.dataset.topic));
  if (act === 'source') {
    return openReader({ materialId: p.material.id, page: Number(b.dataset.page) });
  }
  if (act === 'chapter') {
    return openReader({ materialId: Number(b.dataset.material), page: Number(b.dataset.page) });
  }
  if (act === 'investigate') {
    try {
      return await P.nav.discover({ id: Number(b.dataset.topic) });
    } catch (err) {
      P.error = t('Could not open the investigation: {error}', { error: err.message });
      return renderPath();
    }
  }
  if (act === 'step') {
    const n = Number(b.dataset.n);
    P.busy = n;
    P.error = null;
    renderPath();
    try {
      await api(`/api/paths/${p.id}/steps/${n}`, { method: 'POST', body: {} });
    } catch (err) {
      P.error = t("Could not build the step's topic: {error}", { error: err.message });
    }
    P.busy = null;
    return loadPath();
  }
  if (act === 'replan') {
    if (p.steps.length && !confirm(t('Redoing the plan proposes the steps again. The topics already built still exist and return to the path if the step repeats.'))) return;
    P.error = null;
    try {
      await api(`/api/paths/${p.id}/plan`, { method: 'POST', body: {} });
    } catch (err) {
      P.error = t('Could not redo the plan: {error}', { error: err.message });
    }
    return loadPath();
  }
  if (act === 'read') {
    try {
      return await P.nav.read(Number(b.dataset.topic));
    } catch (err) {
      P.error = t('Could not open the reading: {error}', { error: err.message });
      return renderPath();
    }
  }
  if (act === 'prepare') {
    const n = Number(b.dataset.n);
    P.busy = n;
    P.error = null;
    renderPath();
    try {
      const r = await api(`/api/paths/${p.id}/lessons/${n}`, { method: 'POST', body: { rebuild: !!b.dataset.rebuild } });
      P.busy = null;
      if (!r.job && r.topic_id) return P.nav.read(r.topic_id); // já estava pronta
    } catch (err) {
      P.busy = null;
      P.error = t('Could not prepare the lesson: {error}', { error: err.message });
    }
    return loadPath();
  }
  if (act === 'cancel') {
    try {
      await api(`/api/jobs/${b.dataset.job}/cancel`, { method: 'POST', body: {} });
    } catch (err) {
      P.error = err.message;
    }
    return loadPath();
  }
  if (act === 'delete') {
    const what =
      p.kind === 'topic'
        ? t('The topics of the steps still exist, with their investigations and answers.')
        : t('The prepared lessons, the readings and the answers recorded in them are deleted.');
    if (!confirm(t('Delete the path “{title}”? {what}', { title: p.title, what }))) return;
    try {
      await api(`/api/paths/${p.id}`, { method: 'DELETE' });
      return P.nav.paths();
    } catch (err) {
      P.error = err.message;
      renderPath();
    }
  }
}
