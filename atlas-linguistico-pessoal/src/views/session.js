import { api } from '../api/client.js';
import {
  escapeHtml, glossHtml, renderLinguisticDatum, sourceChip, tutorMark, tutorText, verifiedMark
} from '../components/LinguisticDatum.js';
import { ICON, langTag } from '../components/ui.js';
import { lineClipButton, trackButtons } from '../components/AudioPlayer.js';
import { openReader } from './reader.js';
import { t, tn } from '../i18n/index.js';
import { stateBadge } from './memory.js';
import {
  cancelRecording, dictationFacts, hasTake, keepTake, micButton, micError, playTake, recordingKey, sendAudio, speechInfo,
  speechReady, spokenFacts, spokenTokensHtml, startRecording, stopRecording, tickLabel
} from '../components/Recorder.js';

/**
 * Sessões (servidor: atlas/learn/sessions.py), em dois modos:
 * - investigação de um tema (exploração): dados dos livros, hipóteses, pistas e síntese;
 * - leitura de uma lição de percurso (aprendizagem progressiva): os textos da lição com glosas
 *   sob demanda e tradução por linha, as faixas do curso, perguntas de compreensão e uma escrita;
 *   cada linha pode ser lida em voz alta (o reconhecedor de fala local diz que palavras entendeu);
 *   achado o trecho da gravação de cada linha (learn/lesson_audio.py), cada uma ganha ▶ e o
 *   ditado: ouvir a linha e escrevê-la, com o código marcando as palavras. Os pontos da lição
 *   (learn/lesson_points.py: gramática, usos, pronúncia, conferidos nas páginas) ficam abaixo dos
 *   textos, e um ponto de gramática pode virar um tema de exploração.
 *
 * A sessão vive no servidor: cada pista aberta, glosa consultada, resposta e retorno do tutor é
 * guardado na hora, e a sessão continua de onde parou depois de recarregar, fechar a aba ou
 * pausar. Só o rascunho da resposta que ainda não foi enviada fica neste navegador.
 */

const btn = 'btn sm';
const btnPrimary = 'btn primary';

const v = {
  el: null, nav: null, id: null, route: null, s: null, steps: [], busy: false, error: null, showGlosses: false, poll: null,
  // leitura
  lines: new Set(), allLines: false, gloss: null, looked: new Set(),
  // leitura em voz alta: a linha sendo enviada, avisos por linha ("ti:li")
  aloud: false, saying: null, sayMsg: {},
  // ditado: a linha sendo conferida, avisos e o que foi escrito por linha ("ti:li"); a preparação do áudio
  dict: false, dictBusy: null, dictMsg: {}, dictDraft: {}, audioPoll: null,
  // pontos da lição: a seção aberta, o ponto sendo posto na fila (n)
  pointsOpen: false, pointBusy: null,
  // duração escolhida na configuração da sessão: o tempo conta desde que a tela abriu
  clockStart: 0, clock: null
};

export async function mountSession(el, sessionId, nav, { route = 'session' } = {}) {
  clearTimeout(v.poll);
  clearTimeout(v.audioPoll);
  clearInterval(v.clock);
  const same = v.id === sessionId;
  Object.assign(v, { el, nav, id: sessionId, route, s: null, steps: [], busy: false, error: null, gloss: null, dictBusy: null, pointBusy: null });
  if (!same) {
    Object.assign(v, {
      lines: new Set(), allLines: false, looked: new Set(), clockStart: Date.now(), saying: null, sayMsg: {},
      dict: false, dictMsg: {}, dictDraft: {}, pointsOpen: false
    });
  }
  cancelRecording();
  speechInfo().then(() => current() && v.s && reading() && render());
  v.clock = setInterval(tickClock, 20000);
  el.dataset.session = sessionId;
  el.onclick = onClick;
  el.oninput = onInput;
  el.onkeydown = onKeyDown;
  el.innerHTML = `<p class="small ink2">${route === 'reading' ? t('Opening the reading…') : t('Opening the investigation…')}</p>`;
  await load();
}

/** Esta tela ainda é a que está aberta? (a navegação troca o dataset da raiz) */
const current = () => v.el?.dataset.session === v.id;
const reading = () => v.s?.mode === 'reading';

async function load() {
  try {
    setSession(await api(`/api/sessions/${encodeURIComponent(v.id)}`));
    v.error = null;
  } catch (err) {
    v.error = err.message;
  }
  if (!current()) return;
  if (v.s && v.s.status !== 'active') return v.nav.closing(v.id, { replace: true });
  // o endereço segue o modo da sessão (#/leitura/… ou #/investigacao/…)
  if (v.s && reading() !== (v.route === 'reading')) return (reading() ? v.nav.reading : v.nav.session)(v.id, { replace: true });
  render();
  watchPending();
  watchJobs();
}

function setSession(s) {
  v.s = s;
  if (s.lookups) for (const g of s.lookups) v.looked.add(g.word.toLocaleLowerCase());
  if (s.activity) v.steps = s.mode === 'reading' ? readingSteps(s) : buildSteps(s);
}

/** As etapas como a tela as mostra; na previsão, o estudante vê a forma de base e prevê a do livro. */
function buildSteps(s) {
  const rtl = s.topic.language.dir === 'rtl';
  const n = s.activity.length;
  return s.activity.map((st, i) => {
    const data = st.units.map((u) => ({
      text: u.text,
      translit: u.translit && u.translit !== u.text ? u.translit : null,
      gloss: u.gloss,
      translation: u.translation,
      related: u.related,
      label: u.label,
      rtl,
      source: u.source
    }));
    const predict = st.kind === 'test' && data.length > 0 && data.every((d) => d.related?.text);
    return {
      title: `${t('Step {i} of {n}', { i: i + 1, n })} · ${st.title}`,
      name: st.title,
      instruction: st.instruction,
      hints: st.hints || [],
      synthesis: st.kind === 'synthesis',
      reveal: predict ? data : null,
      data: predict
        ? data.map((d) => ({
            text: d.related.text,
            translit: d.related.translit && d.related.translit !== d.related.text ? d.related.translit : null,
            related: { label: d.label || t('form'), text: '?' },
            translation: d.translation,
            rtl
          }))
        : data
    };
  });
}

/** Leitura: o assunto do texto, as perguntas de compreensão e a escrita. */
function readingSteps(s) {
  const n = s.activity.length;
  return s.activity.map((st, i) => ({
    kind: st.kind,
    title: `${t('Step {i} of {n}', { i: i + 1, n })} · ${st.title}`,
    name: st.title,
    instruction: st.instruction,
    hints: st.hints || [],
    words: st.words || [],
    data: []
  }));
}

// ------------------------------------------------------------------ rascunho (só neste navegador)

const draftKey = () => `atlas.draft.${v.id}.${v.s?.step_index}`;

function readDraft() {
  try {
    return localStorage.getItem(draftKey()) || '';
  } catch {
    return '';
  }
}

function writeDraft(text) {
  try {
    if (text) localStorage.setItem(draftKey(), text);
    else localStorage.removeItem(draftKey());
  } catch {
    /* sem armazenamento local: o rascunho só vive na tela */
  }
}

// ------------------------------------------------------------------ tela: partes comuns

