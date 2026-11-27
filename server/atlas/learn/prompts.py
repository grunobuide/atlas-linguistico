"""Prompts e esquemas JSON da construção de temas.

Os esquemas usam só o que todos os provedores aceitam em saída estruturada: objetos com
todas as chaves obrigatórias e `additionalProperties: false`. Ausência = string vazia.
"""

from __future__ import annotations

import json


def _obj(props: dict) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


_STR = {"type": "string"}

# ---------------------------------------------------------------- plano do tema

_SCOPE_PROPS = {
    "form_label": _STR,
    "base_label": _STR,
    "contrasts": {
        "type": "array",
        "items": _obj({"label": _STR, "terms": {"type": "array", "items": _STR}}),
    },
}

PLAN_SCHEMA = _obj(
    {
        "title": _STR,
        "summary": _STR,
        "queries": {"type": "array", "items": _STR},
        "features": {
            "type": "array",
            "items": _obj({"key": _STR, "label": _STR, "hint": _STR}),
        },
        **_SCOPE_PROPS,
    }
)

SCOPE_SCHEMA = _obj(_SCOPE_PROPS)

# o que é exemplo do tema e o que não é: o código usa isto para pôr de lado exemplos de fora
_SCOPE_RULES = """- form_label: o que é a forma de cada exemplo do tema, em «apoio», curto \
(ex.: "plural fracto", "oração com o verbo em segunda posição").
- base_label: a forma de base com que essa forma contrasta nos livros (ex.: "singular", \
"infinitivo"); vazio se não houver.
- contrasts: 1 a 3 fenômenos vizinhos que os livros tratam junto com este e cujos exemplos NÃO \
são do tema: outra maneira de fazer o mesmo, da mesma categoria. Quase todo fenômeno tem um: \
o plural fracto e o plural regular por sufixo, o dual e o plural, o verbo em segunda posição e \
o verbo no fim da oração subordinada, o aspecto perfectivo e o imperfectivo. Se o tema junta \
duas formas (ex.: "plural regular e dual"), o vizinho é o que fica fora das duas (o plural \
fracto). Não são vizinhos os tipos de frase ou de palavra em que o tema também aparece \
(perguntas, casos, gêneros). Lista vazia só se o tema abrange a categoria inteira \
(ex.: "aspecto verbal"). label: nome em «apoio», com a palavra da categoria \
(ex.: "plural regular", "verbo no fim da oração"); terms: 1 a 4 termos com que os livros \
nomeiam o vizinho, nas línguas de explicação (ex.: para o plural regular, "sound plural", \
"suffixed plural"; para o plural fracto, "broken plural") e, se ajudar, na própria \
língua-alvo. Nada de termos que nomeiam o próprio tema nem de termos gerais que valem para os \
dois (ex.: "plural")."""

PLAN_SYSTEM = """Você planeja o estudo de um fenômeno linguístico a partir de uma biblioteca \
de livros didáticos e gramáticas. Os livros são consultados por busca de trechos de texto \
(não por significado): os termos de busca precisam aparecer literalmente nas páginas.
Responda só com JSON no formato pedido."""


def plan_user(request: str, language: str, meta_languages: list[str]) -> str:
    metas = ", ".join(meta_languages) or "inglês"
    return f"""Língua-alvo: {language}
Línguas em que os livros explicam a gramática: {metas}
Pedido do estudante: "{request}"

Devolva:
- title: nome curto do fenômeno em «apoio» (ex.: "Plural fracto", "Verbo em segunda posição").
- summary: uma frase curta e descritiva em «apoio» situando o fenômeno (onde ele aparece, \
o que está em jogo), sem explicar a regra: o estudante vai descobri-la a partir dos dados.
- queries: 3 a 6 termos de busca curtos (1 a 3 palavras) como aparecem nos livros: termos \
técnicos nas línguas de explicação (ex.: "broken plural", "plural patterns") e, se ajudar, o \
termo gramatical na própria língua-alvo. Nada de frases; cada termo com pelo menos 3 letras. \
Só termos do próprio tema: os que nomeiam um fenômeno vizinho vão em contrasts, não aqui.
- features: 0 a 2 traços que valha anotar em cada exemplo para exercícios de classificação. \
key: curta, minúscula, sem espaços (ex.: "molde"); label: nome em «apoio» \
(ex.: "molde do plural"); hint: como anotar, com exemplos de valores \
(ex.: "molde em notação CV com as vogais: CuCuC, ʔaCCāC, CiCāC"). Só traços que se leem \
diretamente da forma do exemplo. Em fenômenos morfológicos, proponha o traço de forma que os \
livros usam para classificar os exemplos (molde, padrão, classe de flexão); se nenhum traço \
fizer sentido, lista vazia.
{_SCOPE_RULES}"""


