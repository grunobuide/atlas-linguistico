import { api } from '../api/client.js';
import { escapeHtml } from './LinguisticDatum.js';
import { t, tn } from '../i18n/index.js';

/**
 * Fala do estudante: grava pelo microfone (MediaRecorder) e envia a gravação crua ao servidor,
 * que a transcreve com o reconhecedor de fala local e a descarta (server/atlas/learn/speaking.py).
 * A gravação fica só nesta aba, para o estudante se ouvir de novo; nada vai para o disco.
 *
 * Uma gravação por vez em toda a aplicação; trocar de tela cancela a que estiver em curso.
 */

let info = null;
let infoAsk = null;

/** O servidor tem o reconhecedor? ({available, reason, max_seconds}); consultado uma vez. */
export function speechInfo() {
  if (info) return Promise.resolve(info);
  infoAsk ||= api('/api/speech')
    .then((d) => (info = d))
    .catch(() => {
      infoAsk = null;
      return { available: false, reason: t('server unavailable') };
    });
  return infoAsk;
}

/** Já sabido (sem esperar): para decidir na hora de desenhar a tela. */
export const speechReady = () => Boolean(info?.available) && micSupported();

export const micSupported = () => Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);

const rec = { key: null, recorder: null, stream: null, chunks: [], started: 0, timer: null };

export const recordingKey = () => rec.key;
export const recordingSeconds = () => (rec.key ? Math.floor((Date.now() - rec.started) / 1000) : 0);

const TYPES = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/webm', 'audio/mp4'];

/**
 * Começa a gravar. `onTick(segundos)` a cada meio segundo; `onLimit()` quando passa do tempo
 * máximo (quem chamou para e envia).
 */
export async function startRecording(key, { onTick, onLimit } = {}) {
  cancelRecording();
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 }
  });
  const mimeType = TYPES.find((ty) => window.MediaRecorder.isTypeSupported?.(ty));
  const recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
  Object.assign(rec, { key, recorder, stream, chunks: [], started: Date.now() });
  recorder.ondataavailable = (e) => e.data?.size && rec.chunks.push(e.data);
  recorder.start();
  const limit = (info?.max_seconds || 30) - 2;
  rec.timer = setInterval(() => {
    const s = recordingSeconds();
    onTick?.(s);
    if (s >= limit) onLimit?.();
  }, 500);
  // o reconhecedor carrega enquanto o estudante fala (só na primeira vez demora)
  api('/api/speech/warm', { method: 'POST', body: {} }).catch(() => null);
}

/** Para e devolve a gravação (Blob), ou null se nada estava sendo gravado. */
export function stopRecording() {
  const r = rec.recorder;
  if (!r) return Promise.resolve(null);
  return new Promise((resolve) => {
    r.onstop = () => {
      const blob = new Blob(rec.chunks, { type: r.mimeType || 'audio/webm' });
      cleanup();
      resolve(blob.size ? blob : null);
    };
    if (r.state === 'inactive') r.onstop();
    else r.stop();
  });
}

export function cancelRecording() {
  const r = rec.recorder;
  if (r && r.state !== 'inactive') {
    r.onstop = null;
    try {
      r.stop();
    } catch {
      /* já parado */
    }
  }
  cleanup();
}

function cleanup() {
  clearInterval(rec.timer);
  rec.stream?.getTracks().forEach((tr) => tr.stop());
  Object.assign(rec, { key: null, recorder: null, stream: null, chunks: [], timer: null });
}

/** Mensagem para o estudante quando o microfone não abre. */
export function micError(err) {
  if (err?.name === 'NotAllowedError' || err?.name === 'SecurityError')
    return t('The browser did not allow the microphone. Allow the microphone for this site and try again.');
  if (err?.name === 'NotFoundError') return t('No microphone found.');
  if (err?.name === 'NotReadableError') return t('The microphone is busy with another program.');
  return t('Could not record: {error}', { error: err?.message || err });
}

/** Envia a gravação crua (o servidor responde com o que entendeu). */
export function sendAudio(path, blob, params) {
  return api(path, { method: 'POST', params, raw: blob, timeout: 120000 });
}

// ------------------------------------------------------------------ ouvir a própria gravação

const takes = new Map();
let playing = null;

export function keepTake(key, blob) {
  if (takes.has(key)) URL.revokeObjectURL(takes.get(key));
  takes.set(key, URL.createObjectURL(blob));
}

