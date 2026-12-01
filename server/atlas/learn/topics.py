"""Temas: plano de busca, seleção de páginas, extração verificada de exemplos e atividade.

Construir um tema:
1. plano — o modelo transforma o pedido ("plural fracto") em título, termos de busca e
   traços a anotar;
2. páginas — busca nos livros da língua e escolhe as mais pertinentes, poucas por livro;
3. transcrição — páginas de livros cuja escrita sai ilegível do PDF passam pelo modelo de
   visão local;
4. exemplos — o modelo extrai unidades de cada página; só ficam as que são encontradas
   no texto da página (na escrita da língua ou na transliteração);
5. atividade — o modelo monta uma atividade de descoberta com os exemplos.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from ..ai.errors import ProviderError
from ..catalog.queries import _lang_info
from ..catalog.rules import lang_name, load_languages
from ..content import vectors
from ..content.search import MIN_TERM
from ..content.text import SCRIPT_RANGES, repair_translit, script_letters, search_form, translit_fold
from ..ldb import store as ldb_store
from . import metalang, prompts, relevance, support
from ..i18n import in_text, tr

Progress = Callable[[str, int, int], None]
JsonFn = Callable[[str, str, dict], dict]
OcrFn = Callable[[int, int], None]

MAX_PAGE_CHARS = 7000
MAX_UNITS_PER_PAGE = 10
PER_BOOK = 3
SEMANTIC_DEPTH = 40  # páginas por pergunta na busca semântica
SEMANTIC_WEIGHT = 0.5  # a semântica completa a exata: o termo achado no livro vem na frente
EXCERPT_CHARS = 2500
GARBLED_BOOK = 0.02  # cobertura de escrita abaixo disso: o PDF não entrega a escrita da língua
CORPUS_PAGES = 3  # páginas de frases (Language-DB-V1) por montagem, achadas pelas formas dos exemplos
CORPUS_FORMS = 12  # formas buscadas nas frases

_EDGE = ".,;:!?()[]{}«»“”„‘’'\"…–—/*• \t"
_LATIN = re.compile(r"[A-Za-zÀ-ɏḀ-ỿ]+")
_LINE_NUM = re.compile(r"\d+\s*$")


class TopicError(Exception):
    """Falha da construção do tema; a mensagem é mostrada ao usuário."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def language(code: str) -> dict:
    info = load_languages().get(code, {})
    return {
        "code": code,
        "name": lang_name(info, code),
        "endonym": info.get("endonym"),
        "script": info.get("script", "Latn"),
        "dir": info.get("dir", "ltr"),
    }


def prompt_name(code: str) -> str:
    """O nome da língua dentro dos prompts, que são escritos em português ("norueguês")."""
    return load_languages().get(code, {}).get("name", code)


def prompt_label(code: str) -> str:
    """O nome com o endônimo, para os prompts: "árabe (العربية)"."""
    info = load_languages().get(code, {})
    name = info.get("name", code)
    return f"{name} ({info['endonym']})" if info.get("endonym") else name


# ---------------------------------------------------------------- leitura