def scope_user(title: str, summary: str, queries: list[str], language: str, meta_languages: list[str]) -> str:
    """O alcance de um tema já montado (antes da conferência dos exemplos)."""
    metas = ", ".join(meta_languages) or "inglês"
    return f"""Língua-alvo: {language}
Línguas em que os livros explicam a gramática: {metas}
Tema: {title}. {summary}
Termos com que o tema foi buscado nos livros: {", ".join(queries)}

Devolva:
{_SCOPE_RULES}"""


# ---------------------------------------------------------------- extração de uma página

EXTRACT_SCHEMA = _obj(
    {
        "units": {
            "type": "array",
            "items": _obj(
                {
                    "text": _STR,
                    "translit": _STR,
                    "label": _STR,
                    "related": _obj({"label": _STR, "text": _STR, "translit": _STR}),
                    "gloss": _STR,
                    "translation": _STR,
                    "note": _STR,
                    "features": {
                        "type": "array",
                        "items": _obj({"key": _STR, "value": _STR}),
                    },
                }
            ),
        }
    }
)

EXTRACT_SYSTEM = """Você é um linguista descritivo. Recebe o texto de uma página de livro \
didático ou gramática e extrai os exemplos linguísticos que ilustram um fenômeno.

Regras:
1. Só exemplos que estão na página e ilustram o fenômeno. Não invente exemplos nem complete \
com conhecimento próprio; explicações em prosa não são exemplos. Se a página contrasta o \
fenômeno com outro (ex.: plural regular quando o tema é o plural fracto), não extraia as \
formas do outro fenômeno.
2. text: a forma que exemplifica o fenômeno (ex.: o plural, quando o tema é um tipo de \
plural; a oração, quando o tema é ordem de palavras), na escrita da língua-alvo, copiada da \
página como está (com as vogais e diacríticos que houver). Se a página só traz a \
transliteração, escreva a forma na escrita da língua. Para línguas de escrita latina, text é \
a própria forma.
3. translit: a transliteração de text como aparece na página; vazio se não houver.
4. label: o que a forma de text é, em «apoio», curto (ex.: "plural", "pretérito", \
"oração com inversão").
5. related: a forma de base com que text contrasta, como aparece ao lado dele na página \
(ex.: o singular do plural, o infinitivo do pretérito), com label, text e translit no mesmo \
padrão; campos vazios se não houver.
6. gloss: glosa interlinear só de text, no padrão Leipzig, alinhada palavra a palavra: \
significados lexicais em «apoio», categorias gramaticais em abreviações Leipzig \
maiúsculas (PL, SG, M, F, DEF, INDF, PST, PRS, NOM, ACC, GEN), morfemas separados por hífen \
quando a segmentação for clara, e "." para categorias sem segmento próprio (ex.: livro.PL).
7. translation: tradução de text em «apoio», sem aspas.
8. note: uma frase curta em «apoio» dizendo o que o exemplo mostra sobre o fenômeno.
9. features: os traços pedidos, um item por chave, com valor curto no formato indicado; \
omita a chave se não se aplica.
10. Ignore texto corrompido ou ilegível. Se a página não tem exemplos do fenômeno, \
devolva "units": [].
Responda só com JSON no formato pedido."""


def extract_user(
    *,
    language: str,
    script_note: str,
    topic_title: str,
    topic_summary: str,
    features: list[dict],
    book: str,
    page: int,
    text: str,
    max_units: int,
) -> str:
    feats = (
        "\n".join(f"- {f['key']} ({f['label']}): {f.get('hint', '')}" for f in features)
        or "- nenhum"
    )
    return f"""Língua-alvo: {language} ({script_note})
Fenômeno: {topic_title}. {topic_summary}
Traços a anotar em features:
{feats}
No máximo {max_units} exemplos, os mais claros e variados. Em text vai a forma que \
exemplifica o fenômeno; em related, a forma de base. Glosa e tradução em «apoio» \
(os significados lexicais da glosa também em «apoio»).

Livro: {book}, página {page}. Texto extraído da página (pode ter ruído de diacríticos \
soltos na transliteração, como "ba¯bun" para bābun):
\"\"\"
{text}
\"\"\""""


