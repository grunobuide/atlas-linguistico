"""Ollama local pela API nativa (/api/chat).

A rota OpenAI-compatível do Ollama ignora `num_ctx` e fica presa ao contexto padrão
(4096 tokens), curto demais para extrair exemplos de uma página inteira.
"""

from __future__ import annotations

import re

import httpx

from .errors import ProviderError
from ..i18n import tr

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


async def generate(
    *,
    system: str,
    user: str,
    model: str,
    base_url: str,
    num_ctx: int,
    schema: dict | None = None,
    timeout: float = 600,
) -> str:
    body: dict = {
        "model": model,
        "stream": False,
        "think": False,  # modelos de raciocínio (qwen3.x) respondem direto
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "options": {"num_ctx": num_ctx},
    }
    if schema:
        body["format"] = schema
        body["options"]["temperature"] = 0.2
    url = f"{base_url.rstrip('/')}/api/chat"
    last = ""
    for _ in range(2):  # a primeira chamada às vezes falha enquanto o modelo carrega
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.post(url, json=body)
        except httpx.HTTPError as e:
            raise ProviderError(tr("Sem conexão com o Ollama em {url} ({error}).", url=base_url, error=type(e).__name__)) from e
        data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        content = (data.get("message") or {}).get("content")
        if r.status_code < 400 and content is not None:
            text = _THINK.sub("", content).strip()
            if text:
                return text
            last = tr("resposta vazia (done_reason={reason})", reason=data.get("done_reason"))
        else:
            last = data.get("error") or r.text[:200]
    raise ProviderError(f"Ollama ({model}): {last}")
