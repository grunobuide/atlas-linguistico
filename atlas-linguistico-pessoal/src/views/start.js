import { api } from '../api/client.js';
import { escapeHtml } from '../components/LinguisticDatum.js';
import { inText, t, tn } from '../i18n/index.js';
import { ICON } from '../components/ui.js';

/**
 * Configuração de sessão (na Home): língua (ou surpresa), modo, duração e um tema opcional em
 * linguagem natural. Nada é obrigatório: o servidor (atlas/learn/planner.py) propõe o que fazer,
 * com quanto tempo leva e por quê, e "Outra sugestão" percorre as alternativas. As escolhas ficam
 * lembradas neste navegador. Línguas com livros ainda não lidos aparecem em "Preparar".
 */

const PREFS = 'atlas.start';
const DEFAULTS = { lang: '', mode: '', minutes: 10 };
const MODES = () => [
  ['explore', t('explore')],
  ['progressive', t('follow a path')],
  ['', t('either')]
];
const DURATIONS = [5, 10, 20];
const modeLabel = (mode) => ({ explore: t('exploration'), progressive: t('progressive') })[mode];

const btnPrimary = 'btn primary lg';

const s = {
  el: null, nav: null, langs: [], prefs: { ...DEFAULTS }, request: '', plan: null, i: 0,
  seed: 0, error: null, typing: null, prep: null, starting: false, reqId: 0
};

function loadPrefs() {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(PREFS) || '{}') };
  } catch {
    return { ...DEFAULTS };
  }
}

function savePrefs() {
  try {
    localStorage.setItem(PREFS, JSON.stringify(s.prefs));
  } catch {
    /* sem armazenamento: as escolhas valem só agora */
  }
}

const alive = () => s.el && document.body.contains(s.el);

export async function mountStart(el, nav) {
  clearTimeout(s.typing);
  clearTimeout(s.prep);
  Object.assign(s, { el, nav, prefs: loadPrefs(), request: '', plan: null, i: 0, error: null, starting: false });
  s.seed = Math.floor(Math.random() * 1e9); // a cada visita, outra surpresa
  const radios = (name, list, cur) =>
    list.map(([v, label]) => `<label><input type="radio" name="${name}" value="${v}" class="sr-only" ${cur === v ? 'checked' : ''}><span>${label}</span></label>`).join('');
  el.innerHTML = `
    <form id="start-form" class="flex flex-col gap-10">
      <div class="card p-5 sm:p-7 flex flex-col gap-6">
        <div class="flex flex-wrap items-center gap-x-3.5 gap-y-3 text-[17px] sm:text-lg leading-7">
          <span>${t('I have')}</span>
          <div class="seg" role="radiogroup" aria-label="${escapeHtml(t('Duration'))}">${radios('start-minutes', DURATIONS.map((m) => [m, `${m} min`]), s.prefs.minutes)}</div>
          <span>${t('for')}</span>
          <label class="relative inline-flex items-center">
            <span class="sr-only">${t('Language')}</span>
            <select id="start-lang" class="field w-auto min-w-[180px] font-medium appearance-none pr-9"></select>
            <span class="absolute right-3 pointer-events-none text-ink2">${ICON.chevron}</span>
          </label>
          <span>${t("and I'd like to")}</span>
          <div class="seg" role="radiogroup" aria-label="${escapeHtml(t('Mode'))}">${radios('start-mode', MODES(), s.prefs.mode)}</div>
        </div>
        <div>
          <label class="lbl" for="start-request">${t('A topic, in your own words')} <span class="muted font-normal">${t('(optional)')}</span></label>
          <input id="start-request" type="text" autocomplete="off" maxlength="200" class="field"
            placeholder="${t('A phenomenon or subject, in your own words: broken plural, verb-second word order, family…')}" />
        </div>
      </div>
      <section id="start-plan" class="min-h-[9rem]" aria-live="polite">
        <p class="small muted">${t('Looking for something to do…')}</p>
      </section>
    </form>`;

  const form = el.querySelector('#start-form');
  form.addEventListener('change', (e) => {
    if (e.target.id === 'start-lang') s.prefs.lang = e.target.value;
    else if (e.target.name === 'start-mode') s.prefs.mode = e.target.value;
    else if (e.target.name === 'start-minutes') s.prefs.minutes = Number(e.target.value);
    else return;
    savePrefs();
    refresh();
  });
  form.addEventListener('input', (e) => {
    if (e.target.id !== 'start-request') return;
    s.request = e.target.value;
    clearTimeout(s.typing);
    s.typing = setTimeout(refresh, 500);
  });
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    clearTimeout(s.typing);
    if (s.request.trim() !== (s.plan?.request || '')) return refresh(); // Enter no tema: propõe antes de começar
    begin();
  });
  form.addEventListener('click', onClick);

  await loadLangs();
  refresh();
  const job = await api('/api/content/extract').catch(() => null);
  if (job?.running) watchPrep();
}

