/**
 * O assistente da primeira vez (Fase 19): a língua da interface, as línguas para estudar, o tutor
 * (Ollama neste computador ou uma chave de API), a biblioteca pessoal (opcional) e o Language-DB-V1.
 *
 * Cada passo tem o seu endereço (#/boas-vindas?passo=3): recarregar a página volta ao mesmo passo.
 * Tudo pode ser trocado depois em Configurações. As chaves vão para server/.env pelo servidor e
 * não voltam ao navegador: ele só fica sabendo se há uma chave.
 */

import { api } from '../api/client.js';
import { escapeHtml } from '../components/LinguisticDatum.js';
import { ICON, langTag } from '../components/ui.js';
import { LANGS, fmtNumber, lang, setLang, t, tn } from '../i18n/index.js';

const STEPS = () => [t('Interface'), t('Languages'), t('Tutor'), t('Your books'), t('Open collection')];

/** Os provedores, na ordem em que aparecem; `key`: pede chave; `url`: pede o endereço. */
const TUTORS = () => [
  {
    id: 'ollama',
    name: t('Ollama, on this computer'),
    desc: t('Free and private. Needs Ollama installed and a model downloaded (about 6 GB). Works without a graphics card, only more slowly.')
  },
  {
    id: 'anthropic',
    name: 'Anthropic Claude',
    desc: t('Best quality. Needs an API key from console.anthropic.com (paid per use).'),
    key: true,
    placeholder: 'sk-ant-…'
  },
  { id: 'gemini', name: 'Google Gemini', desc: t('Needs an API key from Google AI Studio.'), key: true },
  {
    id: 'openai_compat',
    name: t('OpenAI-compatible server'),
    desc: t('LM Studio, OpenRouter or another server that speaks the OpenAI API.'),
    key: true,
    url: true
  },
  { id: 'mock', name: t('No model for now'), desc: t('You can read and browse the open collection; the tutor stays quiet and topics cannot be built yet.') }
];

const w = { el: null, nav: null, step: 0, setup: null, chosen: null, tutor: null, ollama: null, test: null, look: null, busy: false, error: '' };

const alive = () => w.el && document.body.contains(w.el) && w.el.dataset.welcome === '1';

export async function mountWelcome(el, nav, { step = 1 } = {}) {
  w.el = el;
  w.nav = nav;
  w.step = Math.min(Math.max(Number(step) || 1, 1), STEPS().length);
  w.error = '';
  w.test = null;
  el.dataset.welcome = '1';
  el.innerHTML = `<p class="muted">${escapeHtml(t('Loading…'))}</p>`;
  try {
    w.setup = await api('/api/setup');
  } catch (err) {
    el.innerHTML = `<div class="alert miss max-w-[640px]">${escapeHtml(err.message)}</div>`;
    return;
  }
  w.chosen ??= new Set(w.setup.study_langs);
  w.tutor ??= w.setup.ai.provider === 'mock' ? 'ollama' : w.setup.ai.provider; // o local, de saída
  el.onclick = onClick;
  el.onchange = onChange;
  el.oninput = onInput;
  render();
  if (w.step === 3 && w.tutor === 'ollama') checkOllama();
  if (w.step === 5) watchLdb();
}

// ------------------------------------------------------------------ desenho

function render() {
  if (!alive()) return;
  const steps = STEPS();
  const body = [stepLang, stepStudy, stepTutor, stepLibrary, stepLdb][w.step - 1]();
  const last = w.step === steps.length;
  w.el.innerHTML = `<div class="max-w-[760px] mx-auto">
    <p class="eyebrow">${escapeHtml(t('First run · step {n} of {total}', { n: w.step, total: steps.length }))}</p>
    <ol class="flex flex-wrap gap-x-5 gap-y-1.5 mt-3 mb-8 small" aria-label="${escapeHtml(t('Steps'))}">${steps
      .map((name, i) => {
        const n = i + 1;
        const state = n < w.step ? 'done' : n === w.step ? 'here' : '';
        return `<li class="flex items-center gap-2 ${n === w.step ? 'font-semibold text-ink' : n < w.step ? 'ink2' : 'muted'}"${
          n === w.step ? ' aria-current="step"' : ''
        }><span class="st-dot ${state}" aria-hidden="true"></span>${escapeHtml(name)}</li>`;
      })
      .join('')}</ol>
    ${body}
    ${w.error ? `<div class="alert miss mt-6" role="alert">${escapeHtml(w.error)}</div>` : ''}
    <div class="flex flex-wrap items-center gap-3 mt-10 pt-6 border-t border-rule">
      ${w.step > 1 ? `<button type="button" class="btn" data-act="back">${escapeHtml(t('Back'))}</button>` : ''}
      <span class="flex-1"></span>
      ${w.step === 4 ? `<button type="button" class="btn quiet" data-act="skip">${escapeHtml(t('Skip'))}</button>` : ''}
      <button type="button" class="btn primary" data-act="next" ${w.busy || (w.step === 2 && !w.chosen.size) ? 'disabled' : ''}>${escapeHtml(
        last ? t('Start using Isogloss') : t('Continue')
      )}${ICON.arrow}</button>
    </div>
  </div>`;
}

