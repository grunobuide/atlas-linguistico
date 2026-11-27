"""Do que trata um pedido, pelo significado (Fase 17).

A medição (docs/experiments/busca-semantica.md) mostrou que a semelhança entre frases curtas não
separa fenômenos vizinhos: "pronomes possessivos" fica mais perto de "pronomes pessoais" do que
"V2" de "Verbo em Segunda Posição". As páginas separam: o pedido "plural quebrado" cai nas páginas
dos exemplos do tema "Plural fracto", e "dual" ou "plural sadio" não caem em nenhuma.

Por isso dois textos tratam do mesmo assunto quando a busca semântica de um cai nas páginas do
outro:
- **um tema de exploração:** as páginas dos exemplos conferidos dele;
- **um ponto de lição:** as páginas da seção na lição. As seções de uma lição dividem as mesmas
  páginas, então a página acha a lição, e a semelhança das frases escolhe o ponto.

A página acha, e a semelhança das frases confirma (MIN_COSINE) ou desempata: numa biblioteca pequena,
as páginas de um pedido sem relação caem por acaso nas de um tema (no russo, "modo jussivo" cai em
2 páginas do tema "Aspecto verbal", com as frases distantes). Sem o índice da língua, com o modelo desligado ou
com o Ollama fora, nada é achado, e fica a correspondência pelas palavras (planner.matches,
lesson_points._matching_topic).
"""

from __future__ import annotations

import json
import sqlite3

from ..content import vectors
from .topics import list_topics, useful_page

TOP_PAGES = 20  # as páginas do pedido que contam
SAME_PAGES = 2  # páginas em comum com os exemplos de um tema, para ligar um ponto sem perguntar
MIN_COSINE = 0.6  # semelhança mínima das frases, quando ela confirma
APART_COSINE = 0.7  # sem página em comum, só frases quase iguais mantêm um tema achado pelas palavras


def hits(conn: sqlite3.Connection, lang: str, texts: list[str], *, embed=None) -> dict[tuple[int, int], float]:
    """As TOP_PAGES páginas úteis mais próximas de cada texto (nem curtas, nem índice ou sumário),
    com a nota do melhor trecho."""
    out: dict[tuple[int, int], float] = {}
    for q in dict.fromkeys(t.strip() for t in texts if t and t.strip()):
        n = 0
        for h in vectors.find(conn, lang, q, limit=4 * TOP_PAGES, embed=embed):
            r = conn.execute(
                "SELECT p.text FROM pages p JOIN materials m ON m.id = p.material_id "
                "WHERE p.material_id = ? AND p.page = ? AND m.duplicate_of IS NULL",
                (h["material_id"], h["page"]),
            ).fetchone()
            if not r or not useful_page(r[0]):
                continue
            key = (h["material_id"], h["page"])
            out[key] = max(out.get(key, 0.0), h["score"])
            n += 1
            if n >= TOP_PAGES:
                break
    return out


def _cosines(conn: sqlite3.Connection, texts: list[str], groups: list[list[str]], *, embed=None) -> list[float] | None:
    """Para cada grupo de frases, a maior semelhança com algum dos textos."""
    flat = [t for g in groups for t in g]
    m = vectors.similarity(conn, list(dict.fromkeys(texts)), list(dict.fromkeys(flat)), embed=embed)
    if m is None:
        return None
    col = {t: i for i, t in enumerate(dict.fromkeys(flat))}
    return [float(max(m[:, col[t]].max() for t in g)) if g else 0.0 for g in groups]


def _topic_texts(t: dict) -> list[str]:
    return [x for x in [t["title"], t["request"], *(t["queries"] or [])] if x]


def _compare(conn: sqlite3.Connection, lang: str, texts: list[str], found: dict, *, embed=None) -> list[dict] | None:
    """Cada tema de exploração pronto da língua: as páginas dos exemplos dele entre as achadas
    (`pages`) e a semelhança das frases (`cosine`). None se a semelhança não pôde ser calculada."""
    pages: dict[int, set[tuple[int, int]]] = {}
    for r in conn.execute(
        "SELECT u.topic_id, u.material_id, u.page FROM units u JOIN topics t ON t.id = u.topic_id "
        "WHERE t.lang = ? AND t.kind = 'phenomenon' AND t.status = 'ready' AND u.hidden = 0",
        (lang,),
    ):
        pages.setdefault(r[0], set()).add((r[1], r[2]))
    ts = [t for t in list_topics(conn, lang) if t["id"] in pages]
    if not ts:
        return []
    cos = _cosines(conn, texts, [_topic_texts(t) for t in ts], embed=embed)
    if cos is None:
        return None
    return [
        {"id": t["id"], "title": t["title"], "pages": len(pages[t["id"]] & found.keys()), "cosine": round(c, 3)}
        for t, c in zip(ts, cos)
    ]


