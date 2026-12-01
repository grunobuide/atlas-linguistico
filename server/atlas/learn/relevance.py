"""Pertinência dos exemplos: o exemplo é do tema, ou de um fenômeno vizinho que a página trata junto?

O plano do tema (do modelo) diz o que é a forma de cada exemplo (`form_label`), a forma de base com
que ela contrasta (`base_label`) e os fenômenos vizinhos cujos exemplos não entram (`contrasts`),
com os termos com que os livros os nomeiam. O código confere cada exemplo, sem modelo:

| Conferência | O exemplo sai quando                                                              |
| ----------- | --------------------------------------------------------------------------------- |
| marca       | o termo logo depois da forma, na célula seguinte da tabela ou entre parênteses    |
|             | (na tabela, "maktabāt" e, ao lado, "(8) sound feminine plural"), nomeia um        |
|             | fenômeno vizinho; se nomeia o tema, o exemplo fica, e as outras não contam        |
| seção       | o termo mais próximo antes da forma na página nomeia um fenômeno vizinho, e não o |
|             | tema, nem há um termo do tema logo antes dele ("broken plurals or sound plurals") |
|             | — em todas as ocorrências da forma; numa página sem nenhum dos termos, vale o     |
|             | último termo da página anterior (a seção continua)                                |
| rótulo      | o rótulo que o próprio modelo deu ao exemplo nomeia a forma de base ou um         |
|             | fenômeno vizinho, e não a forma do tema ("singular", "plural regular")            |
| base        | a forma, sem forma relacionada, é a forma de base de outro exemplo do tema        |
| nome        | nem a página nem o fim da anterior nomeiam o tema ou um vizinho (a busca pelo     |
|             | significado achou uma tabela de verbos para "irregular plural"); não vale num     |
|             | corpus de frases, onde os exemplos vêm da busca das próprias formas               |
| adiante     | a forma vem antes de tudo o que a página nomeia, e longe do primeiro termo, sem   |
|             | termo no fim da página anterior: os compostos do fim de uma seção ("Smør brød")   |
|             | numa página que só depois passa à ordem das palavras ("the V2 rule")              |
| solta       | o tema é de frases (a maior parte dos exemplos tem três palavras ou mais), e o    |
|             | exemplo é uma palavra só ("spiser", tirada de uma frase do corpus)                |

Um exemplo posto de lado fica oculto, com o motivo (`units.doubt`); se o estudante o restaura, ele
fica confirmado e as conferências seguintes não mexem mais nele. O exemplo ocultado à mão também
fica como está.
"""

from __future__ import annotations

import json
import re
import sqlite3

from ..content.text import SCRIPT_RANGES, script_letters, search_form, translit_fold
from ..i18n import tr

MAX_CONTRASTS = 3
MAX_TERMS = 4
TAIL = 1500  # do fim da página anterior, o trecho em que se procura o termo da seção
BOTH = 150  # termos do tema e do vizinho a menos disto um do outro: a passagem trata dos dois
# a forma que vem antes de tudo o que a página nomeia: até aqui do primeiro termo, ainda é a mesma
# passagem ("Hun sang utrolig høyt. ... The adverb ... the V2 rule"); mais longe, é outra seção
AHEAD = 600
# um tema de frases: a maior parte dos exemplos tem `PHRASE` palavras ou mais
SENTENCES, PHRASE = 0.6, 3
# entre a forma e o termo que a marca: a célula seguinte da tabela, com o número da classe
# ("maktabāt | (8) sound feminine plural"), ou um parêntese ("kutub (broken plural)")
MARK_GAP = re.compile(r"\s*(?:\|\s*(?:\(\w{1,3}\)\s*)?|\(\s*)")


def _squash(value) -> str:
    return " ".join(str(value or "").split())


def _fold(term: str) -> str:
    from .planner import _norm  # importação tardia: o planejador importa os temas

    return " ".join(_norm(search_form(term)).split())


def form_term(term: str, script: str) -> bool:
    """Um termo de uma palavra só, na escrita da língua estudada (não latina), é uma forma dela, e
    não o nome de um fenômeno. Sem as vogais, ainda casa com outras formas: "أفعال" (o padrão
    afʿāl de um plural) é também o اِفْعَالَّ (ifʿālla) de uma tabela de verbos."""
    return script in SCRIPT_RANGES and len(term.split()) == 1 and script_letters(term, script) > 0