const head = (title, text) =>
  `<h1 class="h1 xl">${escapeHtml(title)}</h1><p class="text-[17px] leading-relaxed ink2 mt-3 max-w-[62ch]">${text}</p>`;

function stepLang() {
  return `${head(
    t('Welcome to Isogloss'),
    escapeHtml(
      t(
        'Learn languages the way a linguist does: from examples in real texts, each one checked against its source, with a tutor that proposes and a memory built from what you show you can do. Five short steps; everything can be changed later in Settings.'
      )
    )
  )}
  <div class="mt-8">
    <p class="lbl" id="w-ui-label">${escapeHtml(t('Interface language'))}</p>
    <div class="seg" role="group" aria-labelledby="w-ui-label">${LANGS.map(
      (l) => `<button type="button" data-ui="${l.code}" aria-pressed="${l.code === lang()}">${escapeHtml(l.name)}</button>`
    ).join('')}</div>
  </div>`;
}

function stepStudy() {
  const langs = w.setup.languages;
  const item = (l) => {
    const on = w.chosen.has(l.code);
    const endo =
      l.endonym && l.endonym !== l.name
        ? `<span class="tl tl-sm" lang="${escapeHtml(langTag(l.code))}"${l.dir === 'rtl' ? ' dir="rtl"' : ''}>${escapeHtml(l.endonym)}</span> <span class="small muted">${escapeHtml(l.name)}</span>`
        : `<span class="font-medium">${escapeHtml(l.name)}</span>`;
    return `<label class="flex items-center gap-3 min-h-[52px] px-3 py-2 rounded-[6px] border cursor-pointer ${studyClass(on)}">
      <input type="checkbox" class="accent-[var(--accent)] w-4 h-4 shrink-0" data-study="${escapeHtml(l.code)}" ${on ? 'checked' : ''} />
      <span class="flex-1 min-w-0">${endo}</span>
      ${l.ldb ? `<span class="tag" title="${escapeHtml(t('Has material from the open collection'))}">${ICON.db}${escapeHtml(t('open'))}</span>` : ''}
    </label>`;
  };
  const open = langs.filter((l) => l.ldb);
  const rest = langs.filter((l) => !l.ldb);
  return `${head(
    t('Which languages do you want to study?'),
    escapeHtml(
      t(
        'Pick one or more. The ones marked “open” already have sentences, analysed treebanks and grammar articles from open sources; for the others, the material will be your own books.'
      )
    )
  )}
  <h2 class="eyebrow mt-8 mb-2">${escapeHtml(t('With the open collection'))}</h2>
  <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">${open.map(item).join('')}</div>
  <h2 class="eyebrow mt-6 mb-2">${escapeHtml(t('With your own books'))}</h2>
  <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">${rest.map(item).join('')}</div>
  <p id="w-count" class="small muted mt-3" aria-live="polite">${escapeHtml(countText())}</p>`;
}

const STUDY_ON = ['border-[var(--accent)]', 'bg-[var(--accent-soft)]'];
const STUDY_OFF = ['border-rule', 'bg-raised', 'hover:border-[var(--rule2)]'];
const studyClass = (on) => (on ? STUDY_ON : STUDY_OFF).join(' ');
const countText = () =>
  w.chosen.size ? tn('{n} language chosen', '{n} languages chosen', w.chosen.size) : t('Choose at least one language.');