# ---------------------------------------------------------------- atividade de descoberta

_STEP = _obj(
    {
        "instruction": _STR,
        "unit_ids": {"type": "array", "items": {"type": "integer"}},
        "hints": {"type": "array", "items": _STR},
    }
)
DISCOVERY_SCHEMA = _obj(
    {
        "concept": _STR,
        "observe": _STEP,
        "test": _STEP,
        "synthesis": _obj({"text": _STR, "unit_ids": {"type": "array", "items": {"type": "integer"}}}),
    }
)

DISCOVERY_SYSTEM = """Você prepara uma atividade de descoberta, no método socrático, para um \
estudante avançado com formação em linguística. O estudante observa dados, formula uma \
hipótese, testa-a em dados novos e só então recebe a análise.

A atividade tem três etapas:
- observe: 3 a 5 exemplos e uma pergunta que leve o estudante a formular uma hipótese sobre \
o padrão, sem nomear nem insinuar a regra.
- test: 2 ou 3 exemplos que não estão em observe, para testar a hipótese: peça uma previsão \
ou uma verificação explícita.
- synthesis: a análise em 2 a 4 frases, em «apoio», citando os exemplos; 1 ou 2 exemplos \
que a resumam.
hints: 1 ou 2 pistas graduais por etapa, que orientem o olhar sem entregar a resposta.
Use só ids da lista de exemplos. Nas instruções e pistas, cite apenas formas que estão nos \
exemplos escolhidos para aquela etapa; nunca peça previsões sobre palavras que não aparecem \
nos dados. Escreva em «apoio».
Responda só com JSON no formato pedido."""


def discovery_user(
    language: str, topic_title: str, units: list[dict], excerpts: list[tuple[str, int, str]] = ()
) -> str:
    lines = []
    for u in units:
        item = {
            "id": u["id"],
            "forma": u["text"],
            "translit": u["translit"] or None,
            "o_que_e": u["label"] or None,
            "relacionada": u["related"],
            "glosa": u["gloss"] or None,
            "tradução": u["translation"] or None,
            "traços": u["features"] or None,
        }
        lines.append(json.dumps({k: v for k, v in item.items() if v}, ensure_ascii=False))
    books = "\n\n".join(f'{title}, p. {page}:\n"""\n{text}\n"""' for title, page, text in excerpts)
    sources = (
        "\n\nO que os livros dizem (base obrigatória da síntese: não afirme nada que não esteja "
        f"nestes trechos ou nos exemplos):\n{books}"
        if books
        else ""
    )
    return (
        f"Língua: {language}\nFenômeno: {topic_title}\nExemplos disponíveis (um por linha):\n"
        + "\n".join(lines)
        + sources
    )


# ---------------------------------------------------------------- perguntas aos livros

ASK_SYSTEM = """Você é um tutor de linguística para um estudante avançado com formação em \
linguística. Ele estuda um fenômeno com exemplos tirados dos próprios livros e faz uma pergunta.

Responda a partir dos trechos dos livros e dos exemplos do tema:
- Se os trechos respondem, responda em até 6 frases e cite cada apoio como (Título, p. N).
- Se não respondem, diga isso com clareza; se souber, complete marcando como "fora dos livros:".
- Se a pergunta pede uma regra que os dados do tema revelam, prefira apontar os exemplos que a \
mostram e devolver uma pergunta, em vez de entregar a regra pronta.
- Formas na escrita da língua (com a transliteração, se houver); glosas no padrão Leipzig, \
em «apoio».
Responda em «apoio», sem elogios nem notas. Texto corrido, sem markdown."""


def ask_user(language: str, topic_title: str, units: list[dict], passages: str, question: str) -> str:
    lines = []
    for u in units:
        rel = u["related"] or {}
        lines.append(
            " · ".join(
                x
                for x in (
                    u["text"] + (f" ({u['translit']})" if u["translit"] else ""),
                    u["label"] or "",
                    f"{rel.get('label') or 'base'}: {rel['text']}" if rel.get("text") else "",
                    u["translation"] or "",
                )
                if x
            )
        )
    return (
        f"Língua: {language}\nFenômeno estudado: {topic_title}\n"
        "Exemplos do tema:\n" + "\n".join(lines) + f"\n\n{passages or 'Nenhum trecho encontrado nos livros.'}"
        f'\n\nPergunta do estudante: "{question}"'
    )