def explains_in_own_language(meta_lang: str | None, category: str | None, lang: str) -> bool:
    """O livro explica na própria língua estudada (ou não se sabe em qual, e não é um corpus de
    frases): nele, um termo na escrita da língua pode ser o nome de um fenômeno."""
    return meta_lang == lang or (meta_lang is None and category != "corpus")


def _within(small: str, big: str) -> bool:
    """`small` aparece em `big` como palavras inteiras ("plural" em "broken plural")."""
    return bool(small) and re.search(rf"(?<!\w){re.escape(small)}(?!\w)", big) is not None


def _words(text: str) -> set[str]:
    from .planner import _tokens

    return {w[:-1] if w.endswith("s") and len(w) > 4 else w for w in _tokens(text)}


def _names(label_words: set[str], name: set[str]) -> bool:
    """O rótulo nomeia isto? A maioria das palavras próprias do nome está no rótulo."""
    return bool(name) and len(name & label_words) >= max(1, round(0.6 * len(name)))


# ---------------------------------------------------------------- alcance do tema


def clean_scope(raw: dict, title: str, queries: list[str], *, free: list[str] = ()) -> dict:
    """O alcance proposto pelo modelo, sem o que não separa nada. Sai o vizinho com o nome do tema
    e o que não é da mesma categoria: um vizinho é outra maneira de fazer o mesmo, e o nome dele
    tem uma palavra em comum com a forma do tema ("plural regular" para "plural fracto"; "frase
    interrogativa" não é vizinho de "oração com o verbo em segunda posição", que pode ser uma
    pergunta). Sai também o termo que nomeia o tema ou é geral demais (contido num termo do tema).

    `free`: termos de busca do tema que o vizinho pode tomar para si (os que o modelo propôs no
    mesmo plano; ver `split_queries`)."""
    form_label = _squash(raw.get("form_label"))[:80] or title
    base_label = _squash(raw.get("base_label"))[:80]
    free_terms = {_fold(q) for q in free}
    topic_terms = [_fold(q) for q in queries]

    def names_topic(f: str) -> bool:
        # igual a um termo do tema (a não ser um livre), ou contido nele: não separa nada
        return any((f != q or q not in free_terms) and _within(f, q) for q in topic_terms)

    category = _words(form_label) | _words(title)
    contrasts = []
    for c in (raw.get("contrasts") or [])[: MAX_CONTRASTS * 2]:
        if not isinstance(c, dict):
            continue
        label = _squash(c.get("label"))[:80]
        words = _words(label)
        # sem palavra própria, é o tema; sem palavra em comum, é de outra categoria
        if not words - category or not words & category:
            continue
        terms, seen = [], set()
        for t in c.get("terms") or []:
            t = _squash(t)[:60]
            f = _fold(t)
            if len(f) < 3 or f in seen or names_topic(f):
                continue
            seen.add(f)
            terms.append(t)
        if terms:
            contrasts.append({"label": label, "terms": terms[:MAX_TERMS]})
        if len(contrasts) == MAX_CONTRASTS:
            break
    return {"form_label": form_label, "base_label": base_label, "contrasts": contrasts}


def split_queries(raw: dict, title: str, proposed: list[str], extra: list[str]) -> tuple[list[str], dict]:
    """O plano de um tema novo: o termo que o modelo pôs na busca e também entre os vizinhos é
    do vizinho ("broken plural" num tema de plural regular traria as páginas do plural fracto) e
    sai da busca; os termos já conferidos nos livros (`extra`, os de um passo de percurso) ficam.
    Devolve (termos de busca, alcance)."""
    from .topics import clean_queries

    queries = clean_queries(list(proposed) + list(extra), limit=8)
    scope = clean_scope(raw, title, queries, free=[q for q in proposed if _fold(q) not in {_fold(x) for x in extra}])
    taken = {_fold(t) for c in scope["contrasts"] for t in c["terms"]}
    rest = [q for q in queries if _fold(q) not in taken]
    if not rest:  # tudo era do vizinho: a busca fica, e o vizinho perde esses termos
        return queries, clean_scope(raw, title, queries)
    return rest, scope


def load_scope(raw: str | None) -> dict | None:
    return json.loads(raw) if raw else None