function stepTutor() {
  const keys = w.setup.keys;
  const models = Object.fromEntries(w.setup.ai.providers.map((p) => [p.id, p.model]));
  const card = (p) => {
    const on = w.tutor === p.id;
    const saved = p.key && keys[p.id];
    return `<div class="rounded-[10px] border ${on ? 'border-[var(--accent)] bg-raised' : 'border-rule'}">
      <label class="flex items-start gap-3 p-4 cursor-pointer">
        <input type="radio" name="w-tutor" value="${p.id}" class="accent-[var(--accent)] w-4 h-4 mt-1 shrink-0" ${on ? 'checked' : ''} />
        <span class="min-w-0"><span class="font-semibold">${escapeHtml(p.name)}</span>${
          saved ? ` <span class="tag ok">${ICON.check}${escapeHtml(t('key saved'))}</span>` : ''
        }<span class="block small ink2 mt-0.5">${escapeHtml(p.desc)}</span></span>
      </label>
      ${on ? `<div class="px-4 pb-4 sm:pl-11 space-y-3">${tutorFields(p, models[p.id], saved)}</div>` : ''}
    </div>`;
  };
  const test = w.test
    ? w.test.running
      ? `<p class="small muted mt-4" aria-live="polite">${escapeHtml(t('Asking the tutor… The first answer takes longer, while the model loads.'))}</p>`
      : w.test.ok
        ? `<div class="alert ok mt-4" role="status">${escapeHtml(
            w.test.provider === 'mock'
              ? t('Saved. Without a model, the tutor stays quiet.')
              : t('The tutor answered in {s} s ({model}).', { s: fmtNumber(w.test.seconds), model: w.test.model })
          )}</div>`
        : `<div class="alert miss mt-4" role="alert"><strong>${escapeHtml(t('The tutor did not answer.'))}</strong> ${escapeHtml(w.test.error || '')}</div>`
    : '';
  return `${head(
    t('Who will be your tutor?'),
    escapeHtml(
      t(
        'The tutor is an AI model: it proposes explanations, glosses and exercises, and the code checks every example against its source. It can run on this computer or through an API key.'
      )
    )
  )}
  <div class="mt-8 space-y-2" role="radiogroup" aria-label="${escapeHtml(t('Tutor'))}">${TUTORS().map(card).join('')}</div>
  <div class="flex flex-wrap items-center gap-3 mt-4">
    <button type="button" class="btn" data-act="test" ${w.busy ? 'disabled' : ''}>${escapeHtml(t('Save and test'))}</button>
    <span class="small muted">${escapeHtml(t('Keys are kept in server/.env on this computer and never come back to the browser.'))}</span>
  </div>
  ${test}`;
}

function tutorFields(p, model, saved) {
  if (p.id === 'mock') return '';
  if (p.id === 'ollama') {
    const o = w.ollama;
    if (!o) return `<p class="small muted">${escapeHtml(t('Looking for Ollama…'))}</p>`;
    const cmd = (c) => `<code class="ref block px-3 py-2 rounded-[6px] bg-sunk select-all">${escapeHtml(c)}</code>`;
    if (!o.running) {
      return `<p class="small">${t('Ollama is not answering at {url}. Install it from {link}, then download the model:', {
        url: `<code class="ref">${escapeHtml(o.url)}</code>`,
        link: `<a class="link" href="https://ollama.com/download" target="_blank" rel="noopener">ollama.com${ICON.ext}</a>`
      })}</p>
      ${cmd(`ollama pull ${o.recommended}`)}
      <p class="small muted">${escapeHtml(t('Optional, for searching by meaning:'))}</p>${cmd(`ollama pull ${o.embed_model || 'bge-m3'}`)}
      <button type="button" class="btn sm" data-act="ollama">${ICON.retry}${escapeHtml(t('Check again'))}</button>`;
    }
    const list = o.models.length ? o.models : [o.recommended];
    const current = list.includes(model) ? model : o.has_recommended ? o.recommended : list[0];
    return `<p class="small flex items-center gap-1.5" style="color: var(--ok)">${ICON.check}${escapeHtml(tn('Ollama is running with {n} model.', 'Ollama is running with {n} models.', o.models.length))}</p>
      ${
        o.models.length
          ? `<div><label class="lbl" for="w-model">${escapeHtml(t('Model'))}</label>
        <select id="w-model" class="field">${list.map((m) => `<option ${m === current ? 'selected' : ''}>${escapeHtml(m)}</option>`).join('')}</select></div>`
          : ''
      }
      ${o.has_recommended ? '' : `<p class="small muted">${escapeHtml(t('Recommended model (about 6 GB):'))}</p>${cmd(`ollama pull ${o.recommended}`)}`}
      ${o.has_embed ? '' : `<p class="small muted">${escapeHtml(t('Optional, for searching by meaning:'))}</p>${cmd(`ollama pull ${o.embed_model || 'bge-m3'}`)}`}`;
  }
  return `${
    p.url
      ? `<div><label class="lbl" for="w-url">${escapeHtml(t('Server address'))}</label>
      <input id="w-url" class="field plain" type="url" spellcheck="false" placeholder="http://127.0.0.1:1234/v1" /></div>`
      : ''
  }
    <div><label class="lbl" for="w-key">${escapeHtml(p.url ? t('API key (if the server asks for one)') : t('API key'))}</label>
      <input id="w-key" class="field plain" type="password" autocomplete="off" spellcheck="false" placeholder="${escapeHtml(
        saved ? t('A key is saved; type a new one to replace it') : p.placeholder || ''
      )}" /></div>
    <div><label class="lbl" for="w-model">${escapeHtml(t('Model'))}</label>
      <input id="w-model" class="field plain" type="text" spellcheck="false" value="${escapeHtml(model || '')}" /></div>`;
}