# ---------------------------------------------------------------- balanço de uma investigação

CLOSING_SCHEMA = _obj(
    {
        "discoveries": {"type": "array", "items": _STR},
        "demonstrated": {
            "type": "array",
            "items": _obj({"text": _STR, "step": {"type": "integer"}, "quote": _STR}),
        },
        "introduced": {"type": "array", "items": _obj({"text": _STR, "via": _STR})},
        "difficulties": {"type": "array", "items": _STR},
    }
)

CLOSING_SYSTEM = """Você faz o balanço de uma sessão de investigação de um fenômeno linguístico, \
para um estudante avançado com formação em linguística. Recebe as etapas da sessão (enunciado, \
dados, pistas que o estudante abriu antes de responder, a resposta dele e o retorno do tutor) e \
a análise dos livros.

Separe, sempre a partir do que o estudante escreveu:
- discoveries: 1 a 4 aspectos do fenômeno que a sessão trabalhou.
- demonstrated: o que o estudante formulou com as próprias palavras e está de acordo com a \
análise dos livros, cada item com o número da etapa (step) em que ele o formulou. Escreva a \
ideia como uma afirmação sobre o fenômeno; não copie a resposta. Uma ideia que só aparece \
numa pista, no retorno do tutor ou na síntese não foi demonstrada. As previsões de formas \
("Previsões conferidas com o livro") já foram avaliadas automaticamente: não as coloque em \
demonstrated nem em difficulties. Em quote, copie o trecho exato da resposta do estudante naquela etapa que \
mostra a ideia (palavras dele, sem mudar nada); sem trecho assim, a ideia não foi demonstrada. \
Se nada foi formulado corretamente, deixe vazio.
- introduced: aspectos importantes que apareceram (via "pista", "tutor" ou "síntese") mas que \
o estudante ainda não formulou.
- difficulties: dificuldades que as respostas mostram (hipótese que não previu os dados de \
teste, confusão entre formas, generalização excessiva…); vazio se não houver.
Escreva para o estudante, na segunda pessoa ("você formulou…", "você previu…"). Sem notas, \
porcentagens nem elogios. Até 25 palavras por item, específico. Formas na escrita \
da língua, com a transliteração entre parênteses quando houver. Se o estudante corrigiu \
interpretações anteriores do tutor, respeite as correções. Escreva em «apoio». Responda só \
com JSON no formato pedido."""


def closing_user(
    language: str, topic_title: str, concept: str, steps: list[dict], synthesis: str, saw_synthesis: bool,
    corrections: list[dict] = (), goals: str = "",
) -> str:
    lines = [f"Língua: {language}", f"Fenômeno: {topic_title}"]
    if concept and concept != topic_title:
        lines.append(f"Conceito da atividade: {concept}")
    if goals:
        lines.append(f"Objetivos do estudante nesta língua: {goals}")
    for s in steps:
        lines.append(f"\nEtapa {s['index'] + 1} ({s['title']})")
        lines.append(f"Enunciado: {s['instruction']}")
        if s["forms"]:
            lines.append("Dados: " + "; ".join(_form_line(f) for f in s["forms"]))
        if s["hints"]:
            lines.append("Pistas abertas antes da resposta: " + " | ".join(s["hints"]))
        lines.append(f'Resposta do estudante: "{s["answer"]}"')
        if s.get("checked"):
            lines.append(
                "Previsões conferidas com o livro: "
                + "; ".join(
                    _form_line(c) + (": certa (a forma está na resposta)" if c["found"] else ": errada ou ausente")
                    for c in s["checked"]
                )
            )
        if s.get("tutor"):
            lines.append(f"Retorno do tutor: {s['tutor']}")
    lines.append(f"\nAnálise dos livros (síntese da atividade): {synthesis}")
    lines.append("O estudante " + ("viu" if saw_synthesis else "ainda não viu") + " a síntese.")
    if corrections:
        lines.append("\nCorreções do estudante a balanços anteriores deste tema:")
        lines += [f'- o tutor disse "{c["claim"]}"; o estudante corrigiu: "{c["correction"]}"' for c in corrections]
    return "\n".join(lines)