def plan_scope(conn: sqlite3.Connection, topic_id: int, llm) -> dict:
    """O alcance de um tema montado antes da conferência (uma chamada ao modelo)."""
    from . import prompts
    from .topics import meta_languages, prompt_label

    t = conn.execute("SELECT lang, title, summary, queries FROM topics WHERE id = ?", (topic_id,)).fetchone()
    label = prompt_label(t["lang"])
    queries = json.loads(t["queries"])
    data = llm(
        prompts.PLAN_SYSTEM,
        prompts.scope_user(t["title"], t["summary"] or "", queries, label, meta_languages(conn, t["lang"])),
        prompts.SCOPE_SCHEMA,
    )
    scope = clean_scope(data, t["title"], queries)
    with conn:
        conn.execute("UPDATE topics SET scope = ? WHERE id = ?", (json.dumps(scope, ensure_ascii=False), topic_id))
    return scope


# ---------------------------------------------------------------- seção da página


def anchors(scope: dict, queries: list[str]) -> list[tuple[str, str, str]]:
    """(termo, "topic" | "contrast", rótulo). Um termo do tema contido num termo de um vizinho
    ("plural" em "broken plural") não diz de que seção é a forma e fica de fora."""
    contrast = [(t, "contrast", c["label"]) for c in scope.get("contrasts") or [] for t in c["terms"]]
    folded = [_fold(t) for t, _, _ in contrast]
    topic = [(q, "topic", scope.get("form_label") or "") for q in queries if not any(_within(_fold(q), f) for f in folded)]
    return topic + contrast


def space_text(text: str, space: str) -> str:
    """O texto no espaço em que as formas são achadas (topics._spots): "sf" é a escrita da língua
    sem vogais, "tf" a transliteração normalizada."""
    return search_form(text).casefold() if space == "sf" else translit_fold(text)


def _term_pattern(term: str) -> str:
    """O termo como palavras inteiras, com o plural ("broken plurals") e, entre duas palavras dele,
    no máximo uma a mais ("sound masculine plural" para "sound plural")."""
    words = [re.escape(w) + r"\w{0,3}" for w in term.split()]
    return r"(?<!\w)" + r"(?:\s+\w+)?\s+".join(words) + r"(?!\w)"


def term_hits(text: str, terms: list[tuple[str, str, str]]) -> list[tuple[int, int, str, str, str]]:
    """Onde cada termo aparece (início, fim, tipo, rótulo, termo), como palavras (aceita o plural
    e uma palavra no meio: "sound masculine plural"); quando dois se sobrepõem, fica o mais longo."""
    hits = []
    for term, kind, label in terms:
        if len(term) < 3:
            continue
        for m in re.finditer(_term_pattern(term), text):
            hits.append((m.start(), m.end(), kind, label, term))
    hits.sort(key=lambda h: (h[0], h[0] - h[1]))
    out: list[tuple[int, int, str, str, str]] = []
    for h in hits:
        if out and h[0] < out[-1][1]:
            if h[1] - h[0] > out[-1][1] - out[-1][0]:
                out[-1] = h
            continue
        out.append(h)
    return out


