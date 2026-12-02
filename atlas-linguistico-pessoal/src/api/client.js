/**
 * Cliente HTTP para o servidor do Isogloss (FastAPI em server/).
 */
import { lang, t } from '../i18n/index.js';

export class ApiError extends Error {
  constructor(message, { status = 0, offline = false } = {}) {
    super(message);
    this.status = status;
    this.offline = offline;
  }
}

/** `raw`: um Blob enviado como está (a gravação da fala), em vez de `body` em JSON.
 * Cada pedido leva a língua da interface: o servidor responde nela (mensagens de erro, porquês). */
export async function api(path, { method = 'GET', params, body, raw, timeout = 15000 } = {}) {
  const url = new URL(path, window.location.origin);
  for (const [k, v] of Object.entries(params || {})) {
    if (v !== undefined && v !== null && v !== '' && v !== false) url.searchParams.set(k, v);
  }
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  const headers = { 'X-Atlas-Lang': lang() };
  if (raw) headers['Content-Type'] = raw.type || 'application/octet-stream';
  else if (body) headers['Content-Type'] = 'application/json';
  let res;
  try {
    res = await fetch(url, {
      method,
      headers,
      body: raw || (body ? JSON.stringify(body) : undefined),
      signal: ctrl.signal
    });
  } catch {
    throw new ApiError(t('The Isogloss server is unavailable.'), { offline: true });
  } finally {
    clearTimeout(timer);
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    // Sem corpo JSON num 5xx = o proxy do Vite não alcançou o servidor Python.
    const offline = res.status >= 500 && !data;
    throw new ApiError(
      data?.detail || (offline ? t('The Isogloss server is unavailable.') : t('Error {status}', { status: res.status })),
      { status: res.status, offline }
    );
  }
  return data;
}

export const offlineHint = () =>
  t('Start the server with {command} in the {folder} folder.', {
    command: '<code>uv run isogloss start</code>',
    folder: '<code>server/</code>'
  });