function stepLibrary() {
  const lib = w.setup.library;
  const look = w.look;
  const lookLine = !look
    ? ''
    : look.exists
      ? `<p class="small mt-2 flex items-center gap-1.5" aria-live="polite">${ICON.check}${escapeHtml(
          t('{files}; books (PDF, EPUB, DjVu): {books}.', {
            files: tn('{n} file', '{n} files', look.files),
            books: fmtNumber(look.books)
          })
        )}${look.partial ? ` ${escapeHtml(t('(a first look; the catalogue counts everything)'))}` : ''}</p>`
      : `<p class="small mt-2" style="color: var(--miss)" aria-live="polite">${escapeHtml(t('Folder not found. Use the full path, e.g. D:\\Books or /home/ana/books.'))}</p>`;
  const current =
    lib.chosen && lib.exists
      ? `<p class="small ink2 mb-3">${escapeHtml(
          t('Now: {path} · {n} catalogued', { path: lib.path, n: fmtNumber(lib.materials) })
        )}</p>`
      : '';
  return `${head(
    t('Do you have books of your own?'),
    escapeHtml(
      t(
        'Optional. Point Isogloss to a folder of PDFs and course materials on this computer. They stay here: Isogloss reads them locally, never uploads them, and keeps them apart from the open collection.'
      )
    )
  )}
  <div class="mt-8">
    ${current}
    ${
      lib.from_env
        ? `<div class="alert almost">${escapeHtml(t('The folder is set by ATLAS_LIBRARY_ROOT in server/.env: {path}', { path: lib.path }))}</div>`
        : `<label class="lbl" for="w-lib">${escapeHtml(t('Folder'))}</label>
    <div class="flex flex-col sm:flex-row gap-2">
      <input id="w-lib" class="field plain flex-1" type="text" spellcheck="false" placeholder="${escapeHtml(t('e.g. D:\\Books'))}" value="${escapeHtml(
        w.libPath ?? (lib.chosen ? lib.path : '')
      )}" />
      <button type="button" class="btn" data-act="look">${escapeHtml(t('Look'))}</button>
    </div>
    ${lookLine}
    <label class="flex items-start gap-3 mt-5 cursor-pointer">
      <input type="checkbox" id="w-catalog" class="accent-[var(--accent)] w-4 h-4 mt-1 shrink-0" ${w.catalog === false ? '' : 'checked'} />
      <span class="small ink2">${escapeHtml(
        t('Catalogue it now, in the background. Then the text of the books in your languages is extracted, so they can be used in sessions.')
      )}</span>
    </label>`
    }
  </div>`;
}