class PageTerms:
    """Os termos do tema e dos vizinhos numa página, nos dois espaços de comparação."""

    def __init__(self, text: str, prev_text: str | None, terms: list[tuple[str, str, str]]):
        self.text, self.hits, self.tail, self.prev = {}, {}, {}, {}
        for space in ("sf", "tf"):
            normalized = [(space_text(t, space), kind, label) for t, kind, label in terms]
            self.text[space] = space_text(text, space)
            self.hits[space] = term_hits(self.text[space], normalized)
            self.tail[space] = term_hits(space_text((prev_text or "")[-TAIL:], space), normalized)[-2:]
            # a página não nomeia nada: continua a seção da anterior (se nomeia, uma seção nova pode
            # começar antes do primeiro termo, com um título que não usa os termos)
            if not self.hits[space]:
                self.prev[space] = self.tail[space]
        self.judged = bool(terms)

    def names_something(self) -> bool:
        """A página (ou o fim da anterior) nomeia o tema ou um vizinho? Sem termos, não há como dizer."""
        return not self.judged or any(self.hits[s] or self.prev.get(s) for s in self.hits)

    def section(self, spots: dict[str, list[int]]) -> tuple[str, str] | None:
        """Se a forma aparece só depois de termos de vizinhos: (rótulo, termo como na página)."""
        found = None
        for space, positions in spots.items():
            hits = self.hits.get(space) or []
            for pos in positions:
                before = [h for h in hits if h[1] <= pos] or self.prev.get(space) or []
                h = before[-1] if before else None
                g = before[-2] if len(before) > 1 else None
                if h is None or h[2] == "topic" or (g and g[2] == "topic" and h[0] - g[1] <= BOTH):
                    return None
                found = found or h
        return (found[3], found[4]) if found else None

    def ahead(self, spots: dict[str, list[int]]) -> str | None:
        """Se a forma vem só antes de tudo o que a página nomeia, a `AHEAD` ou mais do primeiro termo,
        e o fim da página anterior não nomeia nada: o primeiro termo, como na página."""
        found = None
        for space, positions in spots.items():
            hits = self.hits.get(space) or []
            if not hits or self.tail.get(space):
                return None
            for pos in positions:
                if hits[0][0] - pos < AHEAD:
                    return None
                found = found or hits[0]
        return found[4] if found else None

    def mark(self, spots: dict[str, list[int]], keys: dict[str, list[str]]) -> tuple[str, str, str] | None:
        """O termo que a página põe logo depois da forma (ver `MARK_GAP`): (tipo, rótulo, termo como
        na página). Basta uma ocorrência marcada com o tema; senão, vale a marca de um vizinho."""
        found = None
        for space, positions in spots.items():
            text, hits = self.text[space], self.hits.get(space) or []
            for pos in positions:
                if pos and text[pos - 1].isalnum():
                    continue  # no meio de outra palavra
                for k in keys.get(space) or []:
                    if not text.startswith(k, pos):
                        continue
                    end = pos + len(k)
                    h = next((h for h in hits if h[0] >= end), None)
                    if h and MARK_GAP.fullmatch(text, end, h[0]):
                        if h[2] == "topic":
                            return h[2], h[3], text[h[0] : h[1]]
                        found = found or (h[2], h[3], text[h[0] : h[1]])
                    break
        return found


def form_keys(text: str, translit: str | None, non_latin: bool) -> dict[str, list[str]]:
    """A forma como é procurada em cada espaço (as mesmas chaves de `topics._spots`)."""
    keys: dict[str, list[str]] = {}
    if text:
        if non_latin:
            keys["sf"] = [search_form(text).casefold()]
        else:
            keys["tf"] = [translit_fold(text)]
    if translit:
        keys.setdefault("tf", []).append(translit_fold(translit))
    return keys


# ---------------------------------------------------------------- as conferências


def label_doubt(label: str | None, scope: dict, *, paired: bool = False) -> str | None:
    """O rótulo do exemplo nomeia a forma de base ou um vizinho, e não a forma do tema?

    A forma de base só conta num exemplo sem forma relacionada (o par mostra o contraste do tema:
    "pretérito imperfeito ← infinitivo imperfeito" num tema de aspecto) e com o nome dela inteiro
    no rótulo; um vizinho, com a maioria das palavras próprias do nome."""
    lw = _words(label or "")
    if not lw:
        return None
    form = _words(scope.get("form_label") or "")
    base = scope.get("base_label") or ""
    others = ([("base", base)] if base else []) + [("contrast", c["label"]) for c in scope.get("contrasts") or []]
    other_words = set().union(*(_words(lab) for _, lab in others)) if others else set()
    if _names(lw, form - other_words):
        return None
    for kind, lab in others:
        own = _words(lab) - form
        if kind == "base" and (paired or not own or not own <= lw):
            continue
        if _names(lw, own):
            if kind == "base":
                return tr("o próprio rótulo do exemplo ({label}) diz que ele é a forma de base: {other}", label=label, other=lab)
            return tr("o próprio rótulo do exemplo ({label}) diz que ele é outro fenômeno: {other}", label=label, other=lab)
    return None


def mark_doubt(mark: tuple[str, str, str] | None) -> str | None:
    if not mark or mark[0] == "topic":
        return None
    _, label, term = mark
    return tr("na página, a forma vem marcada como “{term}”, que é {label}", term=term, label=label)


def unnamed_doubt(pt: PageTerms, corpus: bool) -> str | None:
    if corpus or pt.names_something():
        return None
    return tr("a página não nomeia o tema nem um fenômeno vizinho")