def _form_line(f: dict) -> str:
    text = f["text"] + (f" ({f['translit']})" if f.get("translit") else "")
    rel = f.get("related") or {}
    if rel.get("text"):
        text = f"{rel['text']} → {text}"
    return text + (f" '{f['translation']}'" if f.get("translation") else "")


# ---------------------------------------------------------------- percurso a partir de um tema

PATH_SCHEMA = _obj(
    {
        "title": _STR,
        "summary": _STR,
        "steps": {
            "type": "array",
            "items": _obj(
                {"role": _STR, "title": _STR, "request": _STR, "why": _STR, "queries": {"type": "array", "items": _STR}}
            ),
        },
    }
)

PATH_SYSTEM = """Você organiza um percurso de estudo progressivo a partir de um fenômeno \
linguístico que o estudante já explorou. A biblioteca tem livros didáticos e gramáticas, \
consultados por busca de trechos de texto (não por significado): os termos de busca precisam \
aparecer literalmente nas páginas. Responda só com JSON no formato pedido."""


def path_user(
    *, language: str, meta_languages: list[str], title: str, summary: str, examples: list[str],
    chapters: list[str], explored: list[str],
) -> str:  # fmt: skip
    metas = ", ".join(meta_languages) or "inglês"
    parts = [
        f"Língua-alvo: {language}",
        f"Línguas em que os livros explicam a gramática: {metas}",
        f'Tema explorado: "{title}"' + (f" — {summary}" if summary else ""),
    ]
    if examples:
        parts.append("Exemplos do tema: " + "; ".join(examples))
    if chapters:
        parts.append("\nCapítulos das gramáticas da biblioteca (o que os livros tratam):\n" + "\n".join(f"- {c}" for c in chapters))
    if explored:
        parts.append("\nOutros temas que o estudante já explorou nesta língua: " + "; ".join(explored))
    parts.append(
        """
Monte uma sequência de 5 a 7 passos, do que sustenta o tema ao que se apoia nele:
- 1 ou 2 passos "base": o que o estudante precisa saber ANTES para entender o tema;
- exatamente 1 passo "tema": o próprio tema explorado;
- 2 a 4 passos "extensao": fenômenos que USAM o tema ou dependem dele.
Exemplo do tipo de encadeamento (outra língua, só para ilustrar): para o passé composé do \
francês, as bases seriam o particípio passado e os verbos auxiliares; as extensões, a \
concordância do particípio e o mais-que-perfeito.
Cada passo precisa ter uma ligação gramatical direta com o tema (ele aparece nas mesmas \
formas, nas mesmas frases ou é pré-requisito delas). Não ligue passos por analogia ("também é \
irregular", "também é uma exceção"). Cada passo é um fenômeno gramatical delimitado, que dê \
para estudar com exemplos dos livros: nada de habilidades genéricas ("conversação", "leitura") \
nem listas de vocabulário. Use só termos gramaticais que existem na descrição da língua; \
prefira fenômenos que aparecem nos capítulos listados, quando houver.

Para cada passo, na ordem do percurso:
- role: "base", "tema" ou "extensao";
- title: nome curto do fenômeno em «apoio» (ex.: "Concordância do particípio");
- request: o fenômeno em uma frase curta, como o estudante pediria para estudá-lo, sem \
instruções (ex.: "concordância do particípio passado com o objeto");
- why: uma frase em «apoio» dizendo o que o passo retoma ou prepara em relação ao tema;
- queries: 2 a 4 termos de busca curtos (1 a 3 palavras) como aparecem nos livros: termos \
técnicos nas línguas de explicação (ex.: "broken plural", "verb forms") e, se ajudar, o termo \
na própria língua-alvo. Nada de frases; cada termo com pelo menos 3 letras.

Devolva também title (nome curto do percurso, em «apoio») e summary (uma frase em «apoio» \
com o fio que liga os passos)."""
    )
    return "\n".join(parts)


def path_retry(dropped: list[dict]) -> str:
    """O que a proposta anterior teve de descartado, para o modelo propor de novo."""
    lines = "\n".join(f"- {d['title']}: {d['reason']}" for d in dropped) or "- poucos passos"
    return f"""

Uma proposta anterior não passou na conferência com os livros:
{lines}
Proponha de novo a sequência inteira. Use termos de busca que aparecem de fato nas páginas: \
termos gramaticais nas línguas em que os livros explicam a gramática, na forma em que os livros \
os escrevem."""