// ---------------------------------------------------------------- línguas e preparo

async function loadLangs() {
  try {
    const sum = await api('/api/catalog/summary');
    s.langs = sum.languages.filter((l) => l.code && (l.text_pages > 0 || (l.statuses?.ready || 0) > 0));
  } catch {
    s.langs = [];
  }
  if (!alive()) return;
  const ready = s.langs.filter((l) => l.text_pages > 0);
  const todo = s.langs.filter((l) => !(l.text_pages > 0));
  const opt = (v, label) => `<option value="${escapeHtml(v)}">${escapeHtml(label)}</option>`;
  const select = s.el.querySelector('#start-lang');
  select.innerHTML =
    opt('', t('Surprise')) +
    ready.map((l) => opt(l.code, l.name)).join('') +
    (todo.length
      ? `<optgroup label="${escapeHtml(t('Prepare (read the books)'))}">${todo
          .map((l) => opt(l.code, `${l.name} · ${tn('{n} book', '{n} books', l.statuses.ready)}`))
          .join('')}</optgroup>`
      : '');
  if (!s.langs.some((l) => l.code === s.prefs.lang)) s.prefs.lang = '';
  select.value = s.prefs.lang;
}

const toPrepare = () => {
  const l = s.langs.find((x) => x.code === s.prefs.lang);
  return l && !(l.text_pages > 0) ? l : null;
};

function prepHtml(l, job) {
  if (job?.running) {
    const count = job.total ? ` · ${t('{i} of {n}', { i: Math.min(job.done + 1, job.total), n: job.total })}` : '';
    return `<div class="card p-5 flex flex-col gap-2"><p class="small ink2">${t('Reading the books{count}… The text of each page becomes searchable, with its page number.', { count })}</p>
      <div class="bar"><i style="width: ${job.total ? Math.round((100 * job.done) / job.total) : 5}%"></i></div></div>`;
  }
  const n = l.statuses.ready;
  const name = escapeHtml(inText(l.name));
  return `<div class="note p-5 flex flex-col gap-2"><p class="h3">${t('The {language} books have not been read yet.', { language: name })}</p>
    <p class="small ink2 prose-w">${tn("Preparing extracts the text of {n} book with a text layer (scanned books are left for the reader's OCR); it takes a few minutes. After that, the language accepts sessions.", "Preparing extracts the text of {n} books with a text layer (scanned books are left for the reader's OCR); it takes a few minutes. After that, the language accepts sessions.", n)}</p>
    ${job?.error ? `<p class="small text-[var(--miss)]">${t('Preparation stopped: {error}', { error: escapeHtml(job.error) })}</p>` : ''}
    <button type="button" data-start="prepare" class="btn sm self-start mt-1">${t('Prepare {language}', { language: name })}</button></div>`;
}

