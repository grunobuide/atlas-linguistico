import { store } from './state/store.js';
import { escapeHtml } from './components/LinguisticDatum.js';
import { fetchAIConfig, saveAIConfig } from './ai/provider.js';
import { mountLibrary, librarySummaryLine, presetLibraryLang } from './views/library.js';
import { mountTopicsHome, mountTopic } from './views/topics.js';
import { mountPractice, whenText } from './views/practice.js';
import { mountMemory } from './views/memory.js';
import { mountMap } from './views/map.js';
import { mountSession } from './views/session.js';
import { mountClosing } from './views/closing.js';
import { mountLanguage } from './views/language.js';
import { mountPaths, mountPath } from './views/paths.js';
import { mountStart } from './views/start.js';
import { mountWelcome } from './views/welcome.js';
import { closeReader } from './views/reader.js';
import { api, offlineHint } from './api/client.js';
import { installAudio } from './components/AudioPlayer.js';
import { cancelRecording } from './components/Recorder.js';
import { LANGS, fmtDate, lang, setLang, t, tn, translateStatic } from './i18n/index.js';
import { THEMES, langTag, setTheme, theme } from './components/ui.js';

installAudio();
translateStatic();

// ------------------------------------------------------------------ rotas

/**
 * Cada tela tem um endereço (#/tema/12, #/investigacao/ID…): recarregar a página volta à mesma
 * tela, o Voltar do navegador funciona e dá para guardar o link de um tema. A prática e a revisão
 * aceitam o tamanho e os filtros escolhidos na configuração da sessão (#/revisar?n=8&lingua=ara).
 * [rota, padrão do caminho, caminho a partir dos parâmetros, parâmetros a partir do padrão]
 */
const ROUTES = [
  ['home', /^$/, () => ''],
  ['library', /^biblioteca$/, () => 'biblioteca'],
  ['memory', /^memoria$/, () => 'memoria'],
  ['map', /^mapa$/, () => 'mapa'],
  ['review', /^revisar$/, () => 'revisar'],
  ['topic', /^tema\/(\d+)$/, (p) => `tema/${p.topicId}`, (m) => ({ topicId: Number(m[1]) })], // i18n-ok: endereços
  ['practice', /^tema\/(\d+)\/praticar$/, (p) => `tema/${p.topicId}/praticar`, (m) => ({ topicId: Number(m[1]) })], // i18n-ok
  ['session', /^investigacao\/([\w-]+)$/, (p) => `investigacao/${p.sessionId}`, (m) => ({ sessionId: m[1] })],
  ['reading', /^leitura\/([\w-]+)$/, (p) => `leitura/${p.sessionId}`, (m) => ({ sessionId: m[1] })],
  ['paths', /^percursos$/, () => 'percursos'],
  ['path', /^percurso\/(\d+)$/, (p) => `percurso/${p.pathId}`, (m) => ({ pathId: Number(m[1]) })],
  ['closing', /^balanco\/([\w-]+)$/, (p) => `balanco/${p.sessionId}`, (m) => ({ sessionId: m[1] })],
  ['language', /^lingua\/([\w-]+)$/, (p) => `lingua/${p.langCode}`, (m) => ({ langCode: m[1] })],
  ['welcome', /^boas-vindas$/, () => 'boas-vindas']
];