def _topic(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["queries"] = json.loads(d["queries"])
    d["features"] = json.loads(d["features"])
    d["scope"] = relevance.load_scope(d.get("scope"))
    d["language"] = _lang_info(d["lang"]) | {"dir": language(d["lang"])["dir"]}
    return d


UNIT_SELECT = """SELECT u.*, m.title AS book, m.origin AS book_origin, p.label AS page_label,
           s.name AS item_source, i.ref AS item_ref, i.license AS item_license, i.author AS item_author,
           i.url AS item_url
    FROM units u
    LEFT JOIN materials m ON m.id = u.material_id
    LEFT JOIN pages p ON p.material_id = u.material_id AND p.page = u.page
    LEFT JOIN items i ON i.id = u.item_id
    LEFT JOIN ldb_sources s ON s.id = i.source"""


def counterpart(text: str | None, related: str | None) -> bool:
    """A forma relacionada é a contraparte da forma, e não um pedaço dela nem a frase de onde ela
    saiu: as duas têm o mesmo tamanho, com uma palavra a mais ou a menos no máximo (kitāb → kutub;
    "Jeg spiser fisk i dag" → "I dag spiser jeg fisk"; um artigo, um auxiliar). O par serve para
    prever uma forma a partir da outra (o teste da investigação, o exercício de transformar), e
    ninguém prevê "I dag spiser jeg fisk" a partir de "I dag", nem "Ruf mich morgen an" a partir
    de "anrufen"."""
    return abs(len((text or "").split()) - len((related or "").split())) <= 1


def unit_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    rel = json.loads(d["related"]) if d["related"] else None
    # o par guardado fica no banco; só não vale como par (ver `counterpart`)
    d["related"] = rel if rel and counterpart(d["text"], rel.get("text")) else None
    d["features"] = json.loads(d["features"])
    d["hidden"] = bool(d["hidden"])
    d["confirmed"] = bool(d["confirmed"])
    d["source"] = {
        "material_id": d.pop("material_id"),
        "title": d.pop("book"),
        "page": d.pop("page"),
        "label": d.pop("page_label"),
        "origin": d.pop("book_origin"),
        # Language-DB-V1: o item em que o exemplo foi achado (a frase, o artigo), com a licença
        "item": ldb_store.citation(row),
    }
    for k in ("item_id", "item_source", "item_ref", "item_license", "item_author", "item_url"):
        d.pop(k, None)
    return d


def list_units(conn: sqlite3.Connection, topic_id: int, *, include_hidden: bool = False) -> list[dict]:
    where = "u.topic_id = ?" + ("" if include_hidden else " AND u.hidden = 0")
    rows = conn.execute(f"{UNIT_SELECT} WHERE {where} ORDER BY u.id", (topic_id,)).fetchall()
    return support.localize_units(support.topic_strings(conn, topic_id), [unit_dict(r) for r in rows])


def list_topics(conn: sqlite3.Connection, lang: str | None = None, *, lessons: bool = False) -> list[dict]:
    """Temas de exploração (com `lessons`, também as lições preparadas dos percursos)."""
    conds, params = ([] if lessons else ["t.kind = 'phenomenon'"]), []
    if lang:
        conds.append("t.lang = ?")
        params.append(lang)
    where = f"WHERE {' AND '.join(conds)}" if conds else ""
    rows = conn.execute(
        f"""SELECT t.*,
              (SELECT COUNT(*) FROM units u WHERE u.topic_id = t.id AND u.hidden = 0) AS units,
              (SELECT COUNT(DISTINCT u.material_id) FROM units u
                 WHERE u.topic_id = t.id AND u.hidden = 0) AS books,
              (SELECT COUNT(*) FROM attempts a WHERE a.topic_id = t.id) AS attempts,
              (SELECT MAX(created_at) FROM attempts a WHERE a.topic_id = t.id) AS practiced_at
            FROM topics t {where} ORDER BY COALESCE(practiced_at, t.updated_at) DESC""",
        params,
    ).fetchall()
    return [support.localize_topic(conn, _topic(r)) for r in rows]


def get_topic(conn: sqlite3.Connection, topic_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not row:
        return None
    t = support.localize_topic(conn, _topic(row))
    t["units"] = list_units(conn, topic_id, include_hidden=True)
    # `units`: os exemplos à vista de cada livro (sem os postos de lado pela conferência ou removidos)
    t["sources"] = [
        dict(r)
        for r in conn.execute(
            """SELECT tp.material_id, m.title, m.origin, COUNT(*) AS pages,
                      (SELECT COUNT(*) FROM units u
                         WHERE u.topic_id = tp.topic_id AND u.material_id = tp.material_id AND u.hidden = 0) AS units,
                      GROUP_CONCAT(tp.page) AS page_list, SUM(tp.error IS NOT NULL) AS errors
               FROM topic_pages tp JOIN materials m ON m.id = tp.material_id
               WHERE tp.topic_id = ? GROUP BY tp.material_id ORDER BY units DESC, m.title""",
            (topic_id,),
        )
    ]
    for s in t["sources"]:
        s["page_list"] = sorted(int(p) for p in (s["page_list"] or "").split(",") if p)
    acts = {
        r["kind"]: json.loads(r["content"])
        for r in conn.execute(
            "SELECT kind, content FROM activities WHERE topic_id = ? ORDER BY id", (topic_id,)
        )
    }
    d = support.topic_strings(conn, topic_id)
    t["discovery"] = support.localize_reading(d, acts.get("discovery"))
    t["reading"] = support.localize_reading(d, acts.get("reading"))  # lição de um percurso: textos, perguntas e escrita
    t["path"] = None
    if t["path_id"]:
        p = conn.execute(
            "SELECT p.id, p.title, p.material_id FROM paths p WHERE p.id = ?", (t["path_id"],)
        ).fetchone()
        t["path"] = dict(p) | {"lesson": t["lesson"]} if p else None
    t["in_paths"] = [
        dict(r) | {"origin": r["topic_id"] == topic_id, "title": support.path_title(conn, r["id"], r["title"])}
        for r in conn.execute(
            """SELECT p.id, p.title, p.topic_id, p.status, s.n,
                      (SELECT COUNT(*) FROM path_steps x WHERE x.path_id = p.id) AS total
               FROM path_steps s JOIN paths p ON p.id = s.path_id
               WHERE s.topic_id = ? ORDER BY p.updated_at DESC""",
            (topic_id,),
        )
    ]
    if not any(s["origin"] for s in t["in_paths"]):
        # percurso ainda sendo planejado (sem passos) a partir deste tema
        if p := conn.execute("SELECT id, title, topic_id, status FROM paths WHERE topic_id = ?", (topic_id,)).fetchone():
            t["in_paths"].insert(0, dict(p) | {"n": None, "total": 0, "origin": True,
                                             "title": support.path_title(conn, p["id"], p["title"])})
    # ponto de gramática de uma lição de percurso (learn/lesson_points.py)
    t["in_lessons"] = [
        dict(r) | {"lesson_title": support.title(conn, r["lesson_id"], r["lesson_title"])}
        for r in conn.execute(
            """SELECT p.topic_id AS lesson_id, l.title AS lesson_title, l.path_id, x.title AS path_title,
                      x.material_id, p.n, p.heading, p.page, pg.label
               FROM lesson_points p JOIN topics l ON l.id = p.topic_id JOIN paths x ON x.id = l.path_id
               LEFT JOIN pages pg ON pg.material_id = x.material_id AND pg.page = p.page
               WHERE p.point_topic_id = ? ORDER BY l.lesson""",
            (topic_id,),
        )
    ]
    t["attempts"] = conn.execute(
        "SELECT COUNT(*) FROM attempts WHERE topic_id = ?", (topic_id,)
    ).fetchone()[0]
    return t


# ---------------------------------------------------------------- escrita


def create_topic(conn: sqlite3.Connection, lang: str, request: str) -> int:
    request = " ".join((request or "").split())
    langs = load_languages()
    if lang not in langs:
        raise ValueError(tr("Língua desconhecida: {code}", code=lang))
    if len(request) < 3:
        raise ValueError(tr("Descreva o tema em algumas palavras."))
    has_text = conn.execute(
        "SELECT 1 FROM pages p JOIN materials m ON m.id = p.material_id "
        "WHERE m.lang = ? AND p.source != 'none' LIMIT 1",
        (lang,),
    ).fetchone()
    if not has_text:
        name = in_text(lang_name(langs[lang], lang))
        raise ValueError(tr("Os livros de {language} ainda não foram lidos: prepare a língua antes de montar um tema.", language=name))
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO topics (lang, request, title, status, created_at, updated_at) "
            "VALUES (?, ?, ?, 'new', ?, ?)",
            (lang, request, request[:80], now, now),
        )
    return cur.lastrowid


def delete_topic(conn: sqlite3.Connection, topic_id: int) -> bool:
    with conn:
        return conn.execute("DELETE FROM topics WHERE id = ?", (topic_id,)).rowcount > 0


def set_unit_hidden(conn: sqlite3.Connection, topic_id: int, unit_id: int, hidden: bool) -> bool:
    """Remover ou restaurar um exemplo. Restaurado, ele fica confirmado como do tema: a
    conferência da pertinência (learn/relevance.py) não o põe mais de lado."""
    with conn:
        ok = (
            conn.execute(
                "UPDATE units SET hidden = ? WHERE id = ? AND topic_id = ?",
                (int(hidden), unit_id, topic_id),
            ).rowcount
            > 0
        )
    if ok and not hidden:
        relevance.confirm(conn, unit_id)
    return ok


def _set_status(conn: sqlite3.Connection, topic_id: int, status: str, **fields) -> None:
    sets = ", ".join(f"{k} = ?" for k in fields)
    with conn:
        conn.execute(
            f"UPDATE topics SET status = ?, updated_at = ?{', ' + sets if sets else ''} WHERE id = ?",
            (status, _now(), *fields.values(), topic_id),
        )


def abort_build(conn: sqlite3.Connection, topic_id: int, error: str | None) -> None:
    """A construção parou (cancelada, interrompida ou com um erro inesperado): o tema não fica
    preso em "construindo"; com exemplos, continua utilizável."""
    row = conn.execute("SELECT status FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if row and row["status"] in ("new", "building"):
        _set_status(conn, topic_id, "ready" if list_units(conn, topic_id) else "error", error=error)


# ---------------------------------------------------------------- 1. plano


def meta_languages(conn: sqlite3.Connection, lang: str) -> list[str]:
    """As línguas em que os livros da língua explicam a gramática. Quando a maior parte das páginas
    é de livros sem língua de explicação identificada (os escritos na própria língua, como os de
    norueguês para imigrantes), a própria língua vem primeiro."""
    rows = conn.execute(
        """SELECT CASE WHEN meta_lang = lang THEN NULL ELSE meta_lang END AS meta, SUM(text_pages) AS pages
           FROM materials WHERE lang = ? AND duplicate_of IS NULL AND text_pages > 0 AND category != 'corpus'
           GROUP BY meta ORDER BY pages DESC""",
        (lang,),
    ).fetchall()
    known = [r for r in rows if r["meta"]][:3]
    out = [prompt_name(r["meta"]).lower() for r in known]
    unknown = next((r["pages"] for r in rows if not r["meta"]), 0)
    if unknown > (known[0]["pages"] if known else 0):
        out.insert(0, prompt_name(lang).lower())
    return out


def clean_queries(raw, limit: int = 6) -> list[str]:
    """Termos de busca utilizáveis: sem pontuação nas pontas, curtos demais ou repetidos."""
    out: list[str] = []
    for q in raw or []:
        q = " ".join(str(q).split()).strip(_EDGE)
        if len(search_form(q)) >= MIN_TERM and q.casefold() not in {x.casefold() for x in out}:
            out.append(q)
    return out[:limit]


def plan_topic(conn: sqlite3.Connection, topic_id: int, llm: JsonFn, extra_queries: list[str] | tuple = ()) -> None:
    """Título, resumo, termos de busca e traços do tema. `extra_queries`: termos já conferidos nos
    livros (os de um passo de percurso), somados aos que o modelo propõe."""
    t = conn.execute("SELECT lang, request FROM topics WHERE id = ?", (topic_id,)).fetchone()
    label = prompt_label(t["lang"])
    data = llm(
        prompts.PLAN_SYSTEM,
        prompts.plan_user(t["request"], label, meta_languages(conn, t["lang"])),
        prompts.PLAN_SCHEMA,
    )
    title = (str(data.get("title") or "").strip() or t["request"])[:120]
    # o termo que o modelo pôs na busca e também entre os vizinhos é do vizinho: sai da busca
    queries, scope = relevance.split_queries(data, title, clean_queries(data.get("queries")), clean_queries(extra_queries))
    if not queries:
        queries = [t["request"]]
    features = []
    for f in (data.get("features") or [])[:2]:
        key = re.sub(r"[^a-z0-9_]", "", str(f.get("key", "")).lower())
        label_ = " ".join(str(f.get("label", "")).split())
        if key and label_ and key not in {x["key"] for x in features}:
            features.append({"key": key, "label": label_, "hint": str(f.get("hint", "")).strip()})
    with conn:
        conn.execute(
            "UPDATE topics SET title = ?, summary = ?, queries = ?, features = ?, scope = ?, "
            "updated_at = ? WHERE id = ?",
            (
                title,
                str(data.get("summary") or "").strip() or None,
                json.dumps(queries, ensure_ascii=False),
                json.dumps(features, ensure_ascii=False),
                json.dumps(scope, ensure_ascii=False),
                _now(),
                topic_id,
            ),
        )


# ---------------------------------------------------------------- 2. páginas


@dataclass
class PageRef:
    material_id: int
    page: int
    needs_ocr: bool
    via: str = "exact"  # exact | semantic | both: que busca achou a página


def _looks_like_index(text: str) -> bool:
    """Índice remissivo, sumário ou lista de referências: muitos números, pouco exemplo."""
    chars = [c for c in text if not c.isspace()]
    if chars and sum(c.isdigit() for c in chars) / len(chars) > 0.12:
        return True
    lines = [line for line in text.splitlines() if line.strip()]
    return len(lines) > 8 and sum(bool(_LINE_NUM.search(x)) for x in lines) / len(lines) > 0.5


def search_hits(
    conn: sqlite3.Connection, lang: str, query: str, limit: int = 80, *, corpus: bool = False
) -> list[sqlite3.Row]:
    """Páginas dos livros da língua em que o termo aparece, da mais pertinente à menos. Com
    `corpus`, só as páginas de frases (Language-DB-V1: Tatoeba, treebanks); sem ele, só as outras."""
    phrase = search_form(query)
    if len(phrase) < MIN_TERM:
        return []
    try:
        return conn.execute(
            f"""SELECT p.material_id, p.page, p.text, m.script_coverage, m.meta_lang, m.category
               FROM pages_fts JOIN pages p ON p.id = pages_fts.rowid
               JOIN materials m ON m.id = p.material_id
               WHERE pages_fts MATCH ? AND m.lang = ? AND m.duplicate_of IS NULL
                 AND m.category {'=' if corpus else '!='} 'corpus'
               ORDER BY bm25(pages_fts) LIMIT ?""",
            ('"' + phrase.replace('"', '""') + '"', lang, limit),
        ).fetchall()
    except sqlite3.OperationalError:
        return []


def corpus_queries(forms: list[str]) -> list[str]:
    """O que buscar nas frases do Language-DB-V1: a forma, se tem uma ou duas palavras; num
    exemplo que é uma frase inteira (que não se repete igual no corpus), cada par de palavras
    seguidas, que guarda a ordem — num tema de sintaxe é ela que importa ("spiste hun")."""
    out: dict[str, str] = {}
    for form in forms:
        words = [w.strip(_EDGE + "،؛؟") for w in form.split()]
        words = [w for w in words if w]
        parts = [" ".join(words)] if len(words) <= 2 else [f"{a} {b}" for a, b in zip(words, words[1:])]
        for q in parts:
            out.setdefault(q.casefold(), q)
    return list(out.values())


def useful_page(text: str) -> bool:
    """Página com conteúdo para o tema: nem curta demais, nem índice ou sumário."""
    return len(text) >= 300 and not _looks_like_index(text)


def select_pages(
    conn: sqlite3.Connection, topic_id: int, lang: str, queries: list[str], limit: int, *, corpus: bool = False
) -> list[PageRef]:
    """Páginas ainda não consultadas, por fusão de rankings das buscas, até PER_BOOK por livro.

    Cada termo de busca entra na busca exata (FTS) e, se a língua tem índice de vetores, na
    semântica; o pedido do estudante, como ele escreveu (em português), entra só na semântica.
    Com `corpus`, só as páginas de frases do Language-DB-V1, pela busca exata das formas.

    Um termo de uma palavra na escrita da língua (`relevance.form_term`) só busca nos livros que
    explicam na própria língua: num livro em inglês, "أفعال" acharia formas, não o fenômeno.
    """
    script = language(lang)["script"]
    forms = set() if corpus else {q for q in queries if relevance.form_term(q, script)}

    def heard(q: str, r: sqlite3.Row) -> bool:
        return q not in forms or relevance.explains_in_own_language(r["meta_lang"], r["category"], lang)

    done = {
        (r[0], r[1])
        for r in conn.execute(
            "SELECT material_id, page FROM topic_pages WHERE topic_id = ?", (topic_id,)
        )
    }
    score: Counter = Counter()
    info: dict[tuple[int, int], sqlite3.Row] = {}
    via: dict[tuple[int, int], set[str]] = {}

    def add(rank: int, r: sqlite3.Row, how: str) -> None:
        key = (r["material_id"], r["page"])
        if key in done or not useful_page(r["text"]):
            return
        boost = 1.5 if script_letters(r["text"], script) >= 20 else 1.0
        score[key] += (SEMANTIC_WEIGHT if how == "semantic" else 1.0) * boost / (rank + 5)
        info[key] = r
        via.setdefault(key, set()).add(how)

    for q in queries:
        for rank, r in enumerate([r for r in search_hits(conn, lang, q, corpus=corpus) if heard(q, r)]):
            add(rank, r, "exact")

    if not corpus and vectors.available(conn, lang):
        request = conn.execute("SELECT request FROM topics WHERE id = ?", (topic_id,)).fetchone()
        asked = list({q.casefold(): q for q in [*queries, (request[0] if request else "") or ""] if q.strip()}.values())
        for q in asked:
            for rank, h in enumerate(vectors.find(conn, lang, q, limit=SEMANTIC_DEPTH)):
                r = conn.execute(
                    """SELECT p.material_id, p.page, p.text, m.script_coverage, m.meta_lang, m.category FROM pages p
                       JOIN materials m ON m.id = p.material_id
                       WHERE p.material_id = ? AND p.page = ? AND m.duplicate_of IS NULL AND p.text IS NOT NULL""",
                    (h["material_id"], h["page"]),
                ).fetchone()
                if r and heard(q, r):
                    add(rank, r, "semantic")

    # primeiro a variedade (até PER_BOOK por livro); se faltar página — língua nova com uma
    # gramática só —, completa com as melhores restantes, de qualquer livro
    ranked = [key for key, _ in score.most_common()]
    chosen: list[tuple[int, int]] = []
    per_book: Counter = Counter()
    for key in ranked:
        if len(chosen) >= limit:
            break
        if per_book[key[0]] < PER_BOOK:
            chosen.append(key)
            per_book[key[0]] += 1
    for key in ranked:
        if len(chosen) >= limit:
            break
        if key not in chosen:
            chosen.append(key)

    picked: list[PageRef] = []
    for key in chosen:
        r = info[key]
        garbled = (
            script in SCRIPT_RANGES
            and r["script_coverage"] is not None
            and r["script_coverage"] < GARBLED_BOOK
        )
        found = via[key]
        picked.append(PageRef(key[0], key[1], needs_ocr=garbled, via="both" if len(found) > 1 else next(iter(found))))
    return picked


# ---------------------------------------------------------------- 4. exemplos verificados


def _clean_form(value, script: str) -> str:
    text = " ".join(str(value or "").replace("ـ", "").split()).strip(_EDGE)  # sem tatwil
    if script in SCRIPT_RANGES and script_letters(text, script) and _LATIN.search(text):
        # "كِتَاب (kitāb)" → só a forma na escrita da língua
        text = " ".join(_LATIN.sub(" ", text).split()).strip(_EDGE)
    return text


def unit_key(text: str, translit: str | None) -> str:
    return search_form(text).casefold() or translit_fold(translit or "")


def _find_all(hay: str, needle: str) -> list[int]:
    out, i = [], hay.find(needle)
    while i != -1 and len(out) < 50:
        out.append(i)
        i = hay.find(needle, i + 1)
    return out


def _spots(
    text: str, translit: str, page_sf: str, page_tf: str, non_latin: bool
) -> tuple[str | None, dict[str, list[int]]]:
    """Onde a forma aparece na página: (evidência, {espaço: posições}).

    Espaços: "sf" = texto na escrita da língua sem vogais; "tf" = transliteração normalizada.
    """
    evidence, spots = None, {}
    if text:
        if non_latin:
            k, space = search_form(text).casefold(), "sf"
            hits = _find_all(page_sf, k) if len(k.replace(" ", "")) >= 2 else []
        else:
            k, space = translit_fold(text), "tf"
            hits = _find_all(page_tf, k) if len(k) >= 2 else []
        if hits:
            evidence, spots[space] = "text", hits
    if translit:
        k = translit_fold(translit)
        hits = _find_all(page_tf, k) if len(k) >= 3 else []
        if hits:
            evidence = evidence or "translit"
            spots.setdefault("tf", []).extend(hits)
    return evidence, spots


NEAR = 300  # forma e forma relacionada devem aparecer juntas na página (em caracteres)
# uma raiz escrita com hífens ("d-n-w", "ʼ-r-ḍ", "ك-ت-ب") não é uma forma: não serve de forma relacionada
_ROOT = re.compile(r"\S{1,2}(?:[-‐–]\S{1,2}){1,4}")


def _near(a: dict[str, list[int]], b: dict[str, list[int]]) -> bool:
    return any(
        abs(i - j) <= NEAR for space in a.keys() & b.keys() for i in a[space] for j in b[space]
    )


def _form_pair(raw: dict, script: str) -> tuple[str, str]:
    text, translit = _clean_form(raw.get("text"), script), _clean_form(raw.get("translit"), "Latn")
    if script in SCRIPT_RANGES and text and not script_letters(text, script):
        translit, text = translit or text, ""  # o modelo pôs a transliteração em text
    return text, translit


def _page_translit(translit: str, page_tf: str) -> str:
    """A transliteração só fica se está na página (o modelo erra as que inventa), sem ruído do PDF."""
    k = translit_fold(translit) if translit else ""
    return repair_translit(translit) if len(k) >= 3 and k in page_tf else ""


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.casefold()) if len(w) >= 4}