function watchPrep() {
  clearTimeout(s.prep);
  const tick = async () => {
    if (!alive()) return;
    let job;
    try {
      job = await api('/api/content/extract');
    } catch (err) {
      job = { running: false, error: err.message };
    }
    const l = toPrepare();
    if (job.running) {
      if (l) planEl().innerHTML = prepHtml(l, job);
      s.prep = setTimeout(tick, 1500);
      return;
    }
    await loadLangs();
    if (job.error && toPrepare()) planEl().innerHTML = prepHtml(toPrepare(), job);
    else refresh();
  };
  tick();
}

// ---------------------------------------------------------------- proposta

const planEl = () => s.el.querySelector('#start-plan');

async function refresh() {
  if (!alive()) return;
  const l = toPrepare();
  if (l) {
    s.plan = null;
    planEl().innerHTML = prepHtml(l);
    return;
  }
  const id = ++s.reqId;
  try {
    const plan = await api('/api/plan', {
      params: { lang: s.prefs.lang, mode: s.prefs.mode, minutes: s.prefs.minutes, request: s.request.trim(), seed: s.seed }
    });
    if (id !== s.reqId || !alive()) return;
    Object.assign(s, { plan, i: 0, error: null });
  } catch (err) {
    if (id !== s.reqId || !alive()) return;
    Object.assign(s, { plan: null, error: err.message });
  }
  renderPlan();
}

function emptyText(plan) {
  if (!plan.languages.length) return t('No language has books read yet: pick one under “Prepare”.');
  if (plan.mode === 'progressive')
    return t('Nothing in progressive mode with these choices. Start a path in {paths}.', {
      paths: `<button type="button" data-start="paths" class="link">${t('Paths')}</button>`
    });
  return t('Nothing to suggest with these choices. Write a topic to build a new one.');
}

function renderPlan() {
  const el = planEl();
  if (s.error) {
    el.innerHTML = `<div class="alert miss">${escapeHtml(s.error)}</div>`;
    return;
  }
  const plan = s.plan;
  if (!plan) return;
  const opts = plan.options;
  if (!opts.length) {
    el.innerHTML = `<div class="note p-5"><p class="small ink2">${emptyText(plan)}</p></div>`;
    return;
  }
  const o = opts[s.i % opts.length];
  const long = o.minutes > plan.minutes * 1.4 ? t('Longer than the chosen duration; you can pause and pick up where you left off.') : '';
  const facts = [
    plan.surprise ? t('Surprise: {language}', { language: o.language.name }) : o.language.name,
    o.mode ? modeLabel(o.mode) : null,
    `≈ ${o.minutes} min`
  ].filter(Boolean);
  const n = opts.length;
  el.innerHTML = `<div class="flex flex-col gap-5">
      <p class="eyebrow">${[t('Suggested for you'), ...facts].map(escapeHtml).join(' · ')}</p>
      <div class="flex flex-wrap gap-x-8 gap-y-4 items-end justify-between">
        <div class="flex flex-col gap-1.5 min-w-0">
          <h2 class="text-[24px] leading-8 sm:text-[30px] sm:leading-[38px] font-semibold tracking-[-0.02em]"><span class="text-ink3">${escapeHtml(o.verb)}:</span> <span dir="auto">${escapeHtml(o.title)}</span></h2>
          ${o.context ? `<p class="small ink2">${escapeHtml(o.context)}</p>` : ''}
        </div>
        <div class="flex flex-wrap gap-3">
          <button type="submit" class="${btnPrimary}" ${o.blocked || s.starting ? 'disabled' : ''}>${s.starting ? t('Starting…') : t('Start · {n} min', { n: o.minutes })}</button>
          ${n > 1 ? `<button type="button" data-start="next" class="btn" title="${escapeHtml(t('{i} of {n}', { i: (s.i % n) + 1, n }))}">${t('Another suggestion')}</button>` : ''}
        </div>
      </div>
      <div class="grid grid-cols-1 sm:grid-cols-[120px_minmax(0,1fr)] gap-x-5 gap-y-1 sm:gap-y-2 pt-4 border-t border-rule">
        <p class="small muted">${t('Why this')}</p>
        <p class="small ink2 prose-w">${escapeHtml(o.why)}${long && o.kind !== 'new_topic' ? ` ${long}` : ''}</p>
        ${o.blocked ? `<p class="small muted">${t('Before starting')}</p><p class="small text-[var(--almost)]">${escapeHtml(o.blocked)}</p>` : ''}
      </div>
    </div>`;
}

