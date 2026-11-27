"""Provedores não-Anthropic via HTTP: OpenAI-compatível (Ollama, LM Studio, OpenRouter) e Gemini."""

from __future__ import annotations

import re

import httpx

from .errors import ProviderError
from ..i18n import tr

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


async def openai_compat(
    *,
    system: str,
    user: str,
    model: str,
    base_url: str,
    api_key: str,
    reasoning_effort: str = "",
    schema: dict | None = None,
) -> str:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    body: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if reasoning_effort:
        # Modelos de raciocínio locais (qwen3.x no Ollama) podem pensar até estourar o contexto.
        body["reasoning_effort"] = reasoning_effort
    if schema:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "resposta", "strict": True, "schema": schema},
        }
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            r = await client.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, json=body)
    except httpx.HTTPError as e:
        raise ProviderError(tr("Sem conexão com {url} ({error}).", url=base_url, error=type(e).__name__)) from e
    if r.status_code >= 400:
        raise ProviderError(tr("Erro do provedor compatível ({status}): {error}", status=r.status_code, error=r.text[:200]))
    choice = (r.json().get("choices") or [{}])[0]
    content = choice.get("message", {}).get("content") or ""
    text = _THINK.sub("", content).strip()  # alguns servidores devolvem <think> no conteúdo
    if not text:
        reason = choice.get("finish_reason")
        if reason == "length":
            raise ProviderError(tr("Resposta vazia do modelo (finish_reason={reason}): o modelo gastou o limite "
                                   "raciocinando; reduza ATLAS_OPENAI_REASONING_EFFORT.", reason=reason))
        raise ProviderError(tr("Resposta vazia do modelo (finish_reason={reason}).", reason=reason))
    return text


async def gemini(
    *, system: str, user: str, model: str, api_key: str, schema: dict | None = None
) -> str:
    if not api_key:
        raise ProviderError(tr("GEMINI_API_KEY não configurada em server/.env."))
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    # o formato do JSON vai descrito no prompt; aqui só se exige JSON
                    **({"generationConfig": {"responseMimeType": "application/json"}} if schema else {}),
                },
            )
    except httpx.HTTPError as e:
        raise ProviderError(tr("Sem conexão com o Gemini ({error}).", error=type(e).__name__)) from e
    if r.status_code >= 400:
        raise ProviderError(tr("Erro Gemini ({status}): {error}", status=r.status_code, error=r.text[:200]))
    parts = ((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts).strip()
    if not text:
        raise ProviderError(tr("Resposta vazia do Gemini."))
    return text