def _squash(value) -> str:
    return " ".join(str(value or "").split())


def ground_units(
    raw_units: list,
    page_text: str,
    script: str,
    feature_keys: set[str],
    topic_title: str = "",
) -> list[dict]:
    """Mantém só as unidades encontradas no texto da página; anota o que foi achado.

    A forma relacionada só fica se aparece perto da forma principal na página. Se o modelo
    inverteu o par (singular como exemplo de "plural fracto"), a ordem é desfeita: a forma
    cujo rótulo corresponde ao tema passa a ser a principal.
    """
    non_latin = script in SCRIPT_RANGES
    page_sf = search_form(page_text).casefold()
    page_tf = translit_fold(page_text)
    topic_words = _words(topic_title)
    direct, swapped = [], []
    for raw in raw_units[:MAX_UNITS_PER_PAGE]:
        if not isinstance(raw, dict):
            continue
        text, translit = _form_pair(raw, script)
        label = _squash(raw.get("label"))
        evidence, spots = _spots(text, translit, page_sf, page_tf, non_latin)
        if not evidence:
            continue
        rel = raw.get("related") if isinstance(raw.get("related"), dict) else {}
        rtext, rtranslit = _form_pair(rel, script)
        rlabel = _squash(rel.get("label"))
        related, inverted = None, False
        if any(_ROOT.fullmatch(f) for f in (rtext, rtranslit) if f):
            rtext = rtranslit = ""
        if (rtext or rtranslit) and unit_key(rtext, rtranslit) != unit_key(text, translit):
            rev, rspots = _spots(rtext, rtranslit, page_sf, page_tf, non_latin)
            if rev and _near(spots, rspots):
                related = {"label": rlabel, "text": rtext or rtranslit, "translit": rtranslit}
                if topic_words and _words(rlabel) & topic_words and not _words(label) & topic_words:
                    inverted = True
                    related = {"label": label, "text": text or translit, "translit": translit}
                    text, translit, label, evidence = rtext, rtranslit, rlabel, rev
        if related:
            related["translit"] = _page_translit(related["translit"], page_tf)
            if related["text"] and not script_letters(related["text"], script) and non_latin:
                related["text"] = related["translit"] or related["text"]
        if not text:
            text = repair_translit(translit)
        translit = _page_translit(translit, page_tf)
        features = {}
        for f in raw.get("features") or []:
            if isinstance(f, dict) and f.get("key") in feature_keys and _squash(f.get("value")):
                features[f["key"]] = _squash(f["value"])
        unit = {
            "text": text or translit,
            "translit": translit,
            "label": label,
            "related": related,
            "gloss": _squash(raw.get("gloss")),
            "translation": _squash(raw.get("translation")).strip("\"'“”"),
            "note": _squash(raw.get("note")),
            "features": features,
            "evidence": evidence,
        }
        (swapped if inverted else direct).append(unit)
    # pares na ordem certa primeiro: se o mesmo exemplo vier invertido, fica a versão direta
    return direct + swapped


