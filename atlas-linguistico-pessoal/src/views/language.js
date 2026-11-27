import { api } from '../api/client.js';
import { escapeHtml } from '../components/LinguisticDatum.js';
import { langTag } from '../components/ui.js';
import { openReader } from './reader.js';
import { sessionRow, stateBadge } from './memory.js';
import { whenText } from './practice.js';
import { inText, relDays, t, tn } from '../i18n/index.js';

/**
 * Perfil de uma língua (servidor: atlas/learn/profile.py): objetivos, o que retomar, percursos,
 * temas, competências observadas, histórico de sessões e materiais. Sem nível global: cada
 * competência mostra só as respostas que a sustentam.
 */

const btn = 'btn sm';

const v = { el: null, nav: null, code: null, data: null, error: null, goalsNote: '' };

export async function mountLanguage(el, code, nav) {
  Object.assign(v, { el, nav, code, data: null, error: null, goalsNote: '' });
  el.onclick = onClick;
  el.innerHTML = `<p class="small ink2">${t('Loading the profile…')}</p>`;
  try {
    v.data = await api(`/api/languages/${encodeURIComponent(code)}`);
  } catch (err) {
    v.error = err.message;
  }
  if (v.el === el && v.code === code) render();
}

const h2 = (text) => `<h2 class="eyebrow border-b border-rule pb-2">${text}</h2>`;

const relDay = (iso) => (iso ? relDays(iso, 30) : '');

function goalsSection(d) {
  return `<section class="space-y-2">
    ${h2(t('Goals and interests'))}
    <textarea id="lang-goals" rows="3" maxlength="2000"
      placeholder="${escapeHtml(t('What you want from {language}: reading newspapers, understanding a dialect, comparing it with another language…', { language: inText(d.language.name) }))}"
      class="w-full panel p-3 text-sm">${escapeHtml(d.goals)}</textarea>
    <p class="flex items-center gap-3 small muted">
      <button data-l="goals" class="${btn}">${t('Save')}</button>
      <span id="goals-note">${escapeHtml(v.goalsNote || t("The tutor takes this into account in the sessions' wrap-ups."))}</span>
    </p>
  </section>`;
}

function resumeSection(d) {
  if (!d.resume.length) return '';
  const row = (r) => {
    const map = {
      continue: [
        (r.mode === 'reading' ? t('reading in progress, step {i} of {n}', { i: Math.min(r.step, r.steps), n: r.steps }) : t('investigation in progress, step {i} of {n}', { i: Math.min(r.step, r.steps), n: r.steps })),
        'session',
        t('Resume')
      ],
      review: [tn('{n} example to review now', '{n} examples to review now', r.due), 'review', t('Review')],
      investigate: [t('not investigated yet'), 'topic', t('Open')],
      practice: [
        r.missing
          ? tn('{n} right answer on the first try missing for “demonstrated”', '{n} right answers on the first try missing for “demonstrated”', r.missing)
          : t('practice to consolidate'),
        'practice',
        t('Practice')
      ],
      wait: [t('demonstrated; the next review is {when}', { when: whenText(r.next_due) }), 'topic', t('Open')]
    };
    const [text, act, label] = map[r.kind] || map.practice;
    return `<li class="py-2.5 flex flex-wrap items-baseline justify-between gap-2">
      <span class="min-w-0"><span class="h3">${escapeHtml(r.title)}</span>
        <span class="block small muted">${escapeHtml(text)}</span></span>
      <button data-l="${act}" data-id="${act === 'session' ? escapeHtml(r.session_id) : r.topic_id}" class="${btn}">${label}</button>
    </li>`;
  };
  return `<section class="space-y-1">${h2(t('To resume'))}<ul class="divide-y divide-[var(--rule)]">${d.resume.map(row).join('')}</ul></section>`;
}

function pathsSection(d) {
  const rows = (d.paths || [])
    .map((p) => {
      const cur = p.lesson;
      const next = cur ? `${cur.session ? t('in progress') : p.read ? t('next') : t('to start')}: ${cur.title}` : t('all lessons read');
      return `<li class="py-2.5 flex flex-wrap items-baseline justify-between gap-2">
        <button data-l="path" data-id="${p.id}" class="min-w-0 text-left hover:text-[var(--accent)]">
          <span class="h3">${escapeHtml(p.title)}</span>
          <span class="block small muted">${tn('{read} of {n} lesson read', '{read} of {n} lessons read', p.lessons, { read: p.read })} · ${escapeHtml(next)}</span>
        </button>
      </li>`;
    })
    .join('');
  return `<section class="space-y-1">
    ${h2(t('Paths'))}
    ${rows ? `<ul class="divide-y divide-[var(--rule)]">${rows}</ul>` : `<p class="small ink2 py-2">${t('No paths yet.')}</p>`}
    <button data-l="paths" class="text-xs text-[var(--accent)] hover:underline pt-1">${rows ? t('All paths →') : t('Follow a course book lesson by lesson →')}</button>
  </section>`;
}

