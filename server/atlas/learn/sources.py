"""Trechos dos livros para o tutor: as páginas do tema que sustentam cada resposta.

Prioridade: (1) as páginas de onde vêm os exemplos em discussão; (2) páginas dos livros do
tema que contêm termos da pergunta ou da resposta do estudante (formas na escrita da língua,
termos técnicos) e, em Perguntar aos livros, as mais próximas da pergunta pelo significado
(busca semântica, se a língua tem índice); (3) as páginas que mais renderam exemplos ao tema.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter

from ..content import vectors
from ..content.search import MIN_TERM
from ..content.text import script_letters, search_form
from .topics import language, list_units

PASSAGE_CHARS = 1600
PER_BOOK = 2
_WORD = re.compile(r"[^\W\d_][^\W\d_'’\-]*", re.UNICODE)
# palavras de pergunta em português que não ajudam a achar páginas
_STOP = set(
    """
    a o as os um uma uns umas de do da dos das em no na nos nas por para com sem sobre entre
    que qual quais quando como onde porque por que porquê se e ou mas nem também ainda já
    é são ser foi era há tem têm ter isso isto esse essa este esta aquele aquela ele ela eles
    elas eu você vocês me te lhe nos meu minha seu sua mais menos muito pouco todo toda todos
    não sim pode podem posso deve devem forma formas palavra palavras exemplo exemplos
    """.split()
)


def _terms(text: str, script: str) -> list[str]:
    """Formas na escrita da língua (qualquer tamanho útil) e termos latinos com 5+ letras."""
    out: list[str] = []
    for w in _WORD.findall(text or ""):
        sf = search_form(w)
        if len(sf) < MIN_TERM or w.casefold() in _STOP:
            continue
        if script_letters(w, script) or len(w) >= 5:
            out.append(sf)
    return list(dict.fromkeys(out))[:8]


def _excerpt(text: str, needles: list[str], chars: int = PASSAGE_CHARS) -> str:
    """Recorte da página em volta da primeira forma encontrada (ou o começo da página)."""
    if len(text) <= chars:
        return text
    folded = text.casefold()
    pos = min((p for p in (folded.find(n.casefold()) for n in needles if n) if p >= 0), default=0)
    start = max(0, pos - chars // 3)
    if start:
        space = text.find(" ", start)
        start = space + 1 if 0 <= space < start + 40 else start
    end = min(len(text), start + chars)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def passages(
    conn: sqlite3.Connection,
    topic_id: int,
    *,
    forms: list[str] = (),
    question: str = "",
    k: int = 3,
    semantic: bool = False,
) -> list[dict]:
    t = conn.execute("SELECT lang FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t:
        return []
    script = language(t["lang"])["script"]
    score: Counter = Counter()

    # 1. de onde vêm os exemplos em discussão
    keys = {search_form(f).casefold() for f in forms if f}
    needles: list[str] = [f for f in forms if f]
    for u in list_units(conn, topic_id, include_hidden=True):
        rel = (u["related"] or {}).get("text") or ""
        src = u["source"]
        if src["material_id"] and keys & {search_form(u["text"]).casefold(), search_form(rel).casefold()}:
            score[(src["material_id"], src["page"])] += 3

    # 2. termos da pergunta nos livros do tema (os que deram exemplos à vista: não os que a
    # conferência pôs de lado inteiros)
    shown = conn.execute(
        "SELECT material_id, page, COUNT(*) AS units FROM units WHERE topic_id = ? AND hidden = 0 "
        "AND material_id IS NOT NULL GROUP BY material_id, page",
        (topic_id,),
    ).fetchall()
    books = sorted({r["material_id"] for r in shown})
    terms = _terms(question, script)
    needles += terms
    if books and terms:
        marks = ",".join("?" * len(books))
        for term in terms:
            try:
                rows = conn.execute(
                    f"""SELECT p.material_id, p.page FROM pages_fts JOIN pages p ON p.id = pages_fts.rowid
                        WHERE pages_fts MATCH ? AND p.material_id IN ({marks})
                        ORDER BY bm25(pages_fts) LIMIT 15""",
                    ['"' + term.replace('"', '""') + '"', *books],
                ).fetchall()
            except sqlite3.OperationalError:
                continue
            for rank, r in enumerate(rows):
                score[(r["material_id"], r["page"])] += 2 / (rank + 3)
    if semantic and books and question:
        # a pergunta em português acha a página em inglês que explica o mesmo ponto
        for rank, h in enumerate(vectors.find(conn, t["lang"], question, limit=10, materials=set(books))):
            score[(h["material_id"], h["page"])] += 2 / (rank + 3)

    # 3. as páginas com mais exemplos à vista
    top = max((r["units"] for r in shown), default=1)
    for r in shown:
        score[(r["material_id"], r["page"])] += 0.5 * r["units"] / top

    out: list[dict] = []
    per_book: Counter = Counter()
    for (material_id, page), _ in score.most_common():
        if per_book[material_id] >= PER_BOOK:
            continue
        r = conn.execute(
            """SELECT p.text, p.label, m.title, m.origin FROM pages p JOIN materials m ON m.id = p.material_id
               WHERE p.material_id = ? AND p.page = ?""",
            (material_id, page),
        ).fetchone()
        if not r or len(r["text"].strip()) < 80:
            continue
        per_book[material_id] += 1
        out.append(
            {
                "material_id": material_id,
                "title": r["title"],
                "origin": r["origin"],
                "page": page,
                "label": r["label"],
                "text": _excerpt(r["text"], needles),
            }
        )
        if len(out) >= k:
            break
    return out


def cite(p: dict) -> str:
    return f"{p['title']}, p. {p['label'] or p['page']}"


def public(ps: list[dict]) -> list[dict]:
    """As fontes como vão para a interface (sem o texto)."""
    return [{k: p.get(k) for k in ("material_id", "title", "origin", "page", "label")} for p in ps]