def section_doubt(section: tuple[str, str] | None) -> str | None:
    if not section:
        return None
    label, term = section
    return tr("na página, a forma vem depois de “{term}”, que trata de {label}", term=term, label=label)


def ahead_doubt(term: str | None) -> str | None:
    if not term:
        return None
    return tr("na página, a forma vem numa seção anterior, longe de “{term}”, o primeiro termo que a página nomeia", term=term)


def sentence_topic(units: list[dict]) -> bool:
    """A maior parte dos exemplos do tema tem `PHRASE` palavras ou mais (o tema é de frases)?"""
    long = sum(1 for u in units if len((u.get("text") or "").split()) >= PHRASE)
    return bool(units) and long >= SENTENCES * len(units)


def lone_doubt(text: str, sentences: bool) -> str | None:
    if not sentences or len(text.split()) > 1:
        return None
    return tr("o tema é de frases, e o exemplo é uma palavra só")


def base_doubts(units: list[dict]) -> dict[int, str]:
    """Formas sem forma relacionada que o livro dá como base de outro exemplo do tema."""
    from .topics import unit_key

    bases: dict[str, dict] = {}
    for u in units:
        rel = u.get("related") or {}
        key = unit_key(rel.get("text") or "", rel.get("translit"))
        if key:
            bases.setdefault(key, u)
    out = {}
    for u in units:
        if u.get("related"):
            continue
        other = bases.get(unit_key(u["text"], u.get("translit")))
        if other and other["id"] != u["id"]:
            what = (other["related"].get("label") or tr("forma de base")).lower()
            out[u["id"]] = tr("o livro dá essa forma como {what} de {form}", what=what, form=other["text"])
    return out


def check_units(conn: sqlite3.Connection, topic_id: int) -> dict:
    """Confere os exemplos do tema contra o alcance; põe de lado (oculta, com o motivo) os de fora
    e devolve à lista os que a conferência anterior tinha posto de lado e agora passam."""
    from .topics import _spots, language, list_units

    t = conn.execute("SELECT lang, kind, queries, scope FROM topics WHERE id = ?", (topic_id,)).fetchone()
    scope = load_scope(t["scope"]) if t else None
    if not scope or t["kind"] == "lesson":
        return {"checked": 0, "doubted": 0, "restored": 0, "hidden": []}
    script = language(t["lang"])["script"]
    non_latin = script in SCRIPT_RANGES
    terms = anchors(scope, json.loads(t["queries"]))
    # num livro que explica em outra língua, um termo de uma palavra na escrita da língua é uma
    # forma dela: não diz de que seção é o exemplo
    named = [x for x in terms if not form_term(x[0], script)]
    units = list_units(conn, topic_id, include_hidden=True)
    pages: dict[tuple[int, int], tuple[str, str, PageTerms, bool]] = {}

    def page(material_id: int, n: int):
        key = (material_id, n)
        if key not in pages:
            rows = {
                r["page"]: r["text"]
                for r in conn.execute(
                    "SELECT page, text FROM pages WHERE material_id = ? AND page IN (?, ?)", (material_id, n - 1, n)
                )
            }
            m = conn.execute("SELECT meta_lang, category FROM materials WHERE id = ?", (material_id,)).fetchone()
            own = m is not None and explains_in_own_language(m["meta_lang"], m["category"], t["lang"])
            text = rows.get(n) or ""
            pages[key] = (
                search_form(text).casefold(), translit_fold(text), PageTerms(text, rows.get(n - 1), terms if own else named),
                m is not None and m["category"] == "corpus",
            )  # fmt: skip
        return pages[key]

    open_ = [u for u in units if not u["confirmed"] and (not u["hidden"] or u["doubt"])]
    doubts: dict[int, str | None] = {}
    marked = set()  # a página marca a forma com o tema: fica
    for u in open_:
        src = u["source"]
        page_sf, page_tf, pt, corpus = page(src["material_id"], src["page"])
        _, spots = _spots(u["text"], u.get("translit") or "", page_sf, page_tf, non_latin)
        mark = pt.mark(spots, form_keys(u["text"], u.get("translit"), non_latin)) if spots else None
        if mark and mark[0] == "topic":
            doubts[u["id"]] = None
            marked.add(u["id"])
            continue
        doubts[u["id"]] = (mark_doubt(mark) or section_doubt(pt.section(spots))) if spots else None
        doubts[u["id"]] = doubts[u["id"]] or label_doubt(u.get("label"), scope, paired=bool(u.get("related")))
        doubts[u["id"]] = doubts[u["id"]] or unnamed_doubt(pt, corpus)
        doubts[u["id"]] = doubts[u["id"]] or (ahead_doubt(pt.ahead(spots)) if spots else None)
    # a base: entre os que ficam e os confirmados (um exemplo posto de lado ainda mostra a base dele)
    for uid, why in base_doubts(units).items():
        if uid in doubts and not doubts[uid] and uid not in marked:
            doubts[uid] = why
    # a palavra solta: o tema é de frases entre os exemplos que passam nas outras conferências (os
    # ocultados à mão não contam; as palavras soltas contam, e a conta não muda depois que saem)
    kept = [u for u in units if (u["confirmed"] or not u["hidden"] or u["doubt"]) and not doubts.get(u["id"])]
    sentences = sentence_topic(kept)
    for u in open_:
        if not doubts[u["id"]] and u["id"] not in marked:
            doubts[u["id"]] = lone_doubt(u["text"], sentences)

    hidden, restored = [], 0
    with conn:
        for u in open_:
            why = doubts[u["id"]]
            if why and (not u["hidden"] or u["doubt"] != why):
                conn.execute("UPDATE units SET hidden = 1, doubt = ? WHERE id = ?", (why, u["id"]))
                if not u["hidden"]:
                    hidden.append(u["id"])
            elif not why and u["doubt"]:
                conn.execute("UPDATE units SET hidden = 0, doubt = NULL WHERE id = ?", (u["id"],))
                restored += 1
    doubted = sum(1 for u in open_ if doubts[u["id"]])
    return {"checked": len(open_), "doubted": doubted, "restored": restored, "hidden": hidden}