/** Depois da previsão, as formas do livro (com a fonte) aparecem junto do retorno do tutor. */
function revealedLine(data) {
  if (!data?.length) return '';
  const lang = langTag(v.s?.topic.language.code);
  return `<div class="flex flex-col gap-1.5">
    <p class="eyebrow">${t('In the book:')}</p>
    ${data
      .map(
        (d) => `<p class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
          <span class="tl text-[19px] ${d.rtl ? 'rtl-text' : ''}" lang="${escapeHtml(lang)}" ${d.rtl ? 'dir="rtl"' : 'dir="auto"'}>${escapeHtml(d.text)}</span>${
            d.translit ? ` <span class="tr text-[15px]">${escapeHtml(d.translit)}</span>` : ''
          }${d.translation ? ` <span class="trn tut small">${tutorMark()}‘${escapeHtml(d.translation)}’</span>` : ''}${
            d.source?.material_id ? ` ${sourceChip(d.source, { term: d.text, short: true })}` : ''
          }</p>`
      )
      .join('')}
  </div>`;
}

/** Páginas consultadas pelo tutor, cada uma abrindo o leitor. */
function sourcesLine(sources) {
  if (!sources?.length) return '';
  return `<div class="flex flex-wrap items-center gap-2"><span class="small muted">${t('Consulted:')}</span> ${sources
    .map((p) => sourceChip(p))
    .join('')}</div>`;
}

/** O que foi respondido e o retorno do tutor: a sua tinta (azul) e a voz do tutor (violeta). */
function historyHtml(s) {
  if (!s.answers.length) return '';
  return `<div class="flex flex-col gap-3">${s.answers
    .map((a) => {
      const tutor = a.pending
        ? `<p class="small" role="status">${t('Asking the tutor…')}</p>`
        : a.failed
          ? `<p class="small text-[var(--miss)]">${escapeHtml(a.failed)}</p>`
          : `<div class="text-[15px] leading-[23px] whitespace-pre-line">${tutorText(a.tutor || '')}</div>`;
      const step = v.steps[a.step];
      return `<div class="flex flex-col gap-2">
        <div class="youq !py-3">
          <p class="you-h">${step ? escapeHtml(step.name) : t('You:')}</p>
          ${reading() && step ? `<p class="small ink2 mt-1">${escapeHtml(step.instruction)}</p>` : ''}
          <p class="mt-1.5" dir="auto">${escapeHtml(a.answer)}</p>
        </div>
        <div class="tutor flex flex-col gap-2.5">
          <div class="tutor-h">${tutorMark()}${t('Tutor · not verified')}</div>
          ${tutor}
          ${revealedLine(step?.reveal)}
          ${sourcesLine(a.sources)}
        </div>
      </div>`;
    })
    .join('')}</div>`;
}

/** A duração escolhida e o tempo desta sentada; passado o tempo, só um aviso (nada se perde). */
function clockText() {
  const m = v.s?.minutes;
  if (!m) return '';
  const passed = Math.floor((Date.now() - v.clockStart) / 60000);
  return passed >= m ? t('the {m} min are up; you can end whenever you like', { m }) : t('{m}-min session · {passed} min so far', { m, passed });
}

function tickClock() {
  if (!current()) return clearInterval(v.clock);
  const el = document.getElementById('session-clock');
  if (el) el.textContent = clockText();
}

/** As etapas: a barra de segmentos e os nomes, com a atual em destaque. */
function stepsHtml(s) {
  const n = v.steps.length;
  if (!n) return '';
  const cur = Math.min(s.step_index, n);
  const segs = v.steps
    .map((_, i) => `<span class="h-[3px] rounded-sm" style="background: ${i < cur ? 'var(--ink2)' : i === cur ? 'var(--accent)' : 'var(--rule)'}"></span>`)
    .join('');
  const names = v.steps
    .map((st, i) => (i === cur ? `<strong class="text-ink font-semibold">${escapeHtml(st.name)}</strong>` : escapeHtml(st.name)))
    .join(' · ');
  return `<div class="flex flex-col gap-2 max-w-[560px]" aria-label="${escapeHtml(t('Step {i} of {n}', { i: Math.min(cur + 1, n), n }))}">
    <div class="grid gap-1" style="grid-template-columns: repeat(${n}, minmax(0, 1fr))">${segs}</div>
    <p class="small ink2">${names}</p>
  </div>`;
}

function headerHtml(s, label, pending, { lead = '' } = {}) {
  const clock = clockText();
  return `<div class="flex flex-col gap-4">
    <div class="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div class="flex flex-col gap-2 min-w-0 max-w-[760px]">
        <p class="eyebrow">${escapeHtml(s.topic.language.name)} · ${escapeHtml(label)}</p>
        <h1 class="h1" dir="auto">${escapeHtml(s.topic.title)}</h1>
        ${lead}
      </div>
      <div class="flex flex-wrap items-center gap-2">
        ${clock ? `<p id="session-clock" class="ref mr-1">${escapeHtml(clock)}</p>` : ''}
        <button data-s="pause" class="${btn}" title="${escapeHtml(t('The session is saved; continue later from where you stopped'))}">${t('Pause')}</button>
        <button data-s="end" class="${btn}" ${pending ? 'disabled' : ''}>${t('End')}</button>
      </div>
    </div>
    ${stepsHtml(s)}
  </div>`;
}

function hintsHtml(step, s, waiting) {
  const total = step.hints.length;
  return {
    button: total > s.hints
      ? `<button data-s="hint" class="${btn}" aria-expanded="false" ${waiting ? 'disabled' : ''}>${t('Show a hint')} <span class="muted small">${t('{i} of {n} used', { i: s.hints, n: total })}</span></button>`
      : '',
    list: s.hints
      ? `<div class="border border-rule rounded-lg px-4 py-3.5 flex flex-col gap-2">${step.hints
          .slice(0, s.hints)
          .map((h, i) => `<div class="tutor-h">${tutorMark()}${t('Hint {i} of {n}', { i: i + 1, n: total })}</div><p class="small">${escapeHtml(h)}</p>`)
          .join('')}</div>`
      : ''
  };
}

function render() {
  const el = v.el;
  if (!v.s) {
    el.innerHTML = `<div class="max-w-[760px] flex flex-col gap-3">
      <div class="alert miss">${t('Could not open the session: {error}', { error: escapeHtml(v.error || t('session not found')) })}</div>
      <button data-s="home" class="${btn} self-start">${t('Back to the start')}</button>
    </div>`;
    return;
  }
  return reading() ? renderReading() : renderDiscovery();
}

// ------------------------------------------------------------------ investigação