function topicsSection(d) {
  const rows = d.topics
    .map((tp) => {
      const facts =
        tp.status === 'error'
          ? `<span class="text-[var(--miss)]">${t('could not be built')}</span>`
          : `${tn('{units} examples from {n} book', '{units} examples from {n} books', tp.books, { units: tp.units })}${tp.practiced_at ? ` · ${t('last answer {when}', { when: relDay(tp.practiced_at) })}` : ''}`;
      return `<li class="py-2.5 flex flex-wrap items-baseline justify-between gap-2">
        <button data-l="topic" data-id="${tp.id}" class="min-w-0 text-left hover:text-[var(--accent)]">
          <span class="h3">${escapeHtml(tp.title)}</span>
          <span class="block small muted">${facts}</span>
        </button>
        ${tp.state ? stateBadge(tp.state) : ''}
      </li>`;
    })
    .join('');
  return `<section class="space-y-1">
    ${h2(t('Topics'))}
    ${rows ? `<ul class="divide-y divide-[var(--rule)]">${rows}</ul>` : `<p class="small ink2 py-2">${t('No topics yet.')}</p>`}
    <button data-l="home" class="text-xs text-[var(--accent)] hover:underline pt-1">${t('Build a new topic →')}</button>
  </section>`;
}

function skillFacts(s) {
  if (s.key === 'analysis') {
    const parts = [];
    if (s.hypotheses) parts.push(`${tn('{n} hypothesis', '{n} hypotheses', s.hypotheses)} ${tn('in {n} investigation', 'in {n} investigations', s.sessions)}`);
    if (s.answers) parts.push(tn('{n} classification by feature ({first} first try)', '{n} classifications by feature ({first} first try)', s.answers, { first: s.first }));
    return parts.join(' · ');
  }
  if (s.key === 'speaking') {
    return [
      s.answers && tn('{n} form said in the exercises ({first} first try)', '{n} forms said in the exercises ({first} first try)', s.answers, { first: s.first }),
      s.hypotheses &&
        `${tn('{n} line read aloud', '{n} lines read aloud', s.hypotheses)}, ${t('{n} with almost every word recognized', { n: s.recognized })}`
    ]
      .filter(Boolean)
      .join(' · ');
  }
  if (s.key === 'listening') {
    return [
      s.answers &&
        answerFacts(s),
      s.hypotheses && `${tn('{n} line written in dictation', '{n} lines written in dictation', s.hypotheses)}, ${t('{n} without mistakes', { n: s.recognized })}`
    ]
      .filter(Boolean)
      .join(' · ');
  }
  if (s.key === 'reading' || s.key === 'writing') {
    if (!s.hypotheses) return '';
    const what = s.key === 'reading'
      ? tn('{n} comprehension answer', '{n} comprehension answers', s.hypotheses)
      : tn('{n} written text', '{n} written texts', s.hypotheses);
    return `${what} ${tn('in {n} reading', 'in {n} readings', s.sessions)}`;
  }
  if (!s.answers) return '';
  return answerFacts(s);
}

/** "12 respostas sobre 5 exemplos · 8 de primeira · …" */
function answerFacts(s) {
  return [
    `${tn('{n} answer', '{n} answers', s.answers)} ${tn('about {n} example', 'about {n} examples', s.units)}`,
    s.first && t('{n} first try', { n: s.first }),
    s.hint && t('{n} with the hint', { n: s.hint }),
    s.wrong && t('{n} to review', { n: s.wrong })
  ]
    .filter(Boolean)
    .join(' · ');
}

function skillsSection(d) {
  const rows = d.skills
    .map((s) => {
      const facts = skillFacts(s);
      return `<li class="py-2.5 grid sm:grid-cols-[9rem_1fr] gap-x-4 gap-y-0.5">
        <span class="text-sm font-medium" title="${escapeHtml(s.desc)}">${escapeHtml(s.label)}</span>
        <span class="text-xs ${facts ? '' : 'text-ink3'}">${
          facts ? `${escapeHtml(facts)}<span class="text-ink3"> · ${escapeHtml(relDay(s.last_at))}</span>` : t('nothing recorded yet')
        }<span class="block text-ink3">${escapeHtml(s.desc)}</span></span>
      </li>`;
    })
    .join('');
  return `<section class="space-y-1">
    ${h2(t('Observed skills'))}
    <ul class="divide-y divide-[var(--rule)]">${rows}</ul>
    <p class="small muted">${t("Each line shows only the answers behind it; there is no overall level. Reading and writing are open answers, commented on by the tutor: they do not count as mastery. In speaking, what counts is what the local speech recognizer understood: a hint, not a pronunciation grade.")}</p>
  </section>`;
}

