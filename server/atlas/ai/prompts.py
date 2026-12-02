"""Prompts do tutor (portados de src/ai/prompts.js do protótipo)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class Datum(BaseModel):
    text: str
    gloss: str | None = None
    translation: str | None = None


class TutorRequest(BaseModel):
    language: str
    mode: str = "Exploração"
    topic: str
    source_ref: str | None = Field(default=None, alias="sourceRef")
    step_index: int = Field(default=0, alias="stepIndex")
    step_count: int | None = Field(default=None, alias="stepCount")
    instruction: str | None = None
    data: list[Datum] = []
    user_answer: str = Field(alias="userAnswer")
    topic_id: int | None = Field(default=None, alias="topicId")  # tema do Isogloss: o tutor consulta os livros

    model_config = {"populate_by_name": True}


SOURCES_RULE = (
    "\n6. Você recebe trechos dos livros do estudante. Use-os para conferir a hipótese e, quando "
    "se apoiar num trecho, cite-o como (Título, p. N). Não afirme nada que contradiga os trechos. "
    "Antes da etapa final, não copie a regra dos trechos: aponte dados que confirmem ou desafiem "
    "a hipótese."
)


def build_system_prompt(req: TutorRequest, *, with_sources: bool = False) -> str:
    sources = SOURCES_RULE if with_sources else ""
    return f"""Você é um tutor de linguística para um estudante avançado e linguista.
Idioma-alvo: {req.language}
Modo de aprendizagem: {req.mode}
Tema atual: {req.topic}
Material de referência: {req.source_ref or "Acervo pessoal"}

Diretrizes pedagógicas:
1. Priorize curiosidade, formulação de hipóteses e aprendizagem ativa.
2. Nunca revele a regra gramatical completa antes que o estudante formule e teste uma hipótese.
3. Ao citar dados linguísticos, separe forma original, glosa interlinear (padrão Leipzig) e tradução.
4. Evite gamificação, elogios exagerados ou notas numéricas.
5. Responda sempre em «apoio», respeitando a ortografia e a direção (RTL/LTR) do idioma-alvo.{sources}"""


def passages_block(passages: list[dict]) -> str:
    """Trechos dos livros no prompt, cada um com título e página para citação."""
    parts = [f'[{p["title"]}, p. {p.get("label") or p["page"]}]\n"""\n{p["text"]}\n"""' for p in passages]
    return "Trechos dos livros do estudante:\n" + "\n\n".join(parts) if parts else ""


def build_user_prompt(req: TutorRequest, passages: list[dict] = (), corrections: list[dict] = ()) -> str:
    step = f"Etapa {req.step_index + 1}" + (f" de {req.step_count}" if req.step_count else "")
    lines = [step + "."]
    if req.instruction:
        lines.append(f"Enunciado apresentado ao estudante: {req.instruction}")
    if req.data:
        lines.append("Dados apresentados:")
        for i, d in enumerate(req.data, 1):
            parts = [d.text]
            if d.gloss:
                parts.append(f"[{d.gloss}]")
            if d.translation:
                parts.append(f"'{d.translation}'")
            lines.append(f"({i}) " + " ".join(parts))
    if passages:
        lines.append(passages_block(passages))
    if corrections:
        lines.append("Correções do estudante a interpretações anteriores do tutor neste tema (leve-as em conta):")
        lines += [f'- o tutor disse "{c["claim"]}"; o estudante corrigiu: "{c["correction"]}"' for c in corrections]
    lines.append(f'Resposta do estudante: "{req.user_answer}"')
    final = req.step_count is not None and req.step_index + 1 >= req.step_count
    lines.append(
        "Dê um retorno socrático curto (2-4 frases) avaliando a hipótese"
        + (", citando a página que a sustenta ou contradiz, se houver." if passages else ".")
        + ("" if final else " Não entregue a análise completa.")
        # repetido no fim: um modelo pequeno tende a responder na língua do prompt
        + " Escreva o retorno em «apoio»."
    )
    return "\n".join(lines)