function renderDiscovery() {
  const el = v.el;
  const s = v.s;
  const step = v.steps[Math.min(s.step_index, v.steps.length - 1)];
  const pending = s.answers.some((a) => a.pending);
  const waiting = v.busy || pending;
  const hints = hintsHtml(step, s, waiting);
  const lang = langTag(s.topic.language.code);
  const anyGloss = step.data.some((d) => d.gloss);
  const next = v.steps[s.step_index + 1];
  el.innerHTML = `
    <div class="flex flex-col gap-8">
      ${headerHtml(s, step.title, pending, { lead: `<p class="ink2 text-[17px] leading-[26px] prose-w">${escapeHtml(step.instruction)}</p>` })}

      <div class="flex flex-wrap gap-10 items-start">
        <section aria-labelledby="data-h" class="flex-[999_1_560px] min-w-0 flex flex-col">
          <div class="flex flex-wrap items-center justify-between gap-4 pb-3">
            <h2 id="data-h" class="h3">${t('Data')} <span class="muted font-normal">· ${tn('{n} example shown', '{n} examples shown', step.data.length)}</span></h2>
            ${anyGloss ? `<label class="small ink2 flex gap-2 items-center"><input type="checkbox" data-s="gloss" class="w-[18px] h-[18px]" ${v.showGlosses ? 'checked' : ''}> ${t('Glosses')}</label>` : ''}
          </div>
          <div class="border-b border-rule">${step.data.map((d, i) => renderLinguisticDatum(d, i, v.showGlosses, { lang })).join('')}</div>
          ${
            step.reveal
              ? `<p class="small ink2 py-4">${t('The forms from the book appear with the tutor\'s feedback, after your prediction.')}</p>`
              : ''
          }
        </section>

        <section aria-labelledby="nb-h" class="flex-[1_1_340px] lg:max-w-[460px] min-w-0 flex flex-col gap-5">
          <h2 id="nb-h" class="eyebrow">${t('Your notebook')}</h2>
          ${historyHtml(s)}
          ${
            !step.synthesis
              ? `<div class="flex flex-col gap-2.5">
                  <label class="lbl !mb-0" for="answer-box">${step.reveal ? t('Your prediction') : t('Your hypothesis')}</label>
                  ${hints.list}
                  <textarea id="answer-box" class="field min-h-[168px]" dir="auto" ${v.busy ? 'readonly' : ''}>${escapeHtml(readDraft())}</textarea>
                  ${v.error ? `<div class="alert miss">${escapeHtml(v.error)}</div>` : ''}
                  <div class="flex flex-wrap justify-between gap-2">
                    ${hints.button || '<span></span>'}
                    <button data-s="submit" ${waiting ? 'disabled' : ''} class="btn primary sm">${waiting ? t('Asking the tutor…') : t('Send analysis')}</button>
                  </div>
                </div>`
              : `<button data-s="end" class="${btnPrimary} self-start" ${pending ? 'disabled' : ''}>${t('Finish and see the wrap-up')}</button>`
          }
          ${
            next
              ? `<div class="note px-[18px] py-4 flex flex-col gap-1.5">
                  <p class="eyebrow">${t('Next')} · ${escapeHtml(next.name)}</p>
                  <p class="small ink2">${escapeHtml(next.instruction)}</p>
                </div>`
              : ''
          }
          <p class="small muted">${t('Each answer is saved as soon as you send it; pausing or closing the page loses nothing.')}</p>
        </section>
      </div>
    </div>`;
}

// ------------------------------------------------------------------ leitura