function stepLdb() {
  const d = w.setup.ldb;
  const job = d.job;
  const names = Object.fromEntries(w.setup.languages.map((l) => [l.code, l.name]));
  const uncovered = [...w.chosen].filter((c) => !d.languages.includes(c)).map((c) => names[c] || c);
  const items = d.sources.reduce((n, s) => n + s.items, 0);
  let status;
  if (job?.running) {
    const stage = { queued: t('In the queue'), download: t('Downloading'), build: t('Building') }[job.stage] || t('Preparing');
    const pct = job.total ? Math.round((100 * job.done) / job.total) : 0;
    status = `<div class="mt-6" aria-live="polite"><p class="small ink2 mb-2">${escapeHtml(
      job.total ? `${stage}… ${job.done}/${job.total}` : `${stage}…`
    )}</p><div class="bar"><i style="width:${pct}%"></i></div>
    <p class="small muted mt-2">${escapeHtml(t('You can start using Isogloss now; this keeps going in the background.'))}</p></div>`;
  } else if (d.built) {
    status = `<div class="alert ok mt-6" role="status">${escapeHtml(
      tn('Ready: {n} item from the open sources.', 'Ready: {n} items from the open sources.', items)
    )}</div>`;
  } else {
    const failed = job && job.status === 'failed' ? `<div class="alert miss mt-6" role="alert">${escapeHtml(job.error || '')}</div>` : '';
    status = `${failed}<button type="button" class="btn primary mt-6" data-act="ldb">${escapeHtml(
      failed ? t('Try again') : t('Download and build ({size})', { size: `${fmtNumber(Math.round(d.size / 1e6))} MB` })
    )}</button>`;
  }
  return `${head(
    t('The open collection'),
    escapeHtml(
      t(
        'Language-DB-V1 brings sentences, analysed treebanks and grammar articles from open sources, each item with its licence and attribution. It is downloaded once and built on this computer.'
      )
    )
  )}
  <ul class="mt-8 border-t border-rule">${d.sources
    .map(
      (s) => `<li class="py-3 border-b border-rule">
      <p class="flex flex-wrap items-center gap-x-3 gap-y-1"><span class="font-semibold">${escapeHtml(s.name)}</span><span class="chip">${ICON.db}<span class="lic">${escapeHtml(
        s.license
      )}</span></span></p>
      <p class="small ink2 mt-1">${escapeHtml(s.attribution)}</p></li>`
    )
    .join('')}</ul>
  <p class="small muted mt-3">${escapeHtml(t('Languages: {langs}.', { langs: d.languages.map((c) => names[c] || c).join(', ') }))}</p>
  ${
    uncovered.length
      ? `<div class="alert almost mt-4">${escapeHtml(
          t('The collection does not cover {langs} yet; for them, the material will be your own books.', { langs: uncovered.join(', ') })
        )}</div>`
      : ''
  }
  ${status}
  <p class="small muted mt-8">${escapeHtml(
    t('Speech (listening, dictation, reading aloud) uses a recognizer that runs on this computer; it is downloaded the first time you use it (about 1.6 GB).')
  )}</p>`;
}

// ------------------------------------------------------------------ ações

function onInput(e) {
  if (e.target.id === 'w-lib') {
    w.libPath = e.target.value;
    w.look = null;
  }
}

function onChange(e) {
  const study = e.target.dataset.study;
  if (study) {
    // sem redesenhar a tela: o foco fica na caixa (teclado)
    if (e.target.checked) w.chosen.add(study);
    else w.chosen.delete(study);
    const label = e.target.closest('label');
    label.classList.remove(...STUDY_ON, ...STUDY_OFF);
    label.classList.add(...(e.target.checked ? STUDY_ON : STUDY_OFF));
    w.el.querySelector('#w-count').textContent = countText();
    w.el.querySelector('[data-act="next"]').disabled = !w.chosen.size;
    return;
  }
  if (e.target.name === 'w-tutor') {
    w.tutor = e.target.value;
    w.test = null;
    render();
    if (w.tutor === 'ollama') checkOllama();
    return;
  }
  if (e.target.id === 'w-catalog') w.catalog = e.target.checked;
}

async function onClick(e) {
  const ui = e.target.closest('[data-ui]');
  if (ui) return chooseUi(ui.dataset.ui);
  const act = e.target.closest('[data-act]')?.dataset.act;
  if (!act || w.busy) return;
  w.error = '';
  if (act === 'back') return w.nav.step(w.step - 1);
  if (act === 'skip') return w.nav.step(w.step + 1);
  if (act === 'ollama') return checkOllama();
  if (act === 'test') return saveTutor({ test: true });
  if (act === 'look') return lookLibrary();
  if (act === 'ldb') return startLdb();
  if (act === 'next') return next();
}

