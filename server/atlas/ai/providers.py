"""Registro de provedores de IA e escolha em tempo de execução.

As chaves ficam só no servidor (server/.env). O navegador escolhe provedor e modelo,
nunca vê credenciais.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3

from ..config import Settings
from ..db import get_setting, set_setting
from . import anthropic_provider, http_providers, ollama_provider
from .errors import ProviderError
from .prompts import TutorRequest, build_system_prompt, build_user_prompt
from .. import i18n
from ..i18n import N_, tr
from ..learn.support import support_lang, voice

PROVIDERS: dict[str, str] = {
    "mock": N_("Mock (offline, para testar fluxos)"),
    "anthropic": "Anthropic Claude",
    "ollama": N_("Ollama (local, API nativa)"),
    "openai_compat": N_("OpenAI-compatível (Ollama, LM Studio, OpenRouter)"),
    "gemini": "Google Gemini",
}


def default_model(provider: str, s: Settings) -> str:
    return {
        "mock": "mock",
        "anthropic": s.anthropic_model,
        "ollama": s.ollama_model,
        "openai_compat": s.openai_model,
        "gemini": s.gemini_model,
    }[provider]


def describe(conn: sqlite3.Connection, s: Settings) -> dict:
    current = get_setting(conn, "ai.provider", s.ai_provider)
    if current not in PROVIDERS:
        current = "mock"
    providers = []
    for pid, label in PROVIDERS.items():
        configured, note = True, None
        if pid == "anthropic" and not s.anthropic_api_key:
            note = tr("Sem ANTHROPIC_API_KEY em server/.env — funciona só com `ant auth login`.")
        if pid == "gemini" and not s.gemini_api_key:
            configured, note = False, tr("Defina GEMINI_API_KEY em server/.env.")
        if pid == "ollama":
            note = tr("{url} · contexto de {n} tokens", url=s.ollama_url, n=s.ollama_num_ctx)
        if pid == "openai_compat":
            note = f"Endpoint: {s.openai_base_url}"
        providers.append(
            {
                "id": pid,
                "label": tr(label),
                "configured": configured,
                "note": note,
                "model": get_setting(conn, f"ai.model.{pid}") or default_model(pid, s),
            }
        )
    model = next(p["model"] for p in providers if p["id"] == current)
    return {"provider": current, "model": model, "providers": providers}


def update(conn: sqlite3.Connection, provider: str, model: str | None) -> None:
    if provider not in PROVIDERS:
        raise ValueError(tr("Provedor desconhecido: {provider}", provider=provider))
    set_setting(conn, "ai.provider", provider)
    if model:
        set_setting(conn, f"ai.model.{provider}", model.strip())


def _mock(req: TutorRequest) -> str:
    if req.step_index == 0:
        return tr(
            "Hipótese registrada (modo offline). Vamos testá-la diante de novos exemplos "
            "antes de consolidar a análise."
        )
    return tr("Análise consistente com os dados de teste (modo offline). Síntese estrutural liberada.")


async def complete(
    provider: str, model: str, s: Settings, *, system: str, user: str, schema: dict | None = None,
    support: str | None = None,
) -> str:
    """Uma chamada ao provedor escolhido; com `schema`, pede JSON nesse formato. `support`: a
    língua de apoio, que os prompts pedem onde dizem «apoio» (learn/support.py)."""
    system, user = voice(system, support), voice(user, support)
    if provider == "anthropic":
        return await anthropic_provider.generate(
            system=system, user=user, model=model, effort=s.anthropic_effort,
            api_key=s.anthropic_api_key, schema=schema,
        )  # fmt: skip
    if provider == "ollama":
        return await ollama_provider.generate(
            system=system, user=user, model=model, base_url=s.ollama_url,
            num_ctx=s.ollama_num_ctx, schema=schema,
        )  # fmt: skip
    if provider == "openai_compat":
        return await http_providers.openai_compat(
            system=system, user=user, model=model, base_url=s.openai_base_url,
            api_key=s.openai_api_key, reasoning_effort=s.openai_reasoning_effort, schema=schema,
        )  # fmt: skip
    if provider == "gemini":
        return await http_providers.gemini(
            system=system, user=user, model=model, api_key=s.gemini_api_key, schema=schema
        )
    raise ProviderError(tr("Provedor desconhecido: {provider}", provider=provider))


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


def parse_json(text: str) -> dict:
    """JSON de uma resposta de modelo, tolerando cercas ``` e texto em volta."""
    text = _FENCE.sub("", text.strip())
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ProviderError(tr("O modelo não devolveu JSON.")) from None
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError as e:
            raise ProviderError(tr("JSON inválido na resposta do modelo: {error}", error=e.msg)) from None
    if not isinstance(data, dict):
        raise ProviderError(tr("O modelo devolveu JSON fora do formato pedido."))
    return data


class JsonModel:
    """Chamadas síncronas de JSON ao provedor atual, para tarefas em segundo plano.

    Usa um laço de eventos próprio (a tarefa roda numa thread, fora do laço do servidor).
    """

    def __init__(self, conn: sqlite3.Connection, s: Settings):
        cfg = describe(conn, s)
        self.provider, self.model, self._s = cfg["provider"], cfg["model"], s
        self.support = support_lang(conn)
        if self.provider == "mock":
            raise ProviderError(tr("O modo mock não extrai exemplos dos livros: escolha um modelo em Configurações."))
        self._loop = asyncio.new_event_loop()

    @property
    def label(self) -> str:
        return f"{self.provider}/{self.model}"

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        async def run() -> dict:
            text = await complete(self.provider, self.model, self._s, system=system, user=user, schema=schema,
                                  support=self.support)  # fmt: skip
            return parse_json(text)

        try:
            return self._loop.run_until_complete(run())
        except ProviderError as e:
            if "JSON" not in str(e):
                raise
            return self._loop.run_until_complete(run())  # uma nova tentativa para JSON malformado

    def close(self) -> None:
        self._loop.close()


def async_json(conn: sqlite3.Connection, s: Settings):
    """Chamada de JSON assíncrona ao provedor atual: (call, "provedor/modelo"), ou (None, None)
    no modo mock. `call(system, user, schema)` devolve o JSON já lido."""
    cfg = describe(conn, s)
    if cfg["provider"] == "mock":
        return None, None
    support = support_lang(conn)

    async def call(system: str, user: str, schema: dict) -> dict:
        text = await complete(cfg["provider"], cfg["model"], s, system=system, user=user, schema=schema,
                              support=support)  # fmt: skip
        return parse_json(text)

    return call, f"{cfg['provider']}/{cfg['model']}"


async def tutor_reply(conn: sqlite3.Connection, s: Settings, *, system: str, user: str, mock: str) -> dict:
    """Retorno do tutor com prompts prontos (leitura de uma lição); no modo mock, `mock`."""
    cfg = describe(conn, s)
    provider, model = cfg["provider"], cfg["model"]
    text = mock if provider == "mock" else await complete(
        provider, model, s, system=system, user=user, support=support_lang(conn)
    )
    return {"text": text.strip(), "provider": provider, "model": model}


async def tutor_intervention(
    conn: sqlite3.Connection, s: Settings, req: TutorRequest, passages: list[dict] = (),
    corrections: list[dict] = (),
) -> dict:
    """Retorno do tutor a uma resposta; `passages` são trechos dos livros (título, página, texto),
    `corrections` as correções do estudante a balanços anteriores do tema."""
    cfg = describe(conn, s)
    provider, model = cfg["provider"], cfg["model"]
    if provider == "mock":
        with i18n.using(support_lang(conn)):
            text = _mock(req)
    else:
        text = await complete(
            provider, model, s,
            system=build_system_prompt(req, with_sources=bool(passages)),
            user=build_user_prompt(req, passages, corrections), support=support_lang(conn),
        )  # fmt: skip
    return {"text": text, "provider": provider, "model": model}