// uma palavra: letras, marcas (diacríticos, harakat) e dígitos, com apóstrofo ou hífen no meio
const WORD = /[\p{L}\p{M}\p{N}]+(?:['’\-][\p{L}\p{M}\p{N}]+)*/gu;

/** A linha com cada palavra clicável (a glosa vem do vocabulário do livro ou do tutor). */
function wordsHtml(text, ti, li) {
  let out = '';
  let last = 0;
  for (const m of text.matchAll(WORD)) {
    out += escapeHtml(text.slice(last, m.index));
    const seen = v.looked.has(m[0].toLocaleLowerCase());
    const active = v.gloss && v.gloss.ti === ti && v.gloss.li === li && v.gloss.word === m[0];
    out += `<button type="button" data-w="${ti}:${li}" class="wb ${active ? 'w-sel' : seen ? 'w-tap' : ''}" ${
      active ? 'aria-expanded="true" aria-controls="gloss-panel"' : ''
    }>${escapeHtml(m[0])}</button>`;
    last = m.index + m[0].length;
  }
  return out + escapeHtml(text.slice(last));
}

/** O número impresso da página, quando o PDF o define (como nas fontes do tutor). */
const pageLabel = (s, p) => String(s.book?.labels?.[p] || p);

/** O chip de uma página do livro da lição. */
const bookChip = (s, page, term = '', short = true) =>
  s.book ? sourceChip({ material_id: s.book.id, title: s.book.title, page, label: pageLabel(s, page) }, { term, short }) : '';

/** O que o reconhecedor entendeu da linha lida em voz alta (a última tentativa). */
function spokenHtml(said, key, dir) {
  const take = hasTake(`say:${v.id}:${key}`)
    ? ` · <button data-take="${key}" class="link">${t('play your recording')}</button>`
    : '';
  return `<div class="pt-1 flex flex-col gap-0.5">
    <p class="tl text-[19px] ${dir === 'rtl' ? 'rtl-text' : ''}" lang="${escapeHtml(langTag(v.s.topic.language.code))}" dir="${dir}">${spokenTokensHtml(said)}</p>
    <p dir="ltr" class="small ink2">${escapeHtml(spokenFacts(said))}${
      said.heard ? ` · ${t('heard “{text}”', { text: `<span dir="auto">${escapeHtml(said.heard)}</span>` })}` : ''
    }${take}</p>
  </div>`;
}

/** O nome de quem fala, antes da linha. */
function speakerHtml(ln, dir) {
  return ln.speaker
    ? `<span class="spk ${dir === 'rtl' ? 'ml-2.5' : 'mr-2.5'}">${escapeHtml(ln.speaker)}</span>`
    : '';
}

/** O número da linha: abre e fecha a tradução do tutor. */
function lineNo(key, li, open) {
  return `<button data-tr="${key}" class="ln-no ${open ? 'on' : ''}" aria-expanded="${open}"
    title="${escapeHtml(open ? t('Hide the translation') : t("See the tutor's translation"))}"
    aria-label="${escapeHtml(open ? t('Line {n}, hide the translation', { n: li + 1 }) : t('Line {n}, show the translation', { n: li + 1 }))}">${li + 1}</button>`;
}

const translationHtml = (ln) =>
  `<p dir="ltr" class="trn tut text-[15px] mt-0.5 mb-2">${tutorMark()}${ln.translation ? `‘${escapeHtml(ln.translation)}’` : t('no translation')} <span class="small muted">${t("tutor's translation")}</span></p>`;

/** Ditado: o trecho da linha, o campo para escrever o que ouviu e, depois da primeira tentativa,
 * a linha do livro com as palavras marcadas. */
function dictationLineHtml(ln, ti, li, clip, done, dir, open) {
  const key = `${ti}:${li}`;
  const busy = v.dictBusy === key;
  const msg = v.dictMsg[key];
  const draft = v.dictDraft[key] ?? done?.answer ?? '';
  const lang = escapeHtml(langTag(v.s.topic.language.code));
  const shown = done
    ? `<p class="tl tl-md ${dir === 'rtl' ? 'rtl-text' : ''}" lang="${lang}" dir="${dir}">${speakerHtml(ln, dir)}${spokenTokensHtml(done, { written: true })}</p>
       <p dir="ltr" class="small ink2">${escapeHtml(dictationFacts(done))}${done.tries > 1 ? ` · ${tn('{n} try', '{n} tries', done.tries)}` : ''}</p>`
    : `<p class="small muted pt-1.5">${speakerHtml(ln, dir)}${t('Listen and write the line.')}</p>`;
  return `<li class="ln ${busy ? 'on' : ''}">
    ${lineNo(key, li, open)}
    <span class="pt-0.5">${lineClipButton(clip, { title: t('Listen to line {n}', { n: li + 1 }) })}</span>
    <div class="min-w-0 flex flex-col gap-1.5">
      ${shown}
      ${open ? translationHtml(ln) : ''}
      <div class="flex gap-2 items-center">
        <input data-dict="${key}" type="text" lang="${lang}" dir="${dir}" value="${escapeHtml(draft)}" autocomplete="off" autocapitalize="off" spellcheck="false"
          aria-label="${escapeHtml(t('What you heard in line {n}', { n: li + 1 }))}" placeholder="${escapeHtml(t('What you heard'))}"
          class="field !min-h-[40px] !py-1.5 font-serif text-[18px] ${dir === 'rtl' ? 'rtl-text' : ''}" ${busy ? 'readonly' : ''}>
        <button data-dict-check="${key}" class="${btn} shrink-0" ${busy ? 'disabled' : ''}>${busy ? t('Checking…') : done ? t('Again') : t('Check')}</button>
      </div>
      ${msg ? `<p dir="ltr" class="small text-[var(--miss)]" role="status">${escapeHtml(msg)}</p>` : ''}
    </div>
  </li>`;
}

function textsHtml(s) {
  const dir = s.topic.language.dir === 'rtl' ? 'rtl' : 'ltr';
  const lang = escapeHtml(langTag(s.topic.language.code));
  const spoken = new Map((s.spoken || []).map((x) => [`${x.text}:${x.line}`, x]));
  const dictated = new Map((s.dictation || []).map((x) => [`${x.text}:${x.line}`, x]));
  const la = s.audio || { lines: {}, texts: {} };
  const tracks = s.tracks?.length
    ? trackButtons({ tracks: s.tracks, basis: 'lesson', lesson: s.topic.lesson }, { book: s.book?.title || '', max: 8 })
    : '';
  return (s.texts || [])
    .map((tx, ti) => {
      const pages = [...new Set(tx.lines.map((l) => l.page))];
      const whole = la.texts?.[ti];
      const lines = tx.lines
        .map((ln, li) => {
          const open = v.allLines || v.lines.has(`${ti}:${li}`);
          const key = `${ti}:${li}`;
          const clip = la.lines?.[key];
          if (v.dict && clip) return dictationLineHtml(ln, ti, li, clip, dictated.get(key), dir, open);
          const play = clip ? lineClipButton(clip, { title: t('Listen to line {n}', { n: li + 1 }) }) : '';
          const said = v.aloud ? spoken.get(key) : null;
          const msg = v.aloud ? v.sayMsg[key] : null;
          const mic = v.aloud
            ? `<span class="shrink-0">${micButton({ key: `say:${v.id}:${key}`, attrs: `data-say="${key}"`, label: t('Read'), busy: v.saying === key, compact: true, title: t('Read line {n} aloud', { n: li + 1 }) })}</span>`
            : '';
          const active = v.gloss && v.gloss.ti === ti && v.gloss.li === li;
          return `<li class="ln ${active || v.saying === key ? 'on' : ''}">
            ${lineNo(key, li, open)}
            <span class="pt-0.5">${play}</span>
            <div class="min-w-0">
              <p class="tl tl-md ${dir === 'rtl' ? 'rtl-text' : ''}" lang="${lang}">${speakerHtml(ln, dir)}${wordsHtml(ln.text, ti, li)}</p>
              ${open ? translationHtml(ln) : ''}
              ${said ? spokenHtml(said, key, dir) : ''}
              ${msg ? `<p dir="ltr" class="small ${msg.error ? 'text-[var(--miss)]' : 'ink2'}" role="status">${escapeHtml(msg.text)}</p>` : ''}
            </div>
            ${mic}
          </li>`;
        })
        .join('');
      return `<section class="flex flex-col gap-1.5" aria-label="${escapeHtml(tx.title)}">
        <div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2 ln-pad mb-2">
          <h2 class="eyebrow !text-ink2">${escapeHtml(tx.title)}${tx.kind ? ` · ${escapeHtml(TEXT_KIND()[tx.kind] || tx.kind)}` : ''}</h2>
          <span class="flex flex-wrap gap-1.5">${pages.map((p) => bookChip(s, p)).join('')}</span>
        </div>
        ${ti === 0 && tracks ? `<div class="ln-pad mb-2">${tracks}</div>` : ''}
        ${
          whole
            ? `<div class="ln-pad mb-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
                ${lineClipButton({ id: whole.from }, { to: whole.to, label: t('Listen to the text'), title: `${whole.track}${whole.book ? ` (${whole.book})` : ''}, ${Math.round(whole.start)}–${Math.round(whole.end)} s` })}
                <span class="ref">${escapeHtml(whole.track)}, ${fmtTime(whole.start)}</span>
                <button data-audio-reject="${whole.from}" class="link small" title="${escapeHtml(t('Sets aside the excerpt found for this text; the next search avoids that part of the recording'))}">${t('The audio is not from this text')}</button>
              </div>`
            : ''
        }
        <ol dir="${dir}" class="flex flex-col">${lines}</ol>
      </section>`;
    })
    .join('');
}

/** 754.2 → "12:34". */
function fmtTime(sec) {
  const m = Math.floor(sec / 60);
  return `${m}:${String(Math.floor(sec % 60)).padStart(2, '0')}`;
}

/** O tipo de texto que o modelo dá na preparação da lição (as chaves são do servidor). */
const TEXT_KIND = () => ({ leitura: t('reading'), 'diálogo': t('dialogue') }); // i18n-ok

const AUDIO_STAGES = () => ({
  model: t('Loading speech recognition'),
  transcribe: t("Transcribing the course's tracks"),
  align: t('Looking for the texts in the recording')
});

/** O áudio das linhas: preparar (a primeira vez transcreve as faixas), o andamento, o resultado. */
function audioLine(s) {
  const a = s.audio;
  if (!a?.status?.tracks) return '';
  const st = a.status;
  const job = a.job;
  const link = (act, label, extra = '') => `<button data-s="${act}" ${extra} class="link">${label}</button>`;
  let body;
  if (job?.running) {
    // a busca para quando acha os textos: o total de faixas é só um limite, não o que falta
    const text = job.queued
      ? job.waiting_for
        ? t('Queued, after {task}…', { task: job.waiting_for })
        : t('Queued…')
      : `${AUDIO_STAGES()[job.stage] || t('Starting')}${job.stage === 'transcribe' ? ` · ${t('track {n}', { n: job.done + 1 })}` : ''}…`;
    body = `<span class="text-ink" role="status">${escapeHtml(text)}</span> ${link('audio-cancel', t('cancel'), `data-job="${job.id}"`)}`;
  } else if (st.prepared) {
    const total = (s.texts || []).reduce((n, tx) => n + tx.lines.length, 0);
    const n = Object.keys(a.lines || {}).length;
    body = n
      ? `<span>${tn('{found} of {n} line with the excerpt from the course recording: ▶ plays the line, and the dictation asks you to write what you heard.', '{found} of {n} lines with the excerpt from the course recording: ▶ plays the line, and the dictation asks you to write what you heard.', total, { found: n })}</span>`
      : `<span>${t("This lesson's lines were not found in the course recording.")}</span>`;
    if (st.available) body += ` ${link('audio-prepare', t('Search again'))}`;
  } else if (st.available) {
    body = `<span>${tn('The course has {n} recording.', 'The course has {n} recordings.', st.tracks)}</span> ${link('audio-prepare', t('Find the lines in the recording'))}
      <span>${t("(the computer's speech recognition transcribes the tracks; the first time takes a few minutes)")}</span>`;
  } else {
    body = `<span>${t('The course has recordings, but speech recognition is unavailable: {reason}.', { reason: escapeHtml(st.reason || '') })}</span>`;
  }
  if (job && !job.running && job.error && job.status !== 'cancelled') {
    body += ` <span class="text-[var(--miss)]">${escapeHtml(job.error)}</span>`;
  }
  return `<p id="lesson-audio" class="small ink2 flex flex-wrap items-center gap-x-2 gap-y-1">${ICON.audio} ${body}</p>`;
}

const POINT_STAGES = () => ({ points: t("Looking for the lesson's points") });
const KIND_ORDER = ['grammar', 'use', 'pronunciation'];

/** A situação do tema de exploração de um ponto de gramática, com a ação que cabe. */
function pointTopicHtml(pt) {
  const tp = pt.topic;
  if (!tp) {
    if (pt.kind !== 'grammar') return '';
    const busy = v.pointBusy === pt.n;
    return `<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
      <button data-point-investigate="${pt.n}" class="btn quiet sm !px-0" ${v.pointBusy !== null ? 'disabled' : ''}>${busy ? t('Queueing…') : t('Investigate this point')} ${ICON.arrow}</button>
      <span class="small muted">${t('becomes an exploration topic, built from the books (a few minutes, in the queue)')}</span>
    </div>`;
  }
  const open = `<button data-point-open="${tp.id}" class="link">${escapeHtml(tp.title)}</button>`;
  if (tp.job || tp.status === 'building') {
    const job = tp.job;
    const text = job?.queued ? (job.waiting_for ? t('queued, after {task}', { task: job.waiting_for }) : t('queued')) : t('being built');
    return `<p class="small ink2">${t('Topic {topic}:', { topic: open })} <span role="status">${escapeHtml(text)}…</span></p>`;
  }
  if (tp.status === 'error' || tp.status === 'new') {
    return `<p class="small ink2 flex flex-wrap items-center gap-x-2">${t('Topic {topic}: building did not finish.', { topic: open })}
      <button data-point-investigate="${pt.n}" class="link" ${v.pointBusy !== null ? 'disabled' : ''}>${t('Build again')}</button></p>`;
  }
  const state = tp.state ? stateBadge(tp.state) : '';
  const action = tp.session
    ? `<button data-point-open="${tp.id}" class="btn quiet sm !px-0">${t('continue the investigation')} ${ICON.arrow}</button>`
    : tp.discovery && !tp.investigated
      ? `<button data-point-discover="${tp.id}" class="btn quiet sm !px-0">${t('investigate')} ${ICON.arrow}</button>`
      : '';
  return `<div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
    <span class="flex flex-wrap items-center gap-x-3 gap-y-1">${state}<span class="small ink2">${t('Topic {topic}', { topic: open })}${
      tp.investigated ? ` · ${tp.investigated > 1 ? t('investigated {n} times', { n: tp.investigated }) : t('investigated')}` : ''
    }</span></span>
    ${action}</div>`;
}

function pointHtml(s, pt, dir) {
  const lang = escapeHtml(langTag(s.topic.language.code));
  const page = s.book ? bookChip(s, pt.page, pt.heading) : `<span class="ref">${t('p. {page}', { page: escapeHtml(pt.label) })}</span>`;
  const examples = pt.examples
    .map(
      (ex) => `<li class="flex flex-wrap items-baseline gap-x-2"><span dir="${dir}" lang="${lang}" class="tl text-[20px] ${dir === 'rtl' ? 'rtl-text' : ''}">${escapeHtml(ex.text)}</span>${
        ex.translation ? `<span class="trn tut small">‘${escapeHtml(ex.translation)}’</span>` : ''
      }</li>`
    )
    .join('');
  return `<div class="flex flex-col gap-2.5">
    <div class="flex flex-wrap justify-between items-baseline gap-x-4 gap-y-1.5">
      <h3 class="h3">${escapeHtml(pt.title)} <span class="small muted font-normal">“${escapeHtml(pt.heading)}”</span></h3>
      ${page}
    </div>
    ${pt.summary ? `<p class="small" style="color: var(--tutor)">${tutorMark()}${escapeHtml(pt.summary)} <span class="muted">${t("(tutor's summary)")}</span></p>` : ''}
    <ul class="flex flex-col gap-1">${examples}</ul>
    ${pointTopicHtml(pt)}
  </div>`;
}

/** Os pontos da lição: fechados, só os nomes; abertos, cada um com a página, os exemplos e o tema. */
function pointsHtml(s) {
  const P = s.points;
  if (!P) return '';
  const items = P.items || [];
  const job = P.job;
  const link = (act, label, extra = '') => `<button data-s="${act}" ${extra} class="link">${label}</button>`;
  let status = '';
  if (job?.running) {
    const text = job.queued
      ? job.waiting_for
        ? t('Queued, after {task}…', { task: job.waiting_for })
        : t('Queued…')
      : `${POINT_STAGES()[job.stage] || t("Looking for the lesson's points")}…`;
    status = `<span role="status">${escapeHtml(text)}</span> ${link('points-cancel', t('cancel'), `data-job="${job.id}"`)}`;
  } else if (!P.checked) {
    status = `${link('points-find', t("Find the lesson's points"))} <span>${t('(grammar, usage and pronunciation the lesson explains, checked in the pages)')}</span>`;
  } else if (!items.length) {
    status = `<span>${t("No point checked in the lesson's pages.")}</span> ${link('points-find', t('Search again'))}`;
  }
  if (job && !job.running && job.error && job.status !== 'cancelled') status += ` <span class="text-[var(--miss)]">${escapeHtml(job.error)}</span>`;
  if (!items.length) {
    return `<p id="lesson-points" class="small ink2 flex flex-wrap items-center gap-x-2 gap-y-1">§ ${status}</p>`;
  }
  const dir = s.topic.language.dir === 'rtl' ? 'rtl' : 'ltr';
  const kinds = KIND_ORDER.filter((k) => items.some((p) => p.kind === k));
  const body = v.pointsOpen
    ? kinds
        .map((k) => {
          const list = items.filter((p) => p.kind === k);
          return list
            .map(
              (p, i) => `<div class="grid grid-cols-1 md:grid-cols-[120px_minmax(0,1fr)] gap-x-6 gap-y-2 py-6 border-t border-rule">
                <p class="eyebrow pt-1">${i === 0 ? escapeHtml(p.kind_label) : ''}</p>
                ${pointHtml(s, p, dir)}
              </div>`
            )
            .join('');
        })
        .join('')
    : `<p class="small ink2 py-4 border-t border-rule">${items.map((p) => escapeHtml(p.title)).join(' · ')}</p>`;
  const dropped = (P.checked?.dropped || []).length;
  return `<section id="lesson-points" aria-labelledby="lp-h" class="flex flex-col max-w-[1000px]">
    <div class="flex flex-wrap justify-between items-baseline gap-x-4 gap-y-1 mb-3">
      <h2 id="lp-h" class="h2">${t("The lesson's points")}</h2>
      <button data-s="points" aria-expanded="${v.pointsOpen}" class="btn quiet sm">${v.pointsOpen ? t('Hide') : tn('See the {n} point', 'See the {n} points', items.length)}</button>
    </div>
    <div class="border-b border-rule">${body}</div>
    ${
      v.pointsOpen
        ? `<p class="small muted flex flex-wrap items-center gap-x-2 gap-y-1 mt-3">
            <span>${t("Titles and examples checked in the lesson's pages; the names, translations and summaries come from the tutor.")}${
              dropped ? ` ${tn('{n} proposed point was dropped by the check.', '{n} proposed points were dropped by the check.', dropped)}` : ''
            }</span>
            ${status || link('points-find', t('Search again'))}
          </p>`
        : status
          ? `<p class="small ink2 mt-3">${status}</p>`
          : ''
    }
  </section>`;
}

/** A margem: a glosa da palavra escolhida (no celular, uma folha que sobe de baixo). */
function glossPanel() {
  const g = v.gloss;
  if (!g) return `<p class="small muted hidden lg:block">${t('Select a word for its gloss, a line number for its translation.')}</p>`;
  const rtl = v.s.topic.language.dir === 'rtl';
  const dir = rtl ? 'rtl' : 'auto';
  const lang = escapeHtml(langTag(v.s.topic.language.code));
  let body;
  if (g.loading) body = `<p class="small ink2" role="status">${t('Looking up the gloss…')}</p>`;
  else if (g.error) body = `<div class="alert miss">${escapeHtml(g.error)}</div>`;
  else {
    const fromBook = g.source === 'book';
    const mark = fromBook ? verifiedMark() : tutorMark();
    const source = fromBook
      ? `<div class="flex flex-wrap items-center gap-2"><span class="small muted">${t("from the lesson's vocabulary")}</span>${g.page && v.s.book ? bookChip(v.s, g.page, g.form || g.word, false) : ''}</div>`
      : g.source === 'tutor'
        ? `<div class="tutor-h">${tutorMark()}${t("tutor's gloss, not checked in the book")}</div>`
        : `<p class="small muted">${t("no gloss: with a model configured, the tutor glosses words outside the lesson's vocabulary")}</p>`;
    const formLabel = fromBook ? t('in the vocabulary:') : t('dictionary form:');
    body = `<div class="flex flex-col gap-1.5">
        ${g.form && g.form !== g.word ? `<p class="small"><span class="muted">${formLabel}</span> <span class="tl text-[17px] ${rtl ? 'rtl-text' : ''}" lang="${lang}" dir="${dir}">${escapeHtml(g.form)}</span></p>` : ''}
        ${g.translit ? `<p class="tr text-[15px]">${escapeHtml(g.translit)}</p>` : ''}
        ${g.translation ? `<p class="${fromBook ? 'gl' : 'gl tut'} text-[15px]">${mark}${glossHtml(g.translation)}</p>` : ''}
        ${g.note ? `<p class="small ${fromBook ? 'ink2' : ''}" ${fromBook ? '' : 'style="color: var(--tutor)"'}>${escapeHtml(g.note)}</p>` : ''}
      </div>
      <hr class="hr">
      ${source}`;
  }
  return `<div id="gloss-panel" class="card sheet-sm p-[22px] flex flex-col gap-3.5" role="dialog" aria-label="${escapeHtml(t('Gloss: {word}', { word: g.word }))}" aria-live="polite">
    <div class="flex items-center justify-between gap-3">
      <p class="tl tl-lg ${rtl ? 'rtl-text' : ''}" lang="${lang}" dir="${dir}">${escapeHtml(g.word)}</p>
      <button data-s="gloss-close" class="play !border-transparent" aria-label="${escapeHtml(t('Close the gloss'))}">${ICON.close}</button>
    </div>
    ${body}
  </div>`;
}

const ANSWER_LABEL = () => ({ read: t('What the text is about'), question: t('Your answer'), write: t('Your writing') });
const SUBMIT_LABEL = () => ({ read: t('Send'), question: t('Send answer'), write: t('Send the text') });

function renderReading() {
  const el = v.el;
  const s = v.s;
  const done = s.step_index >= v.steps.length;
  const step = done ? null : v.steps[s.step_index];
  const pending = s.answers.some((a) => a.pending);
  const waiting = v.busy || pending;
  const dir = s.topic.language.dir === 'rtl' ? 'rtl' : 'ltr';
  const lang = escapeHtml(langTag(s.topic.language.code));
  let card;
  if (done) {
    card = `<section class="card p-6 sm:p-7 max-w-[760px] flex flex-wrap items-center justify-between gap-4">
      <p>${t('You have answered all the steps of the lesson.')}</p>
      <button data-s="end" class="${btnPrimary}" ${pending ? 'disabled' : ''}>${t('Finish and see the wrap-up')}</button>
    </section>`;
  } else {
    const hints = hintsHtml(step, s, waiting);
    const words = step.words.length
      ? `<p class="flex flex-wrap gap-2 items-baseline"><span class="small muted">${t('Words to use:')}</span>${step.words
          .map((w) => `<span dir="${dir}" lang="${lang}" class="tag !bg-sunk tl text-[16px] ${dir === 'rtl' ? 'rtl-text' : ''}">${escapeHtml(w)}</span>`)
          .join('')}</p>`
      : '';
    card = `<section aria-labelledby="step-h" class="card p-6 sm:p-7 max-w-[760px] flex flex-col gap-[18px]">
      <p class="eyebrow">${escapeHtml(step.title)}</p>
      <h2 id="step-h" class="h2">${escapeHtml(step.instruction)}</h2>
      ${words}
      ${hints.list}
      <div>
        <label class="lbl" for="answer-box">${ANSWER_LABEL()[step.kind] || t('Your answer')}</label>
        <textarea id="answer-box" rows="${step.kind === 'write' ? 5 : 4}" dir="auto" ${step.kind === 'write' ? `lang="${lang}"` : ''}
          class="field ${step.kind === 'write' ? `font-serif text-[18px] ${dir === 'rtl' ? 'rtl-text' : ''}` : ''}"
          placeholder="${escapeHtml(t('Write freely; nothing is graded.'))}" ${v.busy ? 'readonly' : ''}>${escapeHtml(readDraft())}</textarea>
      </div>
      ${v.error ? `<div class="alert miss">${escapeHtml(v.error)}</div>` : ''}
      <div class="flex flex-wrap justify-between gap-3">
        ${hints.button || '<span></span>'}
        <button data-s="submit" ${waiting ? 'disabled' : ''} class="${btnPrimary}">${waiting ? t('Asking the tutor…') : SUBMIT_LABEL()[step.kind] || t('Send')}</button>
      </div>
    </section>`;
  }
  const anyTranslation = (s.texts || []).some((tx) => tx.lines.some((l) => l.translation));
  const hasDict = Object.keys(s.audio?.lines || {}).length > 0;
  const mode = v.dict ? 'dict' : v.aloud ? 'aloud' : 'read';
  const modes = [
    ['read', t('Read'), true],
    ['dict', t('Dictation'), hasDict],
    ['aloud', t('Read aloud'), speechReady()]
  ].filter(([, , ok]) => ok);
  el.innerHTML = `
    <div class="flex flex-col gap-8">
      ${headerHtml(s, done ? `${t('reading')} · ${t('wrap-up')}` : `${t('reading')} · ${step.title}`, pending)}

      <div class="flex flex-col gap-2">
        <div class="flex flex-wrap items-center gap-x-6 gap-y-3 py-3.5 border-y border-rule">
          ${
            modes.length > 1
              ? `<div class="seg" role="group" aria-label="${escapeHtml(t('Reading mode'))}">${modes
                  .map(([k, label]) => `<button data-s="mode" data-mode="${k}" aria-pressed="${mode === k}">${label}</button>`)
                  .join('')}</div>`
              : ''
          }
          <div class="flex-1"></div>
          ${anyTranslation ? `<button data-s="all-lines" class="btn quiet sm">${v.allLines ? t('Hide the translations') : t('Show all translations')}</button>` : ''}
        </div>
        <p class="small muted">${t('Select a word for its gloss, a line number for its translation. Keys: J / K move between lines, Esc closes the margin.')}</p>
        ${
          v.aloud
            ? `<p class="small ink2 prose-w">${t("Record one line at a time (Read, then Stop when you finish). The server's speech recognizer marks the words it understood: {ok}, {near}, {missed}. It is a hint about pronunciation, not a grade; the recording is not kept.", {
                ok: t('recognized'),
                near: `<span class="w-sim">${t('similar')}</span>`,
                missed: `<span class="w-unr">${t('not recognized')}</span>`
              })}</p>`
            : ''
        }
        ${
          v.dict
            ? `<p class="small ink2 prose-w">${t("Dictation: tap ▶, listen to the line as many times as you like and write what you heard. Check marks each word of the book's line: {ok}, {near} (an accent or one letter), {missed}. The line only appears after the first try.", {
                ok: t('right'),
                near: `<span class="w-al">${t('almost')}</span>`,
                missed: `<span class="w-mi">${t('missing or different')}</span>`
              })}</p>`
            : ''
        }
        ${audioLine(s)}
      </div>

      <div class="flex flex-wrap gap-10 items-start">
        <div class="flex-[999_1_560px] min-w-0 max-w-[780px] flex flex-col gap-10">${textsHtml(s)}</div>
        <aside class="reading-margin flex-[1_1_300px] lg:max-w-[380px] lg:sticky lg:top-[92px] flex flex-col gap-4" aria-label="${escapeHtml(t('Margin'))}">
          ${glossPanel()}
        </aside>
      </div>

      ${pointsHtml(s)}
      ${s.answers.length ? `<section class="max-w-[760px] flex flex-col gap-3"><h2 class="eyebrow">${t('Your answers')}</h2>${historyHtml(s)}</section>` : ''}
      ${card}
      <p class="small muted max-w-[760px]">${t("Every answer, gloss looked up, line read aloud and dictation line is saved right away; pausing or closing the page loses nothing. The translations and the glosses outside the book's vocabulary come from the tutor and may contain errors.")}</p>
    </div>`;
}

/** Glosa de uma palavra do texto (POST: a consulta entra no balanço). */
async function lookup(word, ti, li) {
  v.gloss = { word, ti, li, loading: true };
  render();
  try {
    const g = await api(`/api/sessions/${encodeURIComponent(v.id)}/lookups`, {
      method: 'POST',
      body: { word, text: ti, line: li },
      timeout: 120000
    });
    if (v.gloss?.word !== word || v.gloss.ti !== ti || v.gloss.li !== li) return; // outra palavra foi pedida
    v.gloss = { ...g, word, ti, li };
    v.looked.add(word.toLocaleLowerCase());
  } catch (err) {
    if (v.gloss?.word !== word) return;
    v.gloss = { word, ti, li, error: err.message };
  }
  if (current()) render();
}

// ------------------------------------------------------------------ leitura em voz alta

async function say(key) {
  if (v.saying) return;
  const recKey = `say:${v.id}:${key}`;
  if (recordingKey() === recKey) {
    const blob = await stopRecording();
    if (!blob || !current()) return current() && render();
    keepTake(recKey, blob);
    const [ti, li] = key.split(':').map(Number);
    v.saying = key;
    delete v.sayMsg[key];
    render();
    try {
      const r = await sendAudio(`/api/sessions/${encodeURIComponent(v.id)}/read-aloud`, blob, { text: ti, line: li });
      v.s.spoken = r.spoken;
      if (r.silent) v.sayMsg[key] = { text: t("Couldn't hear any speech in the recording. Try again, closer to the microphone.") };
    } catch (err) {
      v.sayMsg[key] = { text: err.message, error: true };
    }
    v.saying = null;
    if (current()) render();
    return;
  }
  delete v.sayMsg[key];
  try {
    await startRecording(recKey, { onTick: (s) => tickLabel(v.el, s), onLimit: () => say(key) });
  } catch (err) {
    v.sayMsg[key] = { text: micError(err), error: true };
  }
  render();
}

// ------------------------------------------------------------------ ditado e áudio das linhas

async function dictate(key) {
  if (v.dictBusy) return;
  const answer = (v.el.querySelector(`[data-dict="${key}"]`)?.value || '').trim();
  if (!answer) {
    v.dictMsg[key] = t('Write what you heard.');
    return render();
  }
  const [ti, li] = key.split(':').map(Number);
  v.dictBusy = key;
  v.dictDraft[key] = answer;
  delete v.dictMsg[key];
  render();
  let right = false;
  try {
    const r = await api(`/api/sessions/${encodeURIComponent(v.id)}/dictation`, { method: 'POST', body: { text: ti, line: li, answer } });
    v.s.dictation = r.dictation;
    right = r.result.right;
    delete v.dictDraft[key];
  } catch (err) {
    v.dictMsg[key] = err.message;
  }
  v.dictBusy = null;
  if (!current()) return;
  render();
  // certa: a próxima linha do ditado; senão, a mesma, para tentar de novo
  const inputs = [...v.el.querySelectorAll('[data-dict]')];
  const i = inputs.findIndex((x) => x.dataset.dict === key);
  const target = right ? inputs[i + 1] : inputs[i];
  target?.focus();
  if (!right) target?.select();
}

/** Enquanto o áudio da lição é preparado, só a linha do andamento muda (o resto da tela fica). */
/** Tarefas da leitura em andamento: o áudio das linhas, a busca dos pontos, a montagem dos temas dos pontos. */
function running(s) {
  return {
    audio: !!s?.audio?.job?.running,
    points: !!s?.points?.job?.running || (s?.points?.items || []).some((p) => p.topic?.job || p.topic?.status === 'building')
  };
}

/** Acompanha as tarefas e atualiza só a parte delas na tela (a leitura continua enquanto isso). */
function watchJobs() {
  clearTimeout(v.audioPoll);
  const was = running(v.s);
  if (!was.audio && !was.points) return;
  v.audioPoll = setTimeout(async () => {
    if (!current()) return;
    try {
      setSession(await api(`/api/sessions/${encodeURIComponent(v.id)}`));
    } catch {
      /* tenta de novo no próximo ciclo */
    }
    if (!current()) return;
    if (was.audio && !running(v.s).audio) {
      render(); // os trechos chegaram
    } else {
      for (const [sel, html] of [['#lesson-audio', audioLine(v.s)], ['#lesson-points', pointsHtml(v.s)]]) {
        const node = v.el.querySelector(sel);
        if (node) node.outerHTML = html;
      }
    }
    watchJobs();
  }, 2000);
}

async function audioAction(fn) {
  try {
    await fn();
    setSession(await api(`/api/sessions/${encodeURIComponent(v.id)}`));
  } catch (err) {
    v.error = err.message;
  }
  if (!current()) return;
  render();
  watchJobs();
}

/** Põe um ponto de gramática na fila como tema de exploração; a leitura continua. */
async function investigatePoint(n) {
  v.pointBusy = n;
  v.error = null;
  render();
  try {
    await api(`/api/topics/${v.s.topic.id}/points/${n}`, { method: 'POST', body: {} });
    setSession(await api(`/api/sessions/${encodeURIComponent(v.id)}`));
  } catch (err) {
    v.error = t("Could not build the point's topic: {error}", { error: err.message });
  }
  v.pointBusy = null;
  if (!current()) return;
  render();
  watchJobs();
}

// ------------------------------------------------------------------ eventos

/** Uma resposta sem retorno do tutor (por exemplo, depois de recarregar a página): espera por ele. */
function watchPending() {
  clearTimeout(v.poll);
  if (!v.s?.answers.some((a) => a.pending) || v.busy) return;
  v.poll = setTimeout(async () => {
    if (!current() || v.busy) return;
    try {
      setSession(await api(`/api/sessions/${encodeURIComponent(v.id)}`));
    } catch {
      /* tenta de novo no próximo ciclo */
    }
    if (!current()) return;
    render();
    watchPending();
  }, 2500);
}

function onInput(e) {
  if (e.target.id === 'answer-box') writeDraft(e.target.value);
  if (e.target.dataset?.dict) v.dictDraft[e.target.dataset.dict] = e.target.value;
}

function onKeyDown(e) {
  if (e.key === 'Enter' && e.target.dataset?.dict) {
    e.preventDefault();
    dictate(e.target.dataset.dict);
    return;
  }
  if (!current() || !v.s || !reading() || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target.closest('input, textarea, select, [contenteditable]')) return;
  if (e.key === 'Escape' && v.gloss) {
    v.gloss = null;
    render();
    return;
  }
  const k = e.key.toLowerCase();
  if (k !== 'j' && k !== 'k') return;
  const nums = [...v.el.querySelectorAll('[data-tr]')];
  if (!nums.length) return;
  e.preventDefault();
  const i = nums.indexOf(document.activeElement.closest('[data-tr]') || document.activeElement);
  const next = i < 0 ? 0 : Math.max(0, Math.min(nums.length - 1, i + (k === 'j' ? 1 : -1)));
  nums[next].focus();
  nums[next].scrollIntoView({ block: 'nearest' });
}

/** Pausar ou descartar volta ao lugar de onde a sessão veio: o percurso ou o tema. */
function leave(s) {
  return s.mode === 'reading' && s.topic.path_id ? v.nav.path(s.topic.path_id) : v.nav.topic(s.topic.id);
}

async function onClick(e) {
  const src = e.target.closest('[data-source-material]');
  if (src) {
    const d = src.dataset;
    return openReader({ materialId: Number(d.sourceMaterial), page: Number(d.sourcePage), terms: d.sourceTerm ? [d.sourceTerm] : [] });
  }
  const w = e.target.closest('[data-w]');
  if (w) {
    const [ti, li] = w.dataset.w.split(':').map(Number);
    return lookup(w.textContent, ti, li);
  }
  const sayBtn = e.target.closest('[data-say]');
  if (sayBtn) return say(sayBtn.dataset.say);
  const takeBtn = e.target.closest('[data-take]');
  if (takeBtn) return playTake(`say:${v.id}:${takeBtn.dataset.take}`);
  const check = e.target.closest('[data-dict-check]');
  if (check) return dictate(check.dataset.dictCheck);
  const reject = e.target.closest('[data-audio-reject]');
  if (reject) return audioAction(() => api(`/api/line-clips/${reject.dataset.audioReject}/reject`, { method: 'POST', body: {} }));
  const pointBtn = e.target.closest('[data-point-investigate]');
  if (pointBtn) return investigatePoint(Number(pointBtn.dataset.pointInvestigate));
  const pointOpen = e.target.closest('[data-point-open]');
  if (pointOpen) return v.nav.topic(Number(pointOpen.dataset.pointOpen));
  const pointDiscover = e.target.closest('[data-point-discover]');
  if (pointDiscover) return v.nav.discover({ id: Number(pointDiscover.dataset.pointDiscover) });
  const tr = e.target.closest('[data-tr]');
  if (tr) {
    const key = tr.dataset.tr;
    if (v.allLines) {
      // com todas abertas, fechar uma linha fecha só ela
      v.allLines = false;
      v.s.texts.forEach((tx, ti) => tx.lines.forEach((_, li) => v.lines.add(`${ti}:${li}`)));
    }
    if (v.lines.has(key)) v.lines.delete(key);
    else v.lines.add(key);
    return render();
  }
  const act = e.target.closest('[data-s]')?.dataset.s;
  if (!act) return;
  const s = v.s;
  if (act === 'home') return v.nav.home();
  if (act === 'pause') return leave(s);
  if (act === 'gloss') {
    v.showGlosses = !v.showGlosses;
    return render();
  }
  if (act === 'gloss-close') {
    v.gloss = null;
    return render();
  }
  if (act === 'mode') {
    const mode = e.target.closest('[data-mode]').dataset.mode;
    if (v.aloud && mode !== 'aloud') cancelRecording();
    v.aloud = mode === 'aloud';
    v.dict = mode === 'dict';
    render();
    if (v.dict) v.el.querySelector('[data-dict]')?.focus();
    return;
  }
  if (act === 'audio-prepare') {
    return audioAction(() => api(`/api/topics/${s.topic.id}/lesson-audio`, { method: 'POST', body: {} }));
  }
  if (act === 'audio-cancel' || act === 'points-cancel') {
    return audioAction(() => api(`/api/jobs/${e.target.closest('[data-job]').dataset.job}/cancel`, { method: 'POST', body: {} }));
  }
  if (act === 'points') {
    v.pointsOpen = !v.pointsOpen;
    return render();
  }
  if (act === 'points-find') {
    v.pointsOpen = true;
    return audioAction(() => api(`/api/topics/${s.topic.id}/points`, { method: 'POST', body: {} }));
  }
  if (act === 'all-lines') {
    v.allLines = !v.allLines;
    if (!v.allLines) v.lines.clear();
    return render();
  }
  if (act === 'hint') return send(`/api/sessions/${encodeURIComponent(v.id)}/hints`, {});
  if (act === 'submit') {
    const answer = v.el.querySelector('#answer-box')?.value.trim();
    if (!answer) return;
    const step = s.step_index;
    const ok = await send(`/api/sessions/${encodeURIComponent(v.id)}/answers`, { step, answer }, 180000);
    if (ok) {
      try {
        localStorage.removeItem(`atlas.draft.${v.id}.${step}`);
      } catch {
        /* nada guardado */
      }
    }
    return;
  }
  if (act === 'end') {
    cancelRecording();
    v.busy = true;
    try {
      const res = await api(`/api/sessions/${encodeURIComponent(v.id)}/close`, { method: 'POST', body: {} });
      v.busy = false;
      if (res.status === 'discarded') return leave(s);
      return v.nav.closing(v.id);
    } catch (err) {
      v.busy = false;
      v.error = t('Could not end: {error}', { error: err.message });
      if (current()) render();
    }
  }
}

/** POST que devolve a sessão atualizada; em caso de falha, relê a sessão (a resposta pode ter ficado guardada). */
async function send(url, body, timeout) {
  v.busy = true;
  v.error = null;
  render();
  let ok = true;
  try {
    setSession(await api(url, { method: 'POST', body, timeout }));
  } catch (err) {
    ok = false;
    v.error = err.message;
    try {
      setSession(await api(`/api/sessions/${encodeURIComponent(v.id)}`));
    } catch {
      /* fica a mensagem de erro */
    }
  }
  v.busy = false;
  if (!current()) return ok;
  if (v.s.status !== 'active') {
    v.nav.closing(v.id, { replace: true });
    return ok;
  }
  render();
  watchPending();
  return ok;
}
