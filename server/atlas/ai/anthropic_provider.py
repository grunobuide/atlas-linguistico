"""Claude via SDK oficial da Anthropic."""

from __future__ import annotations

import anthropic

from .errors import ProviderError
from ..i18n import tr


def _get_client(api_key: str) -> anthropic.AsyncAnthropic:
    # Um cliente por chamada: o tutor roda no laço de eventos do servidor e a construção de
    # temas roda numa thread com outro laço; um cliente assíncrono não deve cruzar laços.
    # api_key vazio → o SDK procura ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / perfil `ant auth login`
    return anthropic.AsyncAnthropic(api_key=api_key or None)


async def generate(
    *,
    system: str,
    user: str,
    model: str,
    effort: str,
    api_key: str,
    schema: dict | None = None,
    max_tokens: int = 16000,
) -> str:
    output_config: dict = {"effort": effort}
    if schema:
        # Saída estruturada: o primeiro bloco de texto é JSON válido segundo o esquema.
        output_config["format"] = {"type": "json_schema", "schema": schema}
    client = None
    try:
        client = _get_client(api_key)
        response = await client.beta.messages.create(
            model=model,
            max_tokens=max_tokens,
            # Se o modelo recusar por política, a API refaz a chamada num modelo de reserva.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config=output_config,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
    except anthropic.AuthenticationError as e:
        raise ProviderError(tr("Credencial da Anthropic inválida ou ausente (ANTHROPIC_API_KEY).")) from e
    except anthropic.NotFoundError as e:
        raise ProviderError(tr("Modelo não encontrado: {model}", model=model)) from e
    except anthropic.RateLimitError as e:
        raise ProviderError("Limite de uso da API atingido; tente novamente em instantes.") from e
    except anthropic.APIStatusError as e:
        raise ProviderError(tr("Erro da API Anthropic ({status}): {error}", status=e.status_code, error=e.message)) from e
    except anthropic.APIConnectionError as e:
        raise ProviderError(tr("Sem conexão com a API da Anthropic.")) from e
    except anthropic.AnthropicError as e:  # ex.: nenhuma credencial configurada
        raise ProviderError(f"Anthropic: {e}") from e
    finally:
        if close := getattr(client, "close", None):
            await close()

    if response.stop_reason == "refusal":
        raise ProviderError(tr("O modelo recusou responder a esta etapa."))
    if response.stop_reason == "max_tokens" and schema:
        raise ProviderError(tr("A resposta estruturada foi cortada (max_tokens)."))
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    if not text:
        raise ProviderError(tr("Resposta vazia do modelo (stop_reason={reason}).", reason=response.stop_reason))
    return text