async function run(fn) {
  w.busy = true;
  render();
  try {
    return await fn();
  } catch (err) {
    w.error = err.message;
    return false;
  } finally {
    w.busy = false;
    render();
  }
}

async function chooseUi(code) {
  await run(async () => {
    await api('/api/settings', { method: 'PUT', body: { ui_lang: code, support_lang: w.setup.ui.support_lang || null } });
    if (setLang(code)) location.reload(); // as frases que já vieram do servidor também mudam
  });
}

async function next() {
  const ok = await run(async () => {
    if (w.step === 2) await api('/api/setup/languages', { method: 'PUT', body: { langs: [...w.chosen] } });
    if (w.step === 3 && !(await saveTutor({ test: false }))) return false;
    if (w.step === 4 && !(await saveLibrary())) return false;
    if (w.step === 5) {
      await api('/api/setup/done', { method: 'POST' });
      w.nav.home();
      return false;
    }
    return true;
  });
  if (ok) w.nav.step(w.step + 1);
}

const field = (id) => w.el.querySelector(`#${id}`)?.value.trim() ?? '';

/** Grava a chave (se foi digitada) e o provedor; `test`: pergunta algo curto ao tutor. */
async function saveTutor({ test }) {
  const p = TUTORS().find((x) => x.id === w.tutor);
  const key = field('w-key');
  const url = field('w-url');
  const model = field('w-model');
  const save = async () => {
    if (p.key && (key || (p.url && url))) {
      const r = await api('/api/setup/key', { method: 'PUT', body: { provider: p.id, key, base_url: p.url ? url : null } });
      w.setup.keys = r.keys;
    }
    // a Anthropic também aceita o login do `ant auth login`; o Gemini precisa da chave
    if (p.id === 'gemini' && !w.setup.keys.gemini) throw new Error(t('Type the API key.'));
    if (p.id === 'ollama' && w.ollama && !w.ollama.running) throw new Error(t('Ollama is not answering yet. Start it, or choose another tutor.'));
    w.setup.ai = await api('/api/ai/config', { method: 'PUT', body: { provider: p.id, model: model || null } });
    w.nav.ai(w.setup.ai); // o chip do tutor no cabeçalho
  };
  if (!test) {
    await save();
    return true;
  }
  return run(async () => {
    await save();
    w.test = { running: true };
    render();
    try {
      w.test = await api('/api/setup/test', { method: 'POST', timeout: 180000 });
    } catch (err) {
      w.test = { ok: false, error: err.message };
    }
    return true;
  });
}

async function checkOllama() {
  w.ollama = null;
  render();
  try {
    w.ollama = await api('/api/setup/ollama');
  } catch {
    w.ollama = { running: false, url: 'http://127.0.0.1:11434', models: [], recommended: 'qwen3.5:9b-q4_K_M' };
  }
  render();
}

async function lookLibrary() {
  const path = field('w-lib');
  await run(async () => {
    w.libPath = path;
    w.look = path ? await api('/api/setup/library/look', { method: 'POST', body: { path } }) : null;
  });
}

async function saveLibrary() {
  if (w.setup.library.from_env) return true;
  const path = field('w-lib');
  if (!path) return true; // sem biblioteca pessoal: segue
  w.libPath = path;
  w.setup.library = await api('/api/setup/library', { method: 'PUT', body: { path } });
  if (w.catalog !== false) await api('/api/setup/library/catalog', { method: 'POST' });
  return true;
}

async function startLdb() {
  await run(async () => {
    w.setup.ldb.job = await api('/api/setup/ldb', { method: 'POST' });
  });
  watchLdb();
}

/** Acompanha a montagem do Language-DB-V1 enquanto o passo está na tela. */
function watchLdb() {
  const job = w.setup.ldb.job;
  if (!job?.running) return;
  setTimeout(async () => {
    if (!alive() || w.step !== 5) return;
    try {
      const now = await api(`/api/jobs/${job.id}`);
      if (now.running) w.setup.ldb.job = now;
      else w.setup = await api('/api/setup'); // pronta (ou falhou): as fontes e os números de agora
    } catch {
      /* o servidor caiu: tenta de novo */
    }
    render();
    watchLdb();
  }, 1000);
}
