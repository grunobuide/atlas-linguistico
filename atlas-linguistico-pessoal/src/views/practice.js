import { api } from '../api/client.js';
import { citeHtml, escapeHtml, glossHtml, tutorMark } from '../components/LinguisticDatum.js';
import { openReader } from './reader.js';
import { formHtml } from './topics.js';
import { clipButton, playClip, trackButtons } from '../components/AudioPlayer.js';
import {
  cancelRecording, keepTake, hasTake, micButton, micError, playTake, recordingKey, sendAudio, speechInfo, speechReady,
  startRecording, stopRecording, tickLabel
} from '../components/Recorder.js';
import { fmtDate, t, tn } from '../i18n/index.js';

/**
 * Prática de um tema (ou revisão dos exemplos vencidos de todos os temas): um exercício por
 * vez, cada um citando livro e página. Formas (escritas ou ditadas a partir do trecho da
 * gravação): primeira resposta errada → pista; segunda → resposta. As formas também podem ser
 * ditas em voz alta: o reconhecedor de fala local transcreve e o servidor confere (vale como fala).
 * Sem pontuação global: o encerramento lista o que foi praticado, o que vale rever e quando os
 * exemplos voltam.
 */

const st = {
  el: null, topicId: null, review: false, opts: {}, session: null, topic: null, items: [], i: 0, results: [],
  current: null, nav: null, error: null, due: 0, nextDue: null
};