async function onClick(e) {
  const b = e.target.closest('[data-start]');
  if (!b) return;
  const act = b.dataset.start;
  if (act === 'next') {
    s.i += 1;
    renderPlan();
  } else if (act === 'paths') {
    s.nav.paths();
  } else if (act === 'prepare') {
    b.disabled = true;
    try {
      await api('/api/content/extract', { method: 'POST', body: { langs: [s.prefs.lang] } });
      watchPrep();
    } catch (err) {
      planEl().innerHTML = `<p class="text-sm text-[var(--miss)]">${escapeHtml(err.message)}</p>`;
    }
  }
}

// ---------------------------------------------------------------- começar

async function begin() {
  const o = s.plan?.options[s.i % s.plan.options.length];
  if (!o || o.blocked || s.starting) return;
  s.starting = true;
  renderPlan();
  try {
    await run(o.action);
  } catch (err) {
    s.starting = false;
    if (!alive()) return;
    s.error = err.message;
    renderPlan();
    s.error = null;
  }
}

/** Executa a opção escolhida com as rotas de sempre (sessão, prática, revisão, lição, tema). */
async function run(a) {
  const nav = s.nav;
  const minutes = s.prefs.minutes;
  if (a.type === 'session') {
    const sess = await api(`/api/topics/${a.topic_id}/sessions`, { method: 'POST', body: { minutes } });
    return nav.resume(sess);
  }
  if (a.type === 'practice') return nav.practice(a.topic_id, { n: a.n });
  if (a.type === 'review') return nav.review({ n: a.n, lang: a.lang, kind: a.kind });
  if (a.type === 'open_topic') return nav.topic(a.topic_id);
  if (a.type === 'topic') {
    const r = await api('/api/topics', { method: 'POST', body: { lang: a.lang, request: a.request }, timeout: 30000 });
    return nav.topic(r.topic.id);
  }
  if (a.type === 'topic_path') {
    const p = await api('/api/paths', { method: 'POST', body: { topic_id: a.topic_id } });
    return nav.path(p.id); // o plano é feito na fila; o percurso mostra o andamento
  }
  if (a.type === 'step') {
    await api(`/api/paths/${a.path_id}/steps/${a.step}`, { method: 'POST', body: {} });
    return nav.path(a.path_id); // o tema do passo é montado na fila
  }
  if (a.type === 'point') {
    const r = await api(`/api/topics/${a.topic_id}/points/${a.n}`, { method: 'POST', body: {} });
    return nav.topic(r.topic_id); // o tema do ponto da lição é montado na fila; a página dele mostra o andamento
  }
  if (a.type === 'lesson' || a.type === 'path') {
    let pathId = a.path_id;
    let lesson = a.lesson;
    if (a.type === 'path') {
      const p = await api('/api/paths', { method: 'POST', body: { material_id: a.material_id } });
      pathId = p.id;
      lesson = p.current ?? p.lessons[0]?.n;
    }
    const r = await api(`/api/paths/${pathId}/lessons/${lesson}`, { method: 'POST', body: {} });
    if (!r.job && r.topic_id) return run({ type: 'session', topic_id: r.topic_id });
    return nav.path(pathId); // a lição é preparada na fila; o percurso mostra o andamento
  }
  throw new Error(t('Unknown option'));
}