def _insert_units(
    conn: sqlite3.Connection, topic_id: int, material_id: int, page: int, units: list[dict], seen: set[str]
) -> int:
    n = 0
    now = _now()
    with conn:
        for u in units:
            key = unit_key(u["text"], u["translit"])
            if not key or key in seen:
                continue
            seen.add(key)
            conn.execute(
                """INSERT INTO units (topic_id, material_id, page, text, translit, label, related,
                     gloss, translation, note, features, evidence, created_at, item_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    topic_id, material_id, page, u["text"], u["translit"] or None,
                    u["label"] or None,
                    json.dumps(u["related"], ensure_ascii=False) if u["related"] else None,
                    u["gloss"] or None, u["translation"] or None, u["note"] or None,
                    json.dumps(u["features"], ensure_ascii=False), u["evidence"], now,
                    ldb_store.item_for(conn, material_id, page, u["text"], u["translit"]),
                ),
            )  # fmt: skip
            n += 1
    return n


def _record_page(
    conn: sqlite3.Connection, topic_id: int, material_id: int, page: int, units: int, error: str | None
) -> None:
    with conn:
        conn.execute(
            """INSERT INTO topic_pages (topic_id, material_id, page, units, error) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (topic_id, material_id, page)
               DO UPDATE SET units = excluded.units, error = excluded.error""",
            (topic_id, material_id, page, units, error),
        )


# ---------------------------------------------------------------- 5. atividade de descoberta


def _validate_discovery(data: dict, units: dict[int, dict]) -> dict | None:
    def ids(step: dict, exclude: set[int] = frozenset()) -> list[int]:
        out = []
        for i in step.get("unit_ids") or []:
            if isinstance(i, int) and i in units and i not in exclude and i not in out:
                out.append(i)
        return out

    def hints(step: dict) -> list[str]:
        return [str(h).strip() for h in (step.get("hints") or []) if str(h).strip()][:2]

    obs, test, syn = data.get("observe") or {}, data.get("test") or {}, data.get("synthesis") or {}
    obs_ids = ids(obs)[:5]
    test_ids = ids(test, set(obs_ids))[:3]
    if len(obs_ids) < 2 or not test_ids or not str(obs.get("instruction", "")).strip():
        return None
    if not str(syn.get("text", "")).strip():
        return None
    return {
        "concept": str(data.get("concept") or "").strip(),
        "steps": [
            {"kind": "observe", "title": tr("Observação"), "instruction": obs["instruction"].strip(),
             "unit_ids": obs_ids, "hints": hints(obs)},
            {"kind": "test", "title": tr("Teste da hipótese"),
             "instruction": str(test.get("instruction") or tr("Sua hipótese prevê estas formas?")).strip(),
             "unit_ids": test_ids, "hints": hints(test)},
            {"kind": "synthesis", "title": tr("Síntese"), "instruction": syn["text"].strip(),
             "unit_ids": ids(syn)[:2] or obs_ids[:1], "hints": []},
        ],  # fmt: skip
    }


def _fallback_discovery(units: list[dict], title: str, summary: str | None) -> dict:
    pool = sorted(units, key=lambda u: (u["related"] is None, not u["gloss"]))
    ids = [u["id"] for u in pool]
    return {
        "concept": title,
        "steps": [
            {"kind": "observe", "title": tr("Observação"),
             "instruction": tr("Compare as formas abaixo. Que regularidades você percebe? Formule uma hipótese."),
             "unit_ids": ids[:4], "hints": []},
            {"kind": "test", "title": tr("Teste da hipótese"),
             "instruction": tr("Sua hipótese dá conta destes exemplos?"), "unit_ids": ids[4:6], "hints": []},
            {"kind": "synthesis", "title": tr("Síntese"),
             "instruction": summary or tr("Compare sua hipótese com as notas de cada exemplo no tema."),
             "unit_ids": ids[:1], "hints": []},
        ],  # fmt: skip
    }


def build_discovery(conn: sqlite3.Connection, topic_id: int, llm: JsonFn, model_label: str | None = None) -> dict:
    t = conn.execute("SELECT lang, title, summary FROM topics WHERE id = ?", (topic_id,)).fetchone()
    units = [u for u in list_units(conn, topic_id) if u["gloss"] or u["translation"]]
    paired = [u for u in units if u["related"]]
    # com pares suficientes (singular → plural), a descoberta usa só eles: o contraste é o dado
    units = (paired if len(paired) >= 6 else units)[:30]
    by_id = {u["id"]: u for u in units}
    # trechos das páginas com mais exemplos à vista: a síntese se apoia no que os livros dizem (e
    # não numa página cujos exemplos a conferência pôs de lado)
    excerpts = [
        (r["title"], r["page"], r["text"][:EXCERPT_CHARS])
        for r in conn.execute(
            """SELECT title, page, text FROM (
                 SELECT m.title, tp.page, p.text,
                        (SELECT COUNT(*) FROM units u WHERE u.topic_id = tp.topic_id AND u.material_id = tp.material_id
                           AND u.page = tp.page AND u.hidden = 0) AS n
                 FROM topic_pages tp
                 JOIN pages p ON p.material_id = tp.material_id AND p.page = tp.page
                 JOIN materials m ON m.id = tp.material_id
                 WHERE tp.topic_id = ?)
               WHERE n > 0 ORDER BY n DESC LIMIT 2""",
            (topic_id,),
        )
    ]
    content = None
    try:
        data = llm(
            prompts.DISCOVERY_SYSTEM,
            prompts.discovery_user(prompt_name(t["lang"]), t["title"], units, excerpts),
            prompts.DISCOVERY_SCHEMA,
        )
        content = _validate_discovery(data, by_id)
    except ProviderError:
        content = None
    if content is None:
        content, model_label = _fallback_discovery(units, t["title"], t["summary"]), None
    with conn:
        conn.execute("DELETE FROM activities WHERE topic_id = ? AND kind = 'discovery'", (topic_id,))
        conn.execute(
            "INSERT INTO activities (topic_id, kind, content, model, created_at) "
            "VALUES (?, 'discovery', ?, ?, ?)",
            (topic_id, json.dumps(content, ensure_ascii=False), model_label, _now()),
        )
    return content


# ---------------------------------------------------------------- construção completa


def build_topic(
    conn: sqlite3.Connection,
    topic_id: int,
    *,
    llm: JsonFn,
    model_label: str,
    ocr: OcrFn | None = None,
    progress: Progress | None = None,
    max_pages: int = 10,
    extra_queries: list[str] | tuple = (),
) -> dict:
    """Constrói o tema (ou busca mais exemplos, se ele já existe). Devolve contagens."""
    progress = progress or (lambda *_: None)
    row = conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not row:
        raise TopicError(tr("Tema {id} não existe", id=topic_id))
    support.adopt(conn, topic_id)
    _set_status(conn, topic_id, "building", error=None, model=model_label)
    try:
        if not json.loads(row["queries"]):
            progress("plan", 0, 1)
            plan_topic(conn, topic_id, llm, extra_queries)
            progress("plan", 1, 1)
        t = _topic(conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,)).fetchone())
        lang = language(t["lang"])

        pages = select_pages(conn, topic_id, t["lang"], t["queries"], max_pages)
        if not pages:
            if list_units(conn, topic_id):
                _set_status(conn, topic_id, "ready")
                return {"pages": 0, "units": 0, "ocr": 0, "errors": 0}
            raise TopicError(
                tr("Nenhuma página dos livros extraídos menciona o tema (busquei: {queries}).", queries=", ".join(t["queries"]))
            )

        to_ocr = [p for p in pages if p.needs_ocr] if ocr else []
        for i, p in enumerate(to_ocr):
            progress("ocr", i, len(to_ocr))
            try:
                ocr(p.material_id, p.page)
            except (ProviderError, IndexError):
                pass  # segue com o texto do PDF
        if to_ocr:
            progress("ocr", len(to_ocr), len(to_ocr))

        seen = {unit_key(u["text"], u["translit"]) for u in list_units(conn, topic_id, include_hidden=True)}
        feature_keys = {f["key"] for f in t["features"]}
        script_note = f"escrita {lang['script']}, {'da direita para a esquerda' if lang['dir'] == 'rtl' else 'da esquerda para a direita'}"
        def extract(refs: list[PageRef], stage: str) -> tuple[int, int]:
            """Os exemplos das páginas, conferidos no texto de cada uma: (achados, falhas)."""
            added = errors = 0
            for i, p in enumerate(refs):
                progress(stage, i, len(refs))
                page = conn.execute(
                    """SELECT p.text, m.title FROM pages p JOIN materials m ON m.id = p.material_id
                       WHERE p.material_id = ? AND p.page = ?""",
                    (p.material_id, p.page),
                ).fetchone()
                try:
                    data = llm(
                        prompts.EXTRACT_SYSTEM,
                        prompts.extract_user(
                            language=prompt_name(lang["code"]), script_note=script_note, topic_title=t["title"],
                            topic_summary=t["summary"] or "", features=t["features"], book=page["title"],
                            page=p.page, text=page["text"][:MAX_PAGE_CHARS], max_units=MAX_UNITS_PER_PAGE,
                        ),  # fmt: skip
                        prompts.EXTRACT_SCHEMA,
                    )
                    kept = ground_units(
                        data.get("units") or [], page["text"], lang["script"], feature_keys, t["title"]
                    )
                    kept, _ = metalang.filter_units(conn, t["lang"], kept)  # "likes" numa gramática de alemão
                    n = _insert_units(conn, topic_id, p.material_id, p.page, kept, seen)
                    _record_page(conn, topic_id, p.material_id, p.page, n, None)
                    added += n
                except ProviderError as e:
                    errors += 1
                    _record_page(conn, topic_id, p.material_id, p.page, 0, str(e)[:300])
            progress(stage, len(refs), len(refs))
            return added, errors

        added, errors = extract(pages, "units")
        if errors == len(pages):
            raise TopicError(tr("O modelo falhou em todas as páginas consultadas; veja Configurações."))

        # uso: as formas achadas nas explicações, buscadas nas frases do Language-DB-V1 (Tatoeba,
        # treebanks), que trazem os exemplos em frases inteiras, com tradução
        # (numa língua de escrita própria, só as formas nela: uma transliteração não está nas frases)
        forms = [
            f for f in {u["text"] for u in list_units(conn, topic_id)}
            if lang["script"] not in SCRIPT_RANGES or script_letters(f, lang["script"])
        ]
        forms = sorted(forms, key=len, reverse=True)[:CORPUS_FORMS]
        queries = corpus_queries(forms)
        corpus = select_pages(conn, topic_id, t["lang"], queries, CORPUS_PAGES, corpus=True) if queries else []
        if corpus:
            n, _ = extract(corpus, "corpus")
            added += n

        # pertinência: os exemplos de fenômenos vizinhos saem antes de a investigação ser montada
        progress("check", 0, 1)
        if t["scope"] is None:
            relevance.plan_scope(conn, topic_id, llm)  # tema montado antes da conferência
        checked = relevance.check_units(conn, topic_id)
        progress("check", 1, 1)

        visible = list_units(conn, topic_id)
        if len(visible) >= 4:
            progress("activity", 0, 1)
            build_discovery(conn, topic_id, llm, model_label)
            progress("activity", 1, 1)
        if not visible:
            raise TopicError(tr("Nenhum exemplo do tema foi encontrado nas páginas consultadas."))
        _set_status(conn, topic_id, "ready")
        return {
            "pages": len(pages), "units": added, "ocr": len(to_ocr), "errors": errors,
            "doubted": checked["doubted"], "via": dict(Counter(p.via for p in pages)),
            **({"corpus": len(corpus)} if corpus else {}),
        }  # fmt: skip
    except (ProviderError, TopicError) as e:
        # um tema que já tem exemplos continua utilizável; o erro fica registrado
        status = "ready" if list_units(conn, topic_id) else "error"
        _set_status(conn, topic_id, status, error=str(e))
        raise


def run_build(
    conn: sqlite3.Connection,
    topic_id: int,
    settings,
    *,
    llm=None,
    progress: Progress | None = None,
    max_pages: int = 10,
    extra_queries: list[str] | tuple = (),
) -> dict:
    """Constrói o tema com o provedor de IA configurado e o OCR local (API e linha de comando)."""
    from ..ai.providers import JsonModel
    from ..content import ocr as ocr_mod
    from ..content.search import primary_path

    model = llm or JsonModel(conn, settings)

    def ocr(material_id: int, page: int) -> None:
        path = primary_path(conn, settings.library_root, material_id)
        if path and path.is_file():
            ocr_mod.ocr_page(
                conn, path, material_id, page, ollama_url=settings.ollama_url, model=settings.ocr_model
            )

    try:
        return build_topic(
            conn, topic_id, llm=model, model_label=getattr(model, "label", "?"), ocr=ocr,
            progress=progress, max_pages=max_pages, extra_queries=extra_queries,
        )  # fmt: skip
    finally:
        if llm is None:
            model.close()
