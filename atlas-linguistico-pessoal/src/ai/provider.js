import { api } from '../api/client.js';

/**
 * O tutor roda no servidor: as chaves de API ficam em server/.env e nunca passam pelo
 * navegador. Aqui só escolhemos provedor e modelo; o tutor responde dentro da investigação
 * (views/session.js → /api/sessions/{id}/answers).
 */

export async function fetchAIConfig() {
  try {
    return await api('/api/ai/config');
  } catch {
    return null; // servidor fora do ar
  }
}

export async function saveAIConfig({ provider, model }) {
  return api('/api/ai/config', { method: 'PUT', body: { provider, model } });
}