function newSessionId() {
  return globalThis.crypto?.randomUUID?.() || `s-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

const DAY = 86400000;

/** "hoje", "amanhã", "em 3 dias (19 nov)" — quando o exemplo volta. */
export function whenText(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date().setHours(0, 0, 0, 0)) / DAY);
  const date = fmtDate(iso, { day: 'numeric', month: 'short' }).replace('.', '');
  if (days <= 0) return d <= new Date() ? t('now') : t('today');
  if (days === 1) return t('tomorrow');
  return t('in {n} days ({date})', { n: days, date });
}

const btnPrimary = 'btn primary';
const btn = 'btn sm';

/**
 * `opts.n`: quantos exercícios (a configuração da sessão dimensiona pela duração);
 * na revisão, `opts.lang` e `opts.kind` ("phenomenon" | "lesson") filtram os exemplos vencidos.
 */
export async function mountPractice(el, topicId, nav, { review = false, n, lang, kind } = {}) {
  Object.assign(st, {
    el, topicId, nav, review, opts: { n, lang, kind }, session: newSessionId(), topic: null, items: [], i: 0, results: [],
    current: null, error: null, due: 0, nextDue: null
  });
  el.innerHTML = `<p class="small ink2">${review ? t('Gathering what is due for review…') : t('Preparing exercises…')}</p>`;
  el.onclick = onClick;
  el.onsubmit = onSubmit;
  cancelRecording();
  const speech = speechInfo(); // o botão de falar aparece se o servidor tem o reconhecedor
  try {
    if (review) {
      const data = await api('/api/review', { params: { n: n || 12, lang, kind } });
      st.items = data.items;
      st.due = data.due;
      st.nextDue = data.next_due;
    } else {
      const data = await api(`/api/topics/${topicId}/practice`, { params: { n: n || 8 } });
      st.topic = data.topic;
      st.items = data.exercises;
    }
  } catch (err) {
    st.error = err.message;
  }
  await speech;
  startItem();
}

function leave() {
  if (st.review) st.nav.memory();
  else st.nav.topic(st.topicId);
}

function postAttempt(ex, body) {
  return api(`/api/topics/${ex.topic_id}/attempts`, {
    method: 'POST',
    body: { exercise: ex.kind, unit_id: ex.unit_id, key: ex.key, session: st.session, mode: st.review ? 'review' : 'practice', ...body }
  });
}

const WRITTEN = ['transform', 'listen', 'recall'];

function startItem() {
  cancelRecording();
  st.current = { tries: 0, answer: '', result: null, choice: null, rejected: false, micError: null, spoken: false };
  render();
  st.el.querySelector('#practice-answer')?.focus();
  const ex = st.items[st.i];
  if (ex?.kind === 'listen') playClip(ex.clip.id, st.el.querySelector('[data-clip]'));
}

function check(answer) {
  cancelRecording();
  st.current.answer = answer;
  st.current.spoken = false;
  return settle((ex, tries) => postAttempt(ex, { answer, try_n: tries }));
}

/** Resposta dita: a gravação vai crua ao servidor, que transcreve e confere. */
function checkSpoken(blob) {
  st.current.spoken = true;
  return settle((ex, tries) =>
    sendAudio(`/api/topics/${ex.topic_id}/attempts/spoken`, blob, {
      exercise: ex.kind, unit_id: ex.unit_id, key: ex.key, try_n: tries, session: st.session, mode: st.review ? 'review' : 'practice'
    })
  );
}

async function settle(send) {
  const ex = st.items[st.i];
  const cur = st.current;
  cur.tries += 1;
  cur.busy = true;
  render();
  try {
    cur.result = await send(ex, cur.tries);
  } catch (err) {
    cur.result = { error: err.message, retry: true };
  }
  if (st.items[st.i] !== ex || st.current !== cur) return; // a tela mudou enquanto o servidor respondia
  cur.busy = false;
  if (cur.result?.retry) cur.tries -= 1; // resposta na escrita errada: não conta como tentativa
  if (cur.result?.reveal) {
    st.results.push({ ex, correct: cur.result.correct, tries: cur.tries, expected: cur.result.expected, next: cur.result.next_review, spoken: cur.spoken });
  }
  render();
  st.el.querySelector(cur.result?.reveal ? '#practice-next' : '#practice-answer')?.focus();
}

function onSubmit(e) {
  if (e.target.id !== 'practice-form') return;
  e.preventDefault();
  const value = st.el.querySelector('#practice-answer').value.trim();
  if (value && !st.current.busy) check(value);
}

const micKey = () => `practice:${st.session}:${st.i}`;

async function toggleMic() {
  const cur = st.current;
  if (cur.busy) return;
  const key = micKey();
  if (recordingKey() === key) {
    const blob = await stopRecording();
    if (!blob || st.current !== cur) return render();
    keepTake(key, blob);
    return checkSpoken(blob);
  }
  cur.micError = null;
  try {
    await startRecording(key, { onTick: (s) => tickLabel(st.el, s), onLimit: toggleMic });
  } catch (err) {
    cur.micError = micError(err);
  }
  render();
}

function onClick(e) {
  const b = e.target.closest('[data-p]');
  if (!b) return;
  const act = b.dataset.p;
  if (act === 'mic') return toggleMic();
  if (act === 'take') return playTake(micKey());
  if (act === 'choice' && !st.current.result && !st.current.busy) {
    st.current.choice = b.dataset.value;
    check(b.dataset.value);
  } else if (act === 'next') {
    st.i += 1;
    startItem();
  } else if (act === 'skip') {
    const ex = st.items[st.i];
    if (st.current.tries > 0) {
      // desistir depois da pista conta como erro: o exemplo volta logo para revisão
      const entry = { ex, correct: false, tries: st.current.tries, gaveUp: true };
      st.results.push(entry);
      postAttempt(ex, { answer: '', try_n: st.current.tries + 1, give_up: true })
        .then((r) => {
          Object.assign(entry, { expected: r.expected, next: r.next_review });
          if (st.i >= st.items.length) render(); // o resumo já aberto ganha a forma e a data
        })
        .catch(() => null);
    } else {
      st.results.push({ ex, skipped: true });
    }
    st.i += 1;
    startItem();
  } else if (act === 'reject-clip') {
    const ex = st.items[st.i];
    b.disabled = true;
    api(`/api/clips/${ex.clip.id}`, { method: 'PATCH', body: { rejected: true } })
      .then(() => {
        st.current.rejected = true;
        render();
      })
      .catch(() => (b.disabled = false));
  } else if (act === 'source') {
    openReader({ materialId: Number(b.dataset.material), page: Number(b.dataset.page), terms: b.dataset.term ? [b.dataset.term] : [] });
  } else if (act === 'again') {
    mountPractice(st.el, st.topicId, st.nav, { review: st.review, ...st.opts });
  } else if (act === 'topic') {
    leave();
  } else if (act === 'memory') {
    st.nav.memory();
  }
}

function sourceLink(source, term) {
  if (!source?.material_id) return '';
  const page = source.label && source.label !== String(source.page) ? source.label : source.page;
  return `<button data-p="source" data-material="${source.material_id}" data-page="${source.page}" data-term="${escapeHtml(term || '')}"
    class="small muted hover:text-[var(--accent)]">${t('Source:')} <span class="italic">${escapeHtml(source.title || t('book'))}</span>, ${t('p. {page}', { page: escapeHtml(String(page)) })} ↗</button>${
      source.item ? `<p class="ref">${citeHtml(source.item)}</p>` : ''
    }`;
}

function listenBlock(ex) {
  const c = ex.clip;
  return `
    <div class="py-6 flex flex-col items-center gap-3 text-center">
      ${ex.shown.label ? `<p class="eyebrow">${escapeHtml(ex.shown.label)}</p>` : ''}
      <button data-clip="${c.id}" aria-label="${escapeHtml(t('Play the excerpt again'))}"
        class="w-16 h-16 rounded-full border-2 border-[var(--accent)] text-[var(--accent)] text-2xl hover:bg-[var(--accent-soft)]">▶</button>
      <p class="small muted">${t('Listen again · excerpt of the recording “{track}”', { track: escapeHtml(c.track) })}</p>
    </div>`;
}

function shownBlock(ex) {
  if (ex.kind === 'listen') return listenBlock(ex);
  const s = ex.shown;
  if (ex.kind === 'recall') {
    // vocabulário de lição: o significado em português; o estudante escreve a forma
    return `
    <div class="py-6 space-y-2 text-center">
      ${s.label ? `<p class="eyebrow">${escapeHtml(s.label)}</p>` : ''}
      <p class="h1 xl">${escapeHtml(s.text)}</p>
    </div>`;
  }
  const dir = ex.dir;
  const translit = s.translit && s.translit !== s.text ? `<span class="tr">${escapeHtml(s.translit)}</span>` : '';
  return `
    <div class="py-6 space-y-2 text-center">
      ${ex.kind === 'transform' && s.label ? `<p class="eyebrow">${escapeHtml(s.label)}</p>` : ''}
      <p>${formHtml(s.text, dir, 'text-4xl')}</p>
      ${translit ? `<p>${translit}</p>` : ''}
      ${
        s.translation
          ? ex.kind === 'transform'
            ? `<p class="small ink2 pt-2">→ <span class="italic">${escapeHtml(s.translation)}</span></p>`
            : `<p class="trn">${escapeHtml(s.translation)}</p>`
          : ''
      }
    </div>`;
}

/** Resposta dita: o que o reconhecedor entendeu (um indício, não uma nota de pronúncia). */
function heardLine(r) {
  if (r.heard === undefined) return '';
  const take = hasTake(micKey())
    ? ` <button data-p="take" class="underline decoration-dotted hover:text-[var(--accent)]">${t('Play your recording')}</button>`
    : '';
  const heard = (r.heard || '').replace(/[.!?…]+$/u, '');
  return `<p class="small muted">${
    heard ? t('The speech recognizer heard “{text}”.', { text: `<span dir="auto">${escapeHtml(heard)}</span>` }) : ''
  }${take}</p>`;
}

function feedbackBlock(ex, cur) {
  const r = cur.result;
  if (!r) return '';
  if (r.error) return `<div class="alert miss">${escapeHtml(r.error)}</div>`;
  if (!r.reveal) {
    return `<div class="alert almost space-y-1">
      <p>${r.retry ? '' : `${t('Not yet.')} `}${escapeHtml(r.hint || '')}${ex.kind === 'listen' && !r.retry ? ` ${t('Listen again.')}` : ''}</p>
      ${heardLine(r)}
    </div>`;
  }
  const exp = r.expected || {};
  const answerLine = WRITTEN.includes(ex.kind)
      ? `<p>${formHtml(exp.text, ex.dir, 'text-2xl')} ${exp.translit && exp.translit !== exp.text ? `<span class="tr">${escapeHtml(exp.translit)}</span>` : ''}</p>
         ${exp.gloss ? `<p class="gl tut" dir="ltr">${tutorMark()}${glossHtml(exp.gloss)}</p>` : ''}
         ${ex.kind === 'listen' && exp.translation ? `<p class="trn">${escapeHtml(exp.translation)}</p>` : ''}`
      : ex.kind === 'meaning'
        ? `<p class="text-base">${escapeHtml(exp.translation || '')}</p>`
        : `<p class="text-base font-mono">${escapeHtml(exp.value || '')}</p>`;
  return `
    <div class="${r.correct ? 'alert ok' : 'panel p-4'} space-y-2">
      <p class="text-sm font-medium ${r.correct ? 'text-[var(--ok)]' : 'text-ink'}">
        ${r.correct ? (cur.tries > 1 ? t('Right, with the hint.') : t('Right.')) : t("The book's form is:")}
      </p>
      ${heardLine(r)}
      ${r.correct && !WRITTEN.includes(ex.kind) ? '' : answerLine}
      ${r.note ? `<p class="small muted">${escapeHtml(r.note)}</p>` : ''}
      ${sourceLink(r.source, exp.text)}
      ${ex.kind === 'listen' ? clipCheck(ex, cur) : ex.clip ? `<div>${clipButton(ex.clip)}</div>` : ''}
      ${ex.audio ? trackButtons(ex.audio, { book: r.source?.title || '', max: 4 }) : ''}
    </div>`;
}

/** O trecho foi achado pela transcrição: o estudante confere e pode descartá-lo. */
function clipCheck(ex, cur) {
  const c = ex.clip;
  if (cur.rejected) {
    return `<p class="small muted">${t('Excerpt discarded: it will not come back for listening.')}</p>`;
  }
  return `<p class="small muted flex flex-wrap items-center gap-x-2 gap-y-1">
      <span>${t('Speech recognition heard “{text}” in “{track}”', { text: `<span dir="auto">${escapeHtml(c.heard)}</span>`, track: escapeHtml(c.track) })}${c.book && c.book !== ex.source?.title ? `, ${t('from {book}', { book: `<span class="italic">${escapeHtml(c.book)}</span>` })}` : ''}.</span>
      <button data-p="reject-clip" class="underline decoration-dotted hover:text-[var(--miss)]">${t('The excerpt does not have this form')}</button>
    </p>`;
}

function answerBlock(ex, cur) {
  const done = cur.result?.reveal;
  if (ex.options) {
    return `<div class="grid sm:grid-cols-2 gap-2">
      ${ex.options
        .map((o) => {
          let cls = 'border-rule bg-raised hover:bg-[var(--accent-soft)]';
          if (done) {
            const isRight = ex.kind === 'meaning' ? o === cur.result.expected?.translation : o === cur.result.expected?.value;
            if (isRight) cls = 'border-[var(--ok)] bg-[var(--ok-soft)]';
            else if (o === cur.choice) cls = 'border-[var(--miss)] bg-[var(--miss-soft)] text-[var(--miss)]';
            else cls = 'border-rule opacity-60';
          }
          return `<button data-p="choice" data-value="${escapeHtml(o)}" ${done || cur.busy ? 'disabled' : ''}
            class="p-3 rounded-lg border text-sm text-left ${cls}">${escapeHtml(o)}</button>`;
        })
        .join('')}
    </div>`;
  }
  if (done) return '';
  const mic = speechReady()
    ? micButton({ key: micKey(), attrs: 'data-p="mic"', label: t('Speak'), busy: cur.busy && cur.spoken })
    : '';
  return `<form id="practice-form" class="flex flex-wrap gap-2">
      <input id="practice-answer" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" dir="auto"
        placeholder="${escapeHtml(ex.accepts === 'script' ? t("Write in the language's script") : ex.dir === 'rtl' || (ex.script && ex.script !== 'Latn') ? t("Write in the language's script or in transliteration") : t('Write the form'))}"
        class="flex-1 min-w-0 p-3 rounded-lg border border-rule bg-paper text-base" value="${escapeHtml(cur.tries || cur.spoken ? '' : cur.answer)}" />
      <button type="submit" class="${btnPrimary}" ${cur.busy ? 'disabled' : ''}>${cur.tries ? t('Try again') : t('Check')}</button>
      ${mic}
    </form>
    ${cur.micError ? `<p class="text-xs text-[var(--miss)]">${escapeHtml(cur.micError)}</p>` : ''}
    ${mic && !cur.tries ? `<p class="small muted">${t("Or say the form aloud: the server's speech recognizer transcribes it, and the recording is not kept.")}</p>` : ''}`;
}

function renderSummary() {
  const toReview = st.results.filter((r) => !r.skipped && (!r.correct || r.tries > 1));
  const row = (r) => {
    const ex = r.ex;
    const review = !r.skipped && !r.correct;
    const status = (r.skipped ? t('skipped') : r.correct ? (r.tries > 1 ? t('with the hint') : t('first try')) : t('to review')) + (r.spoken ? ` · ${t('spoken')}` : '');
    const form = r.expected?.text || ex.shown.text || '♪';
    const when = r.next ? `<span class="block small muted">${t('returns {when}', { when: escapeHtml(whenText(r.next)) })}</span>` : '';
    return `<li class="py-2.5 flex items-baseline justify-between gap-4">
      <span class="min-w-0">${formHtml(form, ex.dir, 'text-lg')} <span class="small muted">${escapeHtml(st.review ? ex.topic_title : ex.prompt)}</span></span>
      <span class="shrink-0 text-xs text-right ${review ? 'text-[var(--almost)]' : 'text-ink3'}">${status}${when}</span>
    </li>`;
  };
  const again = st.review ? t('Continue the review') : t('Practice again');
  return `
    <div class="max-w-2xl mx-auto space-y-6">
      <header class="border-b border-rule pb-4">
        <p class="eyebrow">${st.review ? t('spaced review') : `${escapeHtml(st.topic?.language?.name || '')} · ${t('practice')}`}</p>
        <h1 class="h1 xl">${st.review ? t('Review') : escapeHtml(st.topic?.title || '')}</h1>
      </header>
      <section class="space-y-2">
        <h2 class="eyebrow">${st.review ? t('What you reviewed') : t('What you practiced')}</h2>
        <ul class="divide-y divide-[var(--rule)]">${st.results.map(row).join('')}</ul>
      </section>
      ${
        toReview.length
          ? `<p class="small ink2">${tn('The marked form is worth reviewing.', 'The {n} marked forms are worth reviewing.', toReview.length)} ${t('Each example returns on the date shown; the intervals grow with each right answer.')}</p>`
          : `<p class="small ink2">${t('Each example returns when it is close to being forgotten; the intervals grow with each right answer.')}</p>`
      }
      <div class="flex flex-wrap gap-2">
        <button data-p="again" class="${btnPrimary}">${again}</button>
        ${st.review ? '' : `<button data-p="topic" class="${btn} self-center">${t('Back to the topic')}</button>`}
        <button data-p="memory" class="${btn} self-center">${t('See the evidence in Memory')}</button>
      </div>
    </div>`;
}

function render() {
  const el = st.el;
  const back = st.review ? t('See the learning map') : t('Back to the topic');
  if (st.error) {
    el.innerHTML = `<div class="max-w-2xl mx-auto flex flex-col gap-3"><div class="alert miss">${escapeHtml(st.error)}</div><button data-p="topic" class="${btn} self-start">${back}</button></div>`;
    return;
  }
  if (!st.items.length) {
    const msg = st.review
      ? `${t('Nothing to review now.')} ${st.nextDue ? t('The next review is {when}.', { when: escapeHtml(whenText(st.nextDue)) }) : t('Examples enter the review after you practice them in a topic.')}`
      : t('This topic does not have enough examples for exercises yet.');
    el.innerHTML = `<div class="max-w-2xl mx-auto space-y-3"><p class="text-sm">${msg}</p>
      <button data-p="topic" class="${btn}">${back}</button></div>`;
    return;
  }
  if (st.i >= st.items.length) {
    el.innerHTML = renderSummary();
    return;
  }
  const ex = st.items[st.i];
  const cur = st.current;
  const done = cur.result?.reveal;
  el.innerHTML = `
    <div class="max-w-2xl mx-auto space-y-5">
      <div class="flex items-center justify-between border-b border-rule pb-3">
        <div>
          <p class="eyebrow">${st.review ? `${t('Review')} · ` : ''}${escapeHtml(ex.language)} · ${t('{i} of {n}', { i: st.i + 1, n: st.items.length })}</p>
          <h1 class="h2">${escapeHtml(ex.topic_title)}</h1>
        </div>
        <button data-p="topic" class="${btn}">${t('End')}</button>
      </div>
      <div class="bar -mt-2" role="presentation"><i style="width: ${Math.round((100 * st.i) / st.items.length)}%"></i></div>

      <section class="card p-5 space-y-4">
        <p class="text-sm sm:text-base">${escapeHtml(ex.prompt)}</p>
        ${shownBlock(ex)}
        ${answerBlock(ex, cur)}
        ${feedbackBlock(ex, cur)}
      </section>

      <div class="flex items-center justify-between">
        ${done ? '' : `<button data-p="skip" class="small muted hover:text-[var(--accent)]">${t('Skip')}</button>`}
        ${done ? sourceLink(null) : ''}
        ${done ? `<button id="practice-next" data-p="next" class="${btnPrimary} ml-auto">${st.i + 1 < st.items.length ? t('Next') : t('Finish')}</button>` : ''}
      </div>
    </div>`;
}