function parseHash() {
  const [raw, qs = ''] = location.hash.replace(/^#\/?/, '').split('?');
  const path = decodeURIComponent(raw).replace(/\/+$/, '');
  const query = Object.fromEntries(new URLSearchParams(qs));
  for (const [route, pattern, , params] of ROUTES) {
    const m = path.match(pattern);
    if (m) return { route, params: { ...(params ? params(m) : {}), query } };
  }
  return { route: 'home', params: {} };
}

function hashFor(route, params) {
  const r = ROUTES.find(([name]) => name === route);
  const query = Object.entries(params.query || {}).filter(([, v]) => v !== undefined && v !== null && v !== '');
  return `#/${r ? r[2](params) : ''}${query.length ? `?${new URLSearchParams(query)}` : ''}`;
}

function show({ route, params }) {
  Object.assign(store, params);
  store.query = params.query || {};
  store.route = route;
  closeReader();
  window.scrollTo({ top: 0 });
  render();
}

function navigate(route, params = {}, { replace = false } = {}) {
  const hash = hashFor(route, params);
  if (location.hash === hash || (hash === '#/' && !location.hash)) return show({ route, params });
  if (replace) {
    history.replaceState(null, '', hash);
    return show({ route, params });
  }
  location.hash = hash; // o hashchange mostra a tela
}

window.addEventListener('hashchange', () => show(parseHash()));

/** Na revisão, os exemplos de que tipo de tema (no endereço, em português). */
const REVIEW_KIND = { phenomenon: 'temas', lesson: 'licoes' };

const topicNav = {
  home: () => navigate('home'),
  topic: (id) => navigate('topic', { topicId: id }),
  /** `n`: quantos exercícios (a configuração da sessão dimensiona pela duração). */
  practice: (id, { n } = {}) => navigate('practice', { topicId: id, query: { n } }),
  /** Sem argumentos: tudo o que venceu; com `lang`/`kind`, só os de uma língua ou de um tipo. */
  review: ({ n, lang, kind } = {}) => navigate('review', { query: { n, lingua: lang, tipo: REVIEW_KIND[kind] } }),
  memory: () => navigate('memory'),
  map: () => navigate('map'),
  discover: (topic, opts) => startInvestigation(topic.id, opts),
  session: (id, opts) => navigate('session', { sessionId: id }, opts),
  reading: (id, opts) => navigate('reading', { sessionId: id }, opts),
  /** Uma sessão em andamento, na tela do seu modo (investigação ou leitura). */
  resume: (s) => navigate(s.mode === 'reading' ? 'reading' : 'session', { sessionId: s.id }),
  read: (topicId, opts) => startReading(topicId, opts),
  paths: () => navigate('paths'),
  path: (id) => navigate('path', { pathId: id }),
  closing: (id, opts) => navigate('closing', { sessionId: id }, opts),
  language: (code) => navigate('language', { langCode: code }),
  library: (code) => {
    presetLibraryLang(code);
    navigate('library');
  }
};

/** O assistente da primeira vez: cada passo com o seu endereço (#/boas-vindas?passo=2). */
const welcomeNav = {
  home: () => navigate('home'),
  ai: (cfg) => {
    store.ai = cfg;
    updateTutorChip();
  },
  step: (n) => navigate('welcome', { query: { passo: n } })
};

/** Abre a investigação do tema: a que está em andamento, ou uma nova (`restart` encerra a atual). */
async function startInvestigation(topicId, { restart = false } = {}) {
  const s = await api(`/api/topics/${topicId}/sessions`, { method: 'POST', body: { restart } });
  navigate('session', { sessionId: s.id });
}

/** Abre a leitura da lição: a que está em andamento, ou uma nova. */
async function startReading(topicId, { restart = false } = {}) {
  const s = await api(`/api/topics/${topicId}/sessions`, { method: 'POST', body: { restart } });
  navigate('reading', { sessionId: s.id });
}

// ------------------------------------------------------------------ Home

function providerLabel() {
  if (!store.ai) return t('offline');
  const p = store.ai.providers.find((x) => x.id === store.ai.provider);
  return store.ai.provider === 'mock' ? 'mock' : `${p?.label || store.ai.provider} · ${store.ai.model}`;
}

/** O chip do tutor no cabeçalho: o modelo em uso e um ponto (verde quando há um modelo de verdade). */
function updateTutorChip() {
  const real = store.ai && store.ai.provider !== 'mock';
  document.getElementById('tutor-chip').textContent = `${t('Tutor')} · ${providerLabel()}`;
  document.getElementById('tutor-dot').style.background = real ? 'var(--ok)' : 'var(--ink3)';
}

/** O item do menu da tela atual (aria-current); no assistente da primeira vez, sem menu. */
const NAV_OF = { home: 'home', paths: 'paths', path: 'paths', memory: 'memory', review: 'memory', map: 'map', library: 'library' };
function updateNav() {
  const cur = NAV_OF[store.route];
  document.querySelector('header nav').style.display = store.route === 'welcome' ? 'none' : '';
  document.querySelectorAll('header nav [data-nav]').forEach((b) => {
    if (b.dataset.nav === cur) b.setAttribute('aria-current', 'page');
    else b.removeAttribute('aria-current');
  });
}

const homeItem = (last) => `flex justify-between gap-3 py-2.5 border-t border-rule text-left hover:text-[var(--accent)]${last ? ' border-b' : ''}`;

function renderHome() {
  const today = fmtDate(new Date().toISOString(), { weekday: 'long', day: 'numeric', month: 'long' });
  return `
    <div class="flex flex-wrap gap-x-16 gap-y-12">
      <div class="flex-[999_1_560px] min-w-0 flex flex-col gap-10">
        <div class="flex flex-col gap-2">
          <p class="eyebrow">${escapeHtml(today)}</p>
          <h1 class="h1 xl">${t('What shall we look at today?')}</h1>
        </div>
        <div id="home-start"></div>
        <section id="home-continue" class="hidden flex flex-col"></section>
        <section id="topics-home"></section>
      </div>

      <aside class="flex-[1_1_280px] flex flex-col gap-8 lg:pt-[72px]" aria-label="${escapeHtml(t('Also available'))}">
        <section id="home-review" class="hidden card p-[22px] flex flex-col gap-2.5"></section>
        <section id="home-paths" class="hidden flex flex-col"></section>
        <section id="home-langs" class="hidden flex flex-col"></section>
        <section class="flex flex-col gap-2">
          <h2 class="eyebrow">${t('Library')}</h2>
          <p id="home-library-line" class="small ink2">…</p>
          <button data-nav="library" class="link small text-left">${t('Open the library')}</button>
        </section>
      </aside>
    </div>
  `;
}

/** Sessões em andamento (investigações e leituras): continuar de onde parou. */
async function homeContinueLine() {
  const el = document.getElementById('home-continue');
  if (!el) return;
  let list;
  try {
    list = await api('/api/sessions');
  } catch {
    return;
  }
  if (!list.length || !document.body.contains(el)) return;
  const mode = (m) => (m === 'reading' ? t('reading') : t('exploration'));
  el.innerHTML = `<h2 class="h3 mb-2">${t('Pick up where you left off')}</h2>
    <div class="border-b border-rule">${list
      .slice(0, 3)
      .map(
        (s) => `<button data-session="${escapeHtml(s.id)}" data-mode="${escapeHtml(s.mode)}"
          class="w-full text-left grid grid-cols-1 sm:grid-cols-[110px_minmax(0,1fr)_auto] gap-x-4 gap-y-0.5 items-baseline py-3.5 border-t border-rule hover:text-[var(--accent)]">
          <span class="eyebrow">${escapeHtml(s.topic.language.name)}</span>
          <span class="font-medium" dir="auto">${escapeHtml(s.topic.title)}</span>
          <span class="small muted sm:text-right">${mode(s.mode)} · ${t('step {i} of {n}', { i: s.step_index + 1, n: s.step_count })}</span>
        </button>`
      )
      .join('')}</div>`;
  el.classList.remove('hidden');
  el.querySelectorAll('[data-session]').forEach((b) =>
    b.addEventListener('click', () => topicNav.resume({ id: b.dataset.session, mode: b.dataset.mode }))
  );
}

/** Percursos: a lição em que cada um está, ou o convite para começar um. */
async function homePathsLine() {
  const el = document.getElementById('home-paths');
  if (!el) return;
  let list;
  try {
    list = await api('/api/paths');
  } catch {
    return;
  }
  if (!document.body.contains(el)) return;
  el.innerHTML = list.length
    ? `<h2 class="eyebrow mb-2">${t('Paths')}</h2>
      ${list
        .slice(0, 3)
        .map((p, i, all) => {
          const cur = p.lesson;
          const topic = p.kind === 'topic';
          const title = cur && { title: escapeHtml(cur.title) };
          const what =
            topic && p.status === 'planning'
              ? t('planning the steps')
              : cur
                ? cur.session
                  ? t('Continue: {title}', title)
                  : p.read
                    ? topic
                      ? t('Next step: {title}', title)
                      : t('Next: {title}', title)
                    : t('Start: {title}', title)
                : topic
                  ? t('all steps investigated')
                  : t('all lessons read');
          return `<button data-path="${p.id}" class="${homeItem(i === all.length - 1)} flex-col !gap-0.5">
            <span class="small font-medium">${escapeHtml(p.title)}</span>
            <span class="small muted">${escapeHtml(p.language.name)} · ${what}</span></button>`;
        })
        .join('')}
      <button data-nav="paths" class="link small text-left mt-2">${t('All paths')}</button>`
    : `<h2 class="eyebrow mb-2">${t('Paths')}</h2>
      <p class="small ink2">${t('Follow a course book lesson by lesson, reading the texts with glosses.')}</p>
      <button data-nav="paths" class="link small text-left mt-2">${t('Start a path')}</button>`;
  el.classList.remove('hidden');
  el.querySelectorAll('[data-path]').forEach((b) => b.addEventListener('click', () => topicNav.path(Number(b.dataset.path))));
  el.querySelectorAll('[data-nav]').forEach((b) => b.addEventListener('click', () => navigate(b.dataset.nav)));
}

async function homeReviewLine() {
  const el = document.getElementById('home-review');
  if (!el) return;
  try {
    const m = await api('/api/memory');
    if (!m.due && !m.next_due) return;
    el.innerHTML = m.due
      ? `<p class="eyebrow">${t('Ready to recall')}</p>
         <p class="text-[15px] leading-[22px]">${tn('{n} example to review now', '{n} examples to review now', m.due)}</p>
         <button data-nav="review" class="btn sm self-start">${t('Review')}</button>`
      : `<p class="eyebrow">${t('Recall')}</p>
         <p class="text-[15px] leading-[22px]">${t('the next one is {when}', { when: escapeHtml(whenText(m.next_due)) })}</p>
         <button data-nav="memory" class="link small text-left">${t('Memory')}</button>`;
    el.classList.remove('hidden');
    el.querySelectorAll('[data-nav]').forEach((b) => b.addEventListener('click', () => navigate(b.dataset.nav)));
  } catch {
    /* servidor fora do ar: o cartão some */
  }
}

/** "Suas línguas": as línguas com temas ou objetivos, cada uma abrindo o seu perfil. */
async function homeLanguagesLine() {
  const el = document.getElementById('home-langs');
  if (!el) return;
  let langs;
  try {
    langs = await api('/api/languages');
  } catch {
    return;
  }
  if (!langs.length) return;
  el.innerHTML = `<h2 class="eyebrow mb-2">${t('Your languages')}</h2>${langs
    .map((l, i) => {
      const lg = l.language;
      const endo =
        lg.endonym && lg.endonym !== lg.name
          ? `<span class="tl tl-sm" lang="${escapeHtml(langTag(lg.code))}" ${lg.dir === 'rtl' ? 'dir="rtl"' : ''}>${escapeHtml(lg.endonym)}</span> <span class="small muted">${escapeHtml(lg.name)}</span>`
          : `<span class="font-medium">${escapeHtml(lg.name)}</span>`;
      return `<button data-lang="${escapeHtml(lg.code)}" class="${homeItem(i === langs.length - 1)} items-baseline">
        <span>${endo}</span><span class="small muted shrink-0">${l.topics ? tn('{n} topic', '{n} topics', l.topics) : ''}</span></button>`;
    })
    .join('')}`;
  el.classList.remove('hidden');
  el.querySelectorAll('[data-lang]').forEach((b) => b.addEventListener('click', () => topicNav.language(b.dataset.lang)));
}

function render() {
  const root = document.getElementById('app-root');
  updateNav();
  cancelRecording(); // trocar de tela não deixa o microfone aberto
  root.onclick = null;
  root.onsubmit = null;
  root.oninput = null;
  root.onkeydown = null;
  // as telas que consultam o servidor em ciclos param quando o seu marcador some
  delete root.dataset.topic;
  delete root.dataset.session;
  delete root.dataset.closing;
  delete root.dataset.path;
  delete root.dataset.paths;
  delete root.dataset.welcome;
  root.onchange = null;
  if (store.route === 'library') return mountLibrary(root);
  if (store.route === 'topic') return mountTopic(root, store.topicId, topicNav);
  const q = store.query || {};
  const n = Number(q.n) || undefined;
  if (store.route === 'practice') return mountPractice(root, store.topicId, topicNav, { n });
  if (store.route === 'welcome') return mountWelcome(root, welcomeNav, { step: q.passo });
  if (store.route === 'review') {
    const kind = Object.keys(REVIEW_KIND).find((k) => REVIEW_KIND[k] === q.tipo);
    return mountPractice(root, null, topicNav, { review: true, n, lang: q.lingua, kind });
  }
  if (store.route === 'memory') return mountMemory(root, topicNav);
  if (store.route === 'map') return mountMap(root, topicNav);
  if (store.route === 'session' || store.route === 'reading') return mountSession(root, store.sessionId, topicNav, { route: store.route });
  if (store.route === 'paths') return mountPaths(root, topicNav);
  if (store.route === 'path') return mountPath(root, store.pathId, topicNav);
  if (store.route === 'closing') return mountClosing(root, topicNav, { sessionId: store.sessionId });
  if (store.route === 'language') return mountLanguage(root, store.langCode, topicNav);

  root.innerHTML = renderHome();
  root.querySelectorAll('[data-nav]').forEach((b) => b.addEventListener('click', () => navigate(b.dataset.nav)));
  mountStart(document.getElementById('home-start'), topicNav);
  mountTopicsHome(document.getElementById('topics-home'), { onOpen: (id) => topicNav.topic(id) });
  librarySummaryLine().then((line) => {
    const el = document.getElementById('home-library-line');
    if (el) el.textContent = line;
  });
  homeContinueLine();
  homePathsLine();
  homeReviewLine();
  homeLanguagesLine();
}

// ------------------------------------------------------------------ cabeçalho e configurações

document.querySelectorAll('header [data-nav]').forEach((btn) => btn.addEventListener('click', () => navigate(btn.dataset.nav)));

const modal = document.getElementById('ai-modal');
const providerSelect = document.getElementById('ai-provider');
const modelInput = document.getElementById('ai-model');
const noteEl = document.getElementById('ai-note');
const uiLangSelect = document.getElementById('ui-lang');
const supportSelect = document.getElementById('support-lang');
let modalConfig = null;
let languages = null; // {ui_lang, support_lang} guardados no servidor

function syncProviderFields() {
  const p = modalConfig?.providers.find((x) => x.id === providerSelect.value);
  modelInput.value = p?.model || '';
  modelInput.disabled = providerSelect.value === 'mock';
  noteEl.textContent = p?.note || '';
}

const themeSelect = document.getElementById('ui-theme');
themeSelect.innerHTML = THEMES().map(([v, label]) => `<option value="${v}">${escapeHtml(label)}</option>`).join('');
themeSelect.value = theme();
themeSelect.addEventListener('change', () => setTheme(themeSelect.value)); // vale na hora

function fillLanguageSelects() {
  const options = LANGS.map((l) => `<option value="${l.code}">${escapeHtml(l.name)}</option>`).join('');
  uiLangSelect.innerHTML = options;
  supportSelect.innerHTML = `<option value="">${escapeHtml(t('Same as the interface'))}</option>${options}`;
  uiLangSelect.value = lang();
  supportSelect.value = languages?.support_lang || '';
  showSupportNote();
}

/** A troca da língua do tutor pôs na fila a tradução do que ele já escreveu. */
function showSupportNote() {
  const note = document.getElementById('support-note');
  note.textContent = languages?.translating
    ? t("The tutor's earlier texts are being translated into this language (in the queue, a few minutes). Until then they show in the language they were written in.")
    : '';
  note.classList.toggle('hidden', !languages?.translating);
}

/**
 * Troca a língua da interface. A página recarrega: o que já veio do servidor (tarefas na fila,
 * porquês do planejador, mensagens) foi escrito na língua anterior.
 */
function applyLang(code) {
  if (setLang(code)) location.reload();
}

document.getElementById('open-ai-modal').addEventListener('click', async () => {
  modal.classList.remove('hidden');
  fillLanguageSelects();
  api('/api/settings')
    .then((s) => {
      languages = s;
      showSupportNote();
    })
    .catch(() => {});
  modalConfig = await fetchAIConfig();
  if (!modalConfig) {
    providerSelect.innerHTML = '<option value="mock">Mock (offline)</option>';
    providerSelect.disabled = true;
    modelInput.disabled = true;
    noteEl.innerHTML = `${t('The Isogloss server is not running.')} ${offlineHint()}`;
    return;
  }
  providerSelect.disabled = false;
  providerSelect.innerHTML = modalConfig.providers
    .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}${p.configured ? '' : escapeHtml(t(' — not configured'))}</option>`)
    .join('');
  providerSelect.value = modalConfig.provider;
  syncProviderFields();
});
providerSelect.addEventListener('change', syncProviderFields);
document.getElementById('close-ai-modal').addEventListener('click', () => modal.classList.add('hidden'));
document.getElementById('open-welcome').addEventListener('click', () => {
  modal.classList.add('hidden');
  navigate('welcome');
});
document.getElementById('save-ai-config').addEventListener('click', async () => {
  const chosen = uiLangSelect.value;
  const before = languages?.support;
  try {
    // o modelo antes: a troca da língua do tutor só põe a tradução na fila com um modelo real
    if (modalConfig) store.ai = await saveAIConfig({ provider: providerSelect.value, model: modelInput.value.trim() });
    updateTutorChip();
    languages = await api('/api/settings', {
      method: 'PUT',
      body: { ui_lang: chosen, support_lang: supportSelect.value || null }
    });
    if (setLang(chosen)) return location.reload();
    if (languages.translating && languages.support !== before) {
      showSupportNote(); // fica aberto para o aviso; fechar segue normalmente
      render();
      return;
    }
    modal.classList.add('hidden');
    render();
  } catch (err) {
    if (err.offline) {
      // sem o servidor, a língua da interface vale só neste navegador
      modal.classList.add('hidden');
      applyLang(chosen);
      return;
    }
    noteEl.textContent = t('Could not save: {error}', { error: err.message });
  }
});

// a língua guardada no servidor vale também para este navegador
api('/api/settings')
  .then((s) => {
    languages = s;
    applyLang(s.ui_lang);
  })
  .catch(() => {});

fetchAIConfig().then((cfg) => {
  store.ai = cfg;
  updateTutorChip();
});

// na primeira vez (banco novo), a Home dá lugar ao assistente
api('/api/setup', { timeout: 5000 })
  .then((s) => (!s.done && parseHash().route === 'home' ? navigate('welcome', {}, { replace: true }) : show(parseHash())))
  .catch(() => show(parseHash()));
