"""Prompts e esquemas JSON da aprendizagem progressiva: preparar uma lição, glosas, o retorno do
tutor na leitura e o balanço da sessão de leitura (o mesmo formato do balanço da investigação)."""

from __future__ import annotations

from .prompts import _STR, _obj

_INT = {"type": "integer"}


def _arr(items: dict) -> dict:
    return {"type": "array", "items": items}


# ---------------------------------------------------------------- 1. textos e vocabulário da lição

LESSON_SCHEMA = _obj(
    {
        "title": _STR,
        "texts": _arr(_obj({"title": _STR, "kind": _STR, "lines": _arr(_obj({"speaker": _STR, "text": _STR}))})),
        "vocabulary": _arr(_obj({"text": _STR, "translit": _STR, "translation": _STR, "label": _STR})),
    }
)

LESSON_SYSTEM = """Você prepara a leitura de uma lição de um livro de curso de línguas. Recebe o \
texto extraído das páginas da lição, com a marca [p. N] no começo de cada página. O texto vem do \
PDF: pode ter quebras de linha no meio das frases, números de página e cabeçalhos soltos.

Devolva:
- title: o título da lição como está no livro (sem o número), ou vazio.
- texts: até 3 textos de leitura ou diálogos escritos na língua-alvo que a lição apresenta para \
ler (o texto principal, os diálogos). Não inclua exercícios (falas com lacunas ou partes entre \
parênteses, papéis genéricos como "you" e "friend", diálogos para completar), frases soltas de \
exemplo, listas de vocabulário nem traduções para outra língua. Para cada texto: title (o título no livro, ou uma \
descrição curta em «apoio»), kind ("leitura" ou "diálogo") e lines, as frases ou falas na \
ordem, cada uma com speaker (quem fala, num diálogo; senão vazio) e text (a frase copiada \
exatamente do texto, sem o nome de quem fala, juntando as quebras de linha).
- vocabulary: até 25 palavras ou expressões da língua-alvo que a lição ensina (as listas de \
vocabulário e as palavras novas dos textos; não inclua nomes próprios nem frases inteiras dos \
textos), cada uma com text (exatamente como no livro), \
translit (a transliteração, só se o livro a der), translation (o significado em «apoio»: \
se o livro dá a glosa em outra língua, traduza-a) e label (classe de palavra ou \
observação curta em «apoio», ou vazio).

Copie as formas e as frases exatamente como estão no texto: não corrija, não complete e não \
invente. Responda só com JSON no formato pedido."""


def lesson_user(*, language: str, script_note: str, book: str, lesson: int, text: str) -> str:
    return (
        f"Língua-alvo: {language} ({script_note})\nLivro: {book}\nLição {lesson}\n\n"
        f'Texto das páginas da lição:\n"""\n{text}\n"""'
    )


# ---------------------------------------------------------------- 2. traduções, perguntas e escrita

ACTIVITY_SCHEMA = _obj(
    {
        "translations": _arr(_obj({"text": _INT, "line": _INT, "translation": _STR})),
        "questions": _arr(_obj({"question": _STR, "answer": _STR, "text": _INT, "lines": _arr(_INT)})),
        "writing": _obj({"instruction": _STR, "words": _arr(_STR)}),
    }
)

ACTIVITY_SYSTEM = """Você prepara uma sessão de leitura para um estudante avançado, com formação \
em linguística, no modo de aprendizagem progressiva. Recebe os textos de uma lição, com as linhas \
numeradas, e o vocabulário da lição.

Devolva:
- translations: a tradução para o «apoio» de cada linha (text = número do texto, \
line = número da linha), só daquela linha, fiel e natural, sem o nome de quem fala e sem \
explicações.
- questions: 3 perguntas de compreensão, em «apoio», sobre o conteúdo dos textos (quem, o quê, \
onde, por quê), que se respondem só com o texto, da mais simples à mais inferencial. Não pergunte \
sobre gramática nem peça tradução. Para cada uma: answer (a resposta esperada, curta), text e \
lines (os números das linhas que a sustentam).
- writing: uma tarefa de escrita curta: instruction (pede 2 ou 3 frases na língua-alvo sobre o \
estudante ou sobre a situação do texto, usando o vocabulário da lição; trate o estudante por \
"você") e words (3 a 5 palavras do vocabulário para usar, exatamente como estão no vocabulário).
Escreva tudo em «apoio». Responda só com JSON no formato pedido."""