def _same(c: dict, strict: bool) -> bool:
    if strict:
        return c["pages"] >= SAME_PAGES and c["cosine"] >= MIN_COSINE
    return c["pages"] >= 1 and c["cosine"] >= MIN_COSINE


def topics(
    conn: sqlite3.Connection, lang: str, texts: list[str], *, found: dict | None = None, strict: bool = False,
    embed=None,
) -> list[dict]:  # fmt: skip
    """Os temas de exploração da língua que tratam do mesmo assunto que os textos, do mais próximo
    ao menos: {"id", "title", "pages" (em comum), "cosine"}. Vale com uma página em comum e as
    frases parecidas; `strict`, para ligar sem perguntar: com SAME_PAGES páginas."""
    if not vectors.available(conn, lang):
        return []
    found = hits(conn, lang, texts, embed=embed) if found is None else found
    if not found:
        return []
    compared = _compare(conn, lang, texts, found, embed=embed) or []
    return sorted((c for c in compared if _same(c, strict)), key=lambda x: (-x["pages"], -x["cosine"]))


def points(conn: sqlite3.Connection, lang: str, texts: list[str], *, found: dict | None = None, embed=None) -> list[dict]:
    """Os pontos de gramática das lições que tratam do assunto: a lição em cujas páginas os textos
    caem e, nela, o ponto mais parecido (MIN_COSINE). {"lesson_id", "n", "title", "point_topic_id",
    "pages", "cosine"}, do mais próximo ao menos."""
    from .lesson_points import SPAN  # importação tardia: lesson_points usa este módulo

    rows = conn.execute(
        """SELECT p.topic_id AS lesson_id, p.n, p.kind, p.title, p.heading, p.page, p.examples, p.point_topic_id,
                  x.material_id
           FROM lesson_points p JOIN topics l ON l.id = p.topic_id JOIN paths x ON x.id = l.path_id
           WHERE l.lang = ? ORDER BY p.topic_id, p.n""",
        (lang,),
    ).fetchall()
    if not rows or not any(r["kind"] == "grammar" for r in rows) or not vectors.available(conn, lang):
        return []
    lessons: dict[int, set[tuple[int, int]]] = {}
    for r in rows:
        region = lessons.setdefault(r["lesson_id"], set())
        region.update((r["material_id"], r["page"] + i) for i in range(SPAN + 1))
        region.update((r["material_id"], e["page"]) for e in json.loads(r["examples"]) if e.get("page"))
    found = hits(conn, lang, texts, embed=embed) if found is None else found
    near = {lid: len(region & found.keys()) for lid, region in lessons.items() if region & found.keys()}
    cands = [r for r in rows if r["lesson_id"] in near and r["kind"] == "grammar"]
    if not cands:
        return []
    cos = _cosines(conn, texts, [[r["title"], r["heading"]] for r in cands], embed=embed)
    if cos is None:
        return []
    best: dict[int, dict] = {}
    for r, c in zip(cands, cos):
        if c >= MIN_COSINE and (r["lesson_id"] not in best or c > best[r["lesson_id"]]["cosine"]):
            best[r["lesson_id"]] = {
                "lesson_id": r["lesson_id"], "n": r["n"], "title": r["title"], "heading": r["heading"],
                "point_topic_id": r["point_topic_id"], "pages": near[r["lesson_id"]], "cosine": round(c, 3),
            }  # fmt: skip
    return sorted(best.values(), key=lambda x: (-x["cosine"], -x["pages"]))


def understand(conn: sqlite3.Connection, lang: str, request: str, *, embed=None) -> dict | None:
    """O pedido da Home numa língua: os temas e os pontos de lição que tratam dele; os temas que
    não tratam dele (`apart`: nenhuma página em comum e as frases não quase iguais), mesmo que uma palavra
    do título coincida; e a nota da página mais próxima (para escolher a língua de um tema novo).
    None sem o índice da língua."""
    if not request.strip() or not vectors.available(conn, lang):
        return None
    found = hits(conn, lang, [request], embed=embed)
    if not found:
        return None
    compared = _compare(conn, lang, [request], found, embed=embed)
    return {
        "topics": sorted((c for c in compared or [] if _same(c, False)), key=lambda x: (-x["pages"], -x["cosine"])),
        "apart": {c["id"] for c in compared or [] if c["pages"] == 0 and c["cosine"] < APART_COSINE},
        "points": points(conn, lang, [request], found=found, embed=embed),
        "score": max(found.values()),
    }