function sessionsSection(d) {
  if (!d.sessions.length) return '';
  const dir = d.language.dir || 'ltr';
  return `<section class="space-y-1">
    ${h2(t('Session history'))}
    <ul class="divide-y divide-[var(--rule)]">${d.sessions.map((s) => sessionRow(s, dir, { topicTitle: s.topic_title })).join('')}</ul>
  </section>`;
}

function materialsSection(d) {
  const m = d.materials;
  const used = m.used
    .map(
      (b) => `<li class="py-2 flex items-baseline justify-between gap-3">
        <button data-l="book" data-id="${b.id}" data-page="${b.first_page || 1}" class="min-w-0 text-left text-sm italic hover:text-[var(--accent)]">${escapeHtml(b.title)}</button>
        <span class="shrink-0 small muted">${tn('{n} example', '{n} examples', b.units)}${b.topics > 1 ? ` ${t('in {n} topics', { n: b.topics })}` : ''}${b.has_audio ? ' · ♪' : ''}</span>
      </li>`
    )
    .join('');
  return `<section class="space-y-1">
    ${h2(t('Items'))}
    <p class="text-sm py-1">${tn('{n} item in the library', '{n} items in the library', m.total)} · ${t('{n} with text read', { n: m.with_text })} · ${t('{n} with audio', { n: m.with_audio })}
      <button data-l="library" class="ml-2 text-xs text-[var(--accent)] hover:underline">${t('Open in the library →')}</button></p>
    ${used ? `<p class="small muted pt-2">${t("Books your topics' examples come from:")}</p><ul class="divide-y divide-[var(--rule)]">${used}</ul>` : ''}
  </section>`;
}

function render() {
  const el = v.el;
  if (!v.data) {
    el.innerHTML = `<div class="alert miss max-w-[760px]">${escapeHtml(v.error || t('Language not found'))}</div>
      <button data-l="home" class="${btn} mt-3">${t('Back')}</button>`;
    return;
  }
  const d = v.data;
  const lang = d.language;
  const endonym =
    lang.endonym && lang.endonym !== lang.name
      ? `<span class="tl tl-md" lang="${escapeHtml(langTag(lang.code || v.code))}" ${lang.dir === 'rtl' ? 'dir="rtl"' : ''}>${escapeHtml(lang.endonym)}</span>`
      : '';
  const sub = [endonym, lang.dir === 'rtl' ? `<span class="small ink2">${escapeHtml(t('written right to left'))}</span>` : '']
    .filter(Boolean)
    .join(' <span class="muted" aria-hidden="true">·</span> ');
  el.innerHTML = `
    <div class="max-w-[860px] space-y-8">
      <header class="space-y-1">
        <p class="eyebrow">${t('language profile')}</p>
        <h1 class="h1 xl">${escapeHtml(lang.name)}</h1>
        ${sub ? `<p class="flex flex-wrap items-baseline gap-2">${sub}</p>` : ''}
      </header>
      ${goalsSection(d)}
      ${resumeSection(d)}
      ${pathsSection(d)}
      ${topicsSection(d)}
      ${skillsSection(d)}
      ${sessionsSection(d)}
      ${materialsSection(d)}
    </div>`;
}

async function onClick(e) {
  const m = e.target.closest('[data-m]');
  if (m) {
    // linhas de sessão (memory.js)
    if (m.dataset.m === 'topic') return v.nav.topic(Number(m.dataset.id));
    if (m.dataset.m === 'closing') return v.nav.closing(m.dataset.id);
    if (m.dataset.m === 'session') return v.nav.session(m.dataset.id);
  }
  const b = e.target.closest('[data-l]');
  if (!b) return;
  const act = b.dataset.l;
  if (act === 'session') return v.nav.session(b.dataset.id);
  const id = Number(b.dataset.id);
  if (act === 'home') return v.nav.home();
  if (act === 'paths') return v.nav.paths();
  if (act === 'path') return v.nav.path(id);
  if (act === 'topic') return v.nav.topic(id);
  if (act === 'practice') return v.nav.practice(id);
  if (act === 'review') return v.nav.review();
  if (act === 'library') return v.nav.library(v.code);
  if (act === 'book') return openReader({ materialId: id, page: Number(b.dataset.page), terms: [] });
  if (act === 'goals') {
    const text = v.el.querySelector('#lang-goals').value;
    b.disabled = true;
    try {
      const res = await api(`/api/languages/${encodeURIComponent(v.code)}`, { method: 'PUT', body: { goals: text } });
      v.data.goals = res.goals;
      v.goalsNote = t('Saved.');
    } catch (err) {
      v.goalsNote = t('Could not save: {error}', { error: err.message });
    }
    b.disabled = false;
    const note = v.el.querySelector('#goals-note');
    if (note) note.textContent = v.goalsNote;
  }
}