def _text_lines(texts: list[dict], *, translations: bool = False) -> list[str]:
    out = []
    for ti, t in enumerate(texts, 1):
        out.append(f"\nTexto {ti}: {t['title']}")
        for li, ln in enumerate(t["lines"], 1):
            who = f"{ln['speaker']}: " if ln.get("speaker") else ""
            pt = f"  [tradução: {ln['translation']}]" if translations and ln.get("translation") else ""
            out.append(f"({li}) {who}{ln['text']}{pt}")
    return out


def _vocab_line(vocab: list[dict]) -> str:
    return "; ".join(f"{u['text']} '{u['translation']}'" for u in vocab if u.get("translation"))


def activity_user(*, language: str, book: str, lesson_title: str, texts: list[dict], vocab: list[dict]) -> str:
    lines = [f"Língua: {language}", f"Livro: {book}", f"Lição: {lesson_title}", *_text_lines(texts)]
    if vocab:
        lines.append(f"\nVocabulário da lição: {_vocab_line(vocab)}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 3. pontos da lição

POINTS_SCHEMA = _obj(
    {
        "points": _arr(
            _obj(
                {
                    "heading": _STR,
                    "kind": _STR,
                    "title": _STR,
                    "summary": _STR,
                    "examples": _arr(_obj({"text": _STR, "translation": _STR})),
                }
            )
        )
    }
)

POINTS_SYSTEM = """Você organiza o que uma lição de um livro de curso de línguas explica, além dos \
textos de leitura: os pontos de gramática, os usos da língua e a pronúncia. Recebe o texto \
extraído das páginas da lição, com a marca [p. N] no começo de cada página. O texto vem do PDF: \
pode ter quebras de linha no meio das frases, números de página e cabeçalhos soltos.

Devolva points: as seções da lição que explicam algo, na ordem do livro (até 8). Para cada uma:
- heading: o título da seção copiado exatamente do livro, na língua em que está escrito e sem \
número (por exemplo "The present tense"). Não use títulos de exercícios, textos de leitura, \
diálogos ou listas de vocabulário, nem os títulos que agrupam seções ("Language points", \
"Grammar"), nem a lista de conteúdos do começo da lição.
- kind: "gramática" (formas e estruturas: flexão, pronomes, ordem das palavras), "uso" (o que \
se diz numa situação: agradecer, cumprimentar, perguntar como alguém está) ou "pronúncia".
- title: o nome do ponto em «apoio», curto (por exemplo "Presente dos verbos").
- summary: a regra que o livro explica, em uma ou duas frases em «apoio».
- examples: até 6 exemplos na língua-alvo que a seção dá, cada um com text (uma forma, \
expressão ou frase curta copiada exatamente do livro, sem a tradução do livro) e translation \
(o significado em «apoio»).

Copie os títulos e os exemplos exatamente como estão no texto: não corrija, não complete e não \
invente. Responda só com JSON no formato pedido."""


def points_user(*, language: str, script_note: str, book: str, lesson: int, text: str) -> str:
    return lesson_user(language=language, script_note=script_note, book=book, lesson=lesson, text=text)


# ---------------------------------------------------------------- significados do vocabulário

VOCAB_SCHEMA = _obj({"items": _arr(_obj({"n": _INT, "translation": _STR}))})

VOCAB_SYSTEM = """Você traduz para o «apoio» os significados de palavras de uma lição \
de línguas. Recebe a lista numerada: a palavra na língua-alvo e o significado como o livro o dá \
(em geral em inglês). Para cada item, devolva n e translation: o significado em «apoio», \
curto, no mesmo formato do livro (sem explicações). Responda só com JSON no formato \
pedido."""


def vocab_user(language: str, items: list[tuple[str, str]]) -> str:
    lines = [f"Língua-alvo: {language}"]
    lines += [f"({i}) {text} — {meaning}" for i, (text, meaning) in enumerate(items, 1)]
    return "\n".join(lines)


# ---------------------------------------------------------------- glosa sob demanda

GLOSS_SCHEMA = _obj({"lemma": _STR, "translation": _STR, "note": _STR})

GLOSS_SYSTEM = """Você dá a glosa de uma palavra de um texto de lição a um estudante de línguas \
com formação em linguística. Recebe a palavra e a frase em que ela aparece. Devolva lemma (a forma \
de dicionário, na escrita da língua), translation (o significado em «apoio» nesta frase, curto) \
e note (classe e traços gramaticais da forma nesta frase, no máximo 12 palavras, ou vazio). \
Responda só com JSON no formato pedido."""


def gloss_user(*, language: str, word: str, line: str, translation: str | None) -> str:
    lines = [f"Língua: {language}", f"Palavra: {word}", f"Frase: {line}"]
    if translation:
        lines.append(f"Tradução da frase: {translation}")
    return "\n".join(lines)


# ---------------------------------------------------------------- retorno do tutor na leitura

def reading_tutor_system(language: str, book: str) -> str:
    return f"""Você é um tutor de {language} no modo de aprendizagem progressiva, para um \
estudante avançado com formação em linguística. A sessão é a leitura de textos de uma lição do \
livro "{book}". Responda como tutor, em «apoio», em 2 a 4 frases, sem elogios \
exagerados nem notas. Nunca fale no papel de um personagem do texto.
- Na leitura e na compreensão: diga se a resposta está de acordo com o texto e aponte a linha (n) \
que a sustenta ou contradiz, citando a forma original. Não traduza o texto inteiro; se faltou algo, \
faça uma pergunta que leve o estudante de volta à linha.
- Na escrita: o conteúdo é livre (o estudante escreve sobre si; não precisa coincidir com o texto). \
Julgue só a língua: aponte cada erro real (forma, concordância, ordem das palavras, escolha de \
palavra) com a forma correta e o porquê, um por linha. Não invente erros: uma frase correta é \
dita correta. Se estiver tudo certo, diga isso e proponha uma variação com outra palavra da lição. \
Não reescreva o texto do estudante inteiro.
Formas na escrita da língua."""


def reading_tutor_user(
    *, kind: str, step_index: int, step_count: int, instruction: str, expected: str | None,
    texts: list[dict], vocab: list[dict], words: list[str], answer: str,
) -> str:  # fmt: skip
    task = {"read": "leitura (o assunto do texto)", "question": "compreensão", "write": "escrita"}.get(kind, kind)
    lines = [f"Etapa {step_index + 1} de {step_count}: {task}.", *_text_lines(texts, translations=True)]
    lines.append(f"\nEnunciado apresentado ao estudante: {instruction}")
    if expected:
        lines.append(f"Resposta esperada (não a revele inteira): {expected}")
    if kind == "write":
        if words:
            lines.append("Palavras pedidas: " + ", ".join(words))
        if vocab:
            lines.append(f"Vocabulário da lição: {_vocab_line(vocab)}")
    lines.append(f'Resposta do estudante: "{answer}"')
    return "\n".join(lines)


# ---------------------------------------------------------------- balanço da leitura

READING_CLOSING_SYSTEM = """Você faz o balanço de uma sessão de leitura de textos de uma lição, \
para um estudante avançado com formação em linguística, no modo de aprendizagem progressiva. \
Recebe o texto, as etapas (o que foi pedido, as pistas que o estudante abriu, a resposta dele e o \
retorno do tutor), as palavras cujas glosas ele consultou durante a leitura e, se ele leu linhas em \
voz alta, as palavras que o reconhecedor de fala não entendeu (um indício de pronúncia, não uma \
prova: pode ser ruído ou limite do reconhecedor).

Separe, sempre a partir do que o estudante escreveu:
- discoveries: 1 a 4 conteúdos que a sessão trabalhou (o assunto do texto, vocabulário, \
estruturas que apareceram na escrita).
- demonstrated: o que o estudante mostrou que compreendeu do texto ou conseguiu produzir na \
língua, cada item com o número da etapa (step). Em quote, copie o trecho exato da resposta do \
estudante naquela etapa que mostra isso (palavras dele, sem mudar nada); sem trecho assim, não foi \
demonstrado. Uma frase escrita com erro não demonstra a forma errada. A leitura em voz alta não \
demonstra nada (não é uma etapa nem tem trecho escrito); se o estudante só leu em voz alta, \
demonstrated fica vazio e introduced só traz glosas consultadas.
- introduced: o que veio do tutor ou de uma glosa (via "tutor", "pista" ou "glosa") e o estudante \
ainda não usou nem formulou.
- difficulties: dificuldades que as respostas mostram (um trecho do texto mal compreendido, erros \
na escrita, palavras centrais do texto que ele precisou consultar, palavras que o reconhecedor \
não entendeu na leitura em voz alta); vazio se não houver.
Escreva para o estudante, na segunda pessoa ("você entendeu…", "você escreveu…"). Sem notas, \
porcentagens nem elogios. Até 25 palavras por item, específico. Formas na escrita da língua. Se o \
estudante corrigiu interpretações anteriores do tutor, respeite as correções. Escreva \
em «apoio». Responda só com JSON no formato pedido."""


def reading_closing_user(
    *, language: str, lesson_title: str, texts: list[dict], steps: list[dict], lookups: list[dict],
    spoken: list[dict] = (), dictation: list[dict] = (), corrections: list[dict] = (), goals: str = "",
) -> str:  # fmt: skip
    lines = [f"Língua: {language}", f"Lição: {lesson_title}"]
    if goals:
        lines.append(f"Objetivos do estudante nesta língua: {goals}")
    lines += _text_lines(texts, translations=True)
    for s in steps:
        lines.append(f"\nEtapa {s['index'] + 1} ({s['title']})")
        lines.append(f"Enunciado: {s['instruction']}")
        if s.get("expected"):
            lines.append(f"Resposta esperada: {s['expected']}")
        if s["hints"]:
            lines.append("Pistas abertas antes da resposta: " + " | ".join(s["hints"]))
        lines.append(f'Resposta do estudante: "{s["answer"]}"')
        if s.get("tutor"):
            lines.append(f"Retorno do tutor: {s['tutor']}")
    if lookups:
        lines.append(
            "\nGlosas consultadas durante a leitura: "
            + "; ".join(f"{g['word']} '{g.get('translation') or '?'}'" for g in lookups)
        )
    if spoken:
        lines.append("\nLeitura em voz alta (reconhecedor de fala local; a última tentativa de cada linha):")
        for s in sorted(spoken, key=lambda s: (s["text"], s["line"])):
            missed = [t["text"] for t in s["tokens"] if t["status"] == "missed"]
            near = [f"{t['text']} (ouviu {t['heard']})" for t in s["tokens"] if t["status"] == "near"]
            same = s["total"] - len(missed) - len(near)
            detail = [f"não entendeu: {', '.join(missed)}"] if missed else []
            detail += [f"parecidas: {', '.join(near)}"] if near else []
            lines.append(
                f"- texto {s['text'] + 1}, linha {s['line'] + 1}: {same} de {s['total']} palavras iguais"
                + "".join(f"; {d}" for d in detail)
            )
    if dictation:
        lines.append("\nDitado (o estudante ouviu o trecho da gravação e escreveu a linha; a última tentativa):")
        for d in sorted(dictation, key=lambda d: (d["text"], d["line"])):
            missed = [t["text"] for t in d["tokens"] if t["status"] == "missed"]
            near = [f"{t['text']} (escreveu {t['heard']})" for t in d["tokens"] if t["status"] == "near"]
            detail = [f"faltou ou errou: {', '.join(missed)}"] if missed else []
            detail += [f"quase: {', '.join(near)}"] if near else []
            lines.append(
                f"- texto {d['text'] + 1}, linha {d['line'] + 1}: {d['ok']} de {d['total']} palavras certas"
                + "".join(f"; {x}" for x in detail)
                + (f" ({d['tries']} tentativas)" if d.get("tries", 1) > 1 else "")
            )
    if corrections:
        lines.append("\nCorreções do estudante a balanços anteriores desta lição:")
        lines += [f'- o tutor disse "{c["claim"]}"; o estudante corrigiu: "{c["correction"]}"' for c in corrections]
    return "\n".join(lines)