export const hasTake = (key) => takes.has(key);

export function playTake(key) {
  const url = takes.get(key);
  if (!url) return;
  playing?.pause();
  playing = new Audio(url);
  playing.play().catch(() => null);
}

// ------------------------------------------------------------------ partes da tela

export const MIC_ICON = `<svg aria-hidden="true" viewBox="0 0 24 24" class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>`;

/** Botão de gravar: parado (microfone), gravando (quadrado e segundos) ou enviando. */
export function micButton({ key, attrs, label = t('Speak'), busy = false, compact = false, title = t('Record your speech') }) {
  const on = rec.key === key;
  const text = busy ? t('Listening…') : on ? t('Stop · {s} s', { s: recordingSeconds() }) : label;
  const cls = on ? '!border-[var(--miss)] !bg-[var(--miss-soft)] !text-[var(--miss)]' : '';
  return `<button type="button" ${attrs} ${busy ? 'disabled' : ''} aria-pressed="${on}"
    title="${escapeHtml(on ? t('Stop and check') : title)}" aria-label="${escapeHtml(on ? t('Stop and check') : title)}"
    class="btn ${compact ? 'xs' : 'sm'} ${cls}">${
      on ? '<span class="w-2.5 h-2.5 rounded-sm bg-[var(--miss)]" aria-hidden="true"></span>' : MIC_ICON
    }<span data-mic-label${compact && !on && !busy ? ' class="sr-only sm:not-sr-only"' : ''}>${escapeHtml(text)}</span></button>`;
}

/** Atualiza só o rótulo do botão que está gravando (sem redesenhar a tela). */
export function tickLabel(root, seconds) {
  const label = root?.querySelector('[aria-pressed="true"] [data-mic-label]');
  if (label) label.textContent = t('Stop · {s} s', { s: seconds });
}

/** As marcas nas palavras: o certo fica sem marca, para a atenção ir às duas ou três que importam. */
const TOKEN = { ok: '', near: 'w-sim', missed: 'w-unr', skip: 'w-skip' };
const WRITTEN = { ok: '', near: 'w-al', missed: 'w-mi', skip: 'w-skip' };
const TOKEN_TITLE = () => ({ ok: t('recognized'), near: t('similar'), missed: t('not recognized'), skip: t('not checked') });

const WRITTEN_TITLE = () => ({ ok: t('right'), near: t('almost'), missed: t('missing or different'), skip: t('not checked') });

/** Uma linha lida em voz alta: cada palavra como o reconhecedor a entendeu (`written`: no ditado,
 * como o estudante a escreveu). */
export function spokenTokensHtml(entry, { written = false } = {}) {
  return entry.tokens
    .map((tok) => {
      const title =
        tok.status === 'near' && tok.heard
          ? written
            ? t('almost: you wrote “{text}”', { text: tok.heard })
            : t('similar: heard “{text}”', { text: tok.heard })
          : (written ? WRITTEN_TITLE() : TOKEN_TITLE())[tok.status];
      return `<span class="${(written ? WRITTEN : TOKEN)[tok.status] || ''}" title="${escapeHtml(title)}">${escapeHtml(tok.text)}${
        tok.status !== 'ok' ? `<span class="sr-only"> (${escapeHtml(title)})</span>` : ''
      }</span>`;
    })
    .join(' ');
}

/** Ditado: "6 de 7 palavras certas (1 quase)". */
export function dictationFacts(entry) {
  const near = entry.tokens.filter((tok) => tok.status === 'near').length;
  const ok = entry.tokens.filter((tok) => tok.status === 'ok').length;
  return `${tn('{ok} of {n} word right', '{ok} of {n} words right', entry.total, { ok })}${
    near ? ` (${t('{n} almost: an accent or a letter', { n: near })})` : ''
  }`;
}

/** "7 de 8 palavras reconhecidas (1 parecida)". */
export function spokenFacts(entry) {
  const near = entry.tokens.filter((tok) => tok.status === 'near').length;
  const ok = entry.tokens.filter((tok) => tok.status === 'ok').length;
  return `${tn('{ok} of {n} word recognized', '{ok} of {n} words recognized', entry.total, { ok: ok + near })}${
    near ? ` (${tn('{n} similar', '{n} similar', near)})` : ''
  }`;
}