def confirm(conn: sqlite3.Connection, unit_id: int) -> None:
    """O estudante restaurou o exemplo: ele é do tema, e a conferência não mexe mais nele."""
    with conn:
        conn.execute("UPDATE units SET confirmed = 1, doubt = NULL WHERE id = ?", (unit_id,))


def run_check(conn: sqlite3.Connection, topic_id: int, settings, *, llm=None, progress=None) -> dict:
    """Confere um tema já montado (tarefa "check"): o alcance, se o tema ainda não tem (modelo), e
    os exemplos (código). Se saiu um exemplo da investigação e ninguém a está fazendo, ela é
    montada de novo com os exemplos que ficaram."""
    from ..ai.providers import JsonModel
    from .topics import build_discovery, list_units

    progress = progress or (lambda *_: None)
    t = conn.execute("SELECT kind, scope FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t or t["kind"] == "lesson":
        raise ValueError(tr("Só os temas de exploração têm a conferência dos exemplos"))
    model = llm
    try:
        if t["scope"] is None:
            progress("scope", 0, 1)
            model = model or JsonModel(conn, settings)
            plan_scope(conn, topic_id, model)
            progress("scope", 1, 1)
        progress("check", 0, 1)
        r = check_units(conn, topic_id)
        progress("check", 1, 1)
        r["discovery"] = False
        if r["hidden"] and _in_discovery(conn, topic_id, set(r["hidden"])) and not _investigating(conn, topic_id):
            if len(list_units(conn, topic_id)) >= 4:
                progress("activity", 0, 1)
                model = model or JsonModel(conn, settings)
                build_discovery(conn, topic_id, model, getattr(model, "label", None))
                progress("activity", 1, 1)
                r["discovery"] = True
        return r
    finally:
        if model is not None and llm is None:
            model.close()


def _in_discovery(conn: sqlite3.Connection, topic_id: int, unit_ids: set[int]) -> bool:
    row = conn.execute(
        "SELECT content FROM activities WHERE topic_id = ? AND kind = 'discovery'", (topic_id,)
    ).fetchone()
    if not row:
        return False
    steps = json.loads(row["content"]).get("steps") or []
    return any(set(st.get("unit_ids") or []) & unit_ids for st in steps)


def _investigating(conn: sqlite3.Connection, topic_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM sessions WHERE topic_id = ? AND status = 'active' LIMIT 1", (topic_id,)
    ).fetchone() is not None
