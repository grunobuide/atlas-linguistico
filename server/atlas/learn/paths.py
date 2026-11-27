"""Percursos: seguir as lições de um livro de curso (aprendizagem progressiva).

Há dois tipos de percurso (paths.kind): "course", deste módulo, e "topic", a sequência de temas
montada a partir de um tema explorado (learn/topic_paths.py). get_path, list_paths, delete_path
e touch servem aos dois.

Um percurso é um livro da biblioteca cujas páginas se dividem em lições (pelo sumário ou pelos
cabeçalhos "Lesson 3", "Unit 3"; ver content/audio.py, que liga as mesmas lições às faixas). Cada
lição, quando preparada, vira um tema do tipo "lesson": o vocabulário dela são os exemplos (com
livro e página, praticados e revisados como os de qualquer tema) e a atividade é a leitura dos
textos da lição (learn/lessons.py). A lição conta como lida quando uma sessão de leitura dela é
encerrada; o percurso sugere a primeira lição ainda não lida.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone

from ..catalog.queries import _lang_info
from ..content.audio import _LESSON_WORDS, page_lessons
from . import memory, support
from .topics import language
from ..i18n import tr

CATEGORIES = ("curso", "leitura", "escrita")  # livros que se seguem lição por lição
MIN_LESSONS = 3
MIN_SPAN = 3  # páginas por lição (mediana): menos que isso é a chave de respostas, não o livro
_TITLE = re.compile(rf"(?i)^\s*(?:(?:{_LESSON_WORDS})\s*)?0*(\d{{1,3}})\s*[.:)–-]?\s+(\S.*)$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- lições de um livro

def lesson_map(conn: sqlite3.Connection, material_id: int) -> dict[int, list[int]]:
    """Lição → páginas, em ordem."""
    by: dict[int, list[int]] = defaultdict(list)
    for page, n in page_lessons(conn, material_id).items():
        by[n].append(page)
    return {n: sorted(ps) for n, ps in sorted(by.items())}


def _typical_span(lm: dict[int, list[int]]) -> int:
    spans = sorted(len(ps) for ps in lm.values())
    return spans[len(spans) // 2] if spans else 0


def followable(lm: dict[int, list[int]]) -> bool:
    return len(lm) >= MIN_LESSONS and _typical_span(lm) >= MIN_SPAN


def section_titles(conn: sqlite3.Connection, material_id: int, lm: dict[int, list[int]]) -> dict[int, str]:
    """Títulos das lições pelo sumário do PDF ("1 Pamela og Håkon" → "Pamela og Håkon")."""
    rows = conn.execute(
        "SELECT title, page_start FROM sections WHERE material_id = ? AND page_start IS NOT NULL "
        "ORDER BY page_start, ord",
        (material_id,),
    ).fetchall()
    out = {}
    for n, pages in lm.items():
        for r in rows:
            if not pages[0] - 1 <= r["page_start"] <= pages[-1]:
                continue
            m = _TITLE.match(r["title"])
            if m and int(m.group(1)) == n and re.search(r"[^\W\d_]", m.group(2)):
                out[n] = " ".join(m.group(2).split())[:80]
                break
    return out


def candidates(conn: sqlite3.Connection, lang: str) -> list[dict]:
    """Livros da língua que dá para seguir lição por lição: os de curso primeiro, e os que têm
    faixas ligadas às lições antes dos outros."""
    rows = conn.execute(
        f"""SELECT id, title, category, pages FROM materials
            WHERE lang = ? AND duplicate_of IS NULL AND text_pages > 0
              AND category IN ({",".join("?" * len(CATEGORIES))})""",
        (lang, *CATEGORIES),
    ).fetchall()
    paths = dict(
        conn.execute("SELECT material_id, id FROM paths WHERE lang = ? AND material_id IS NOT NULL", (lang,)).fetchall()
    )
    out = []
    for r in rows:
        lm = lesson_map(conn, r["id"])
        if not followable(lm):
            continue
        tracks = conn.execute(
            "SELECT COUNT(*) FROM tracks WHERE material_id = ? AND lesson IS NOT NULL", (r["id"],)
        ).fetchone()[0]
        out.append(
            {"material_id": r["id"], "title": r["title"], "category": r["category"], "pages": r["pages"],
             "lessons": len(lm), "tracks": tracks, "path_id": paths.get(r["id"])}
        )  # fmt: skip
    out.sort(key=lambda c: (c["category"] != "curso", not c["tracks"], c["title"].casefold()))
    return out


# ---------------------------------------------------------------- percursos

def create_path(conn: sqlite3.Connection, material_id: int) -> int:
    """Cria o percurso do livro (ou devolve o que já existe)."""
    m = conn.execute("SELECT id, lang, title FROM materials WHERE id = ?", (material_id,)).fetchone()
    if not m:
        raise LookupError(tr("Material não encontrado"))
    if row := conn.execute("SELECT id FROM paths WHERE material_id = ?", (material_id,)).fetchone():
        return row["id"]
    if not m["lang"]:
        raise ValueError(tr("O livro não tem língua-alvo no catálogo."))
    if not followable(lesson_map(conn, material_id)):
        raise ValueError(tr("Não encontrei as lições deste livro (pelo sumário ou pelos cabeçalhos)."))
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO paths (lang, material_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (m["lang"], material_id, m["title"], now, now),
        )
    return cur.lastrowid


def delete_path(conn: sqlite3.Connection, path_id: int) -> bool:
    """Apaga o percurso e as lições preparadas (com as respostas e a memória delas); os temas de um
    percurso de tema continuam existindo."""
    with conn:
        conn.execute("DELETE FROM topics WHERE path_id = ?", (path_id,))
        return conn.execute("DELETE FROM paths WHERE id = ?", (path_id,)).rowcount > 0


def lesson_topic_ids(conn: sqlite3.Connection, path_id: int) -> list[int]:
    return [r[0] for r in conn.execute("SELECT id FROM topics WHERE path_id = ?", (path_id,))]


def _path_row(conn: sqlite3.Connection, path_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT p.*, m.title AS book, m.category FROM paths p LEFT JOIN materials m ON m.id = p.material_id "
        "WHERE p.id = ?",
        (path_id,),
    ).fetchone()
    if not row:
        raise LookupError(tr("Percurso não encontrado"))
    return row


def _course_row(conn: sqlite3.Connection, path_id: int) -> sqlite3.Row:
    p = _path_row(conn, path_id)
    if p["kind"] != "course":
        raise LookupError(tr("Este percurso segue temas, não as lições de um livro"))
    return p


def lesson_title(n: int, title: str | None) -> str:
    """O nome do tema da lição (guardado na língua da interface de quando é criado)."""
    return tr("Lição {n} · {title}", n=n, title=title) if title else tr("Lição {n}", n=n)


def lesson_topic(conn: sqlite3.Connection, path_id: int, lesson: int, *, create: bool = False) -> int | None:
    """O tema da lição (criado, ainda sem conteúdo, com `create`)."""
    p = _course_row(conn, path_id)
    lm = lesson_map(conn, p["material_id"])
    if lesson not in lm:
        raise LookupError(tr("Lição não encontrada"))
    row = conn.execute("SELECT id FROM topics WHERE path_id = ? AND lesson = ?", (path_id, lesson)).fetchone()
    if row or not create:
        return row["id"] if row else None
    title = section_titles(conn, p["material_id"], {lesson: lm[lesson]}).get(lesson)
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO topics (lang, request, title, status, kind, path_id, lesson, created_at, updated_at) "
            "VALUES (?, ?, ?, 'new', 'lesson', ?, ?, ?, ?)",
            (p["lang"], tr("Lição {n} de {book}", n=lesson, book=p["book"]), lesson_title(lesson, title), path_id, lesson, now, now),
        )
    return cur.lastrowid


def lesson_pages(conn: sqlite3.Connection, topic_id: int) -> dict:
    """De onde vem a lição: livro, número e páginas."""
    r = conn.execute(
        "SELECT t.lesson, t.path_id, p.material_id, m.title AS book, m.script_coverage "
        "FROM topics t JOIN paths p ON p.id = t.path_id JOIN materials m ON m.id = p.material_id "
        "WHERE t.id = ?",
        (topic_id,),
    ).fetchone()
    if not r:
        raise LookupError(tr("Lição não encontrada"))
    pages = lesson_map(conn, r["material_id"]).get(r["lesson"], [])
    return dict(r) | {"pages": pages}


def lesson_tracks(conn: sqlite3.Connection, material_id: int, lesson: int) -> list[dict]:
    """As faixas do curso ligadas à lição (pelo nome do arquivo)."""
    return [
        {"id": r["id"], "title": r["title"], "disc": r["disc"], "num": r["num"]}
        for r in conn.execute(
            "SELECT id, title, disc, num FROM tracks WHERE material_id = ? AND lesson = ? ORDER BY ord",
            (material_id, lesson),
        )
    ]


def get_path(conn: sqlite3.Connection, path_id: int) -> dict | None:
    from .. import jobs  # importação tardia: jobs registra tarefas que usam os módulos de learn
    from .sessions import brief

    try:
        p = _path_row(conn, path_id)
    except LookupError:
        return None
    if p["kind"] == "topic":
        from . import topic_paths

        return topic_paths.get(conn, path_id)
    lm = lesson_map(conn, p["material_id"])
    titles = section_titles(conn, p["material_id"], lm)
    topics = {
        r["lesson"]: r
        for r in conn.execute(
            """SELECT t.id, t.lesson, t.title, t.status, t.error,
                      (SELECT COUNT(*) FROM units u WHERE u.topic_id = t.id AND u.hidden = 0) AS units,
                      EXISTS (SELECT 1 FROM activities a WHERE a.topic_id = t.id AND a.kind = 'reading') AS reading
               FROM topics t WHERE t.path_id = ?""",
            (path_id,),
        )
    }
    read = dict(
        conn.execute(
            """SELECT t.lesson, COUNT(*) FROM sessions s JOIN topics t ON t.id = s.topic_id
               WHERE t.path_id = ? AND s.mode = 'reading' AND s.status IN ('closing', 'closed')
               GROUP BY t.lesson""",
            (path_id,),
        ).fetchall()
    )
    active = {
        r["lesson"]: brief(r)
        for r in conn.execute(
            "SELECT s.*, t.lesson FROM sessions s JOIN topics t ON t.id = s.topic_id "
            "WHERE t.path_id = ? AND s.status = 'active'",
            (path_id,),
        )
    }
    tracks = dict(
        conn.execute(
            "SELECT lesson, COUNT(*) FROM tracks WHERE material_id = ? AND lesson IS NOT NULL GROUP BY lesson",
            (p["material_id"],),
        ).fetchall()
    )
    # os pontos de cada lição (gramática, usos, pronúncia), com o tema de exploração do ponto
    points: dict[int, list[dict]] = {}
    strings: dict[int, dict | None] = {}  # o dicionário da língua de apoio de cada lição
    for r in conn.execute(
        """SELECT t.lesson, t.id AS lesson_topic, p.n, p.kind, p.title, p.point_topic_id,
                  (SELECT COUNT(*) FROM sessions s WHERE s.topic_id = p.point_topic_id AND s.mode = 'discovery'
                     AND s.status IN ('closing', 'closed')) AS investigated
           FROM lesson_points p JOIN topics t ON t.id = p.topic_id
           WHERE t.path_id = ? ORDER BY t.lesson, p.n""",
        (path_id,),
    ):
        if r["lesson_topic"] not in strings:
            strings[r["lesson_topic"]] = support.topic_strings(conn, r["lesson_topic"])
        points.setdefault(r["lesson"], []).append(
            {"n": r["n"], "kind": r["kind"], "title": support.localize_text(strings[r["lesson_topic"]], r["title"]),
             "topic_id": r["point_topic_id"],
             "investigated": r["investigated"]}
        )  # fmt: skip
    lessons = []
    for n, pages in lm.items():
        t = topics.get(n)
        job = jobs.latest(conn, "lesson", topic_id=t["id"]) if t else None
        mem = memory.topic_memory(conn, t["id"]) if t and t["status"] == "ready" else None
        lessons.append(
            {
                "n": n,
                "title": support.title(conn, t["id"], t["title"]) if t else lesson_title(n, titles.get(n)),
                "pages": [pages[0], pages[-1]],
                "tracks": tracks.get(n, 0),
                "topic_id": t["id"] if t else None,
                "status": t["status"] if t else None,  # None = ainda não preparada
                "error": t["error"] if t else None,
                "units": t["units"] if t else 0,
                "reading": bool(t["reading"]) if t else False,
                "read": read.get(n, 0),
                "session": active.get(n),
                "state": mem["state"] if mem else None,
                "due": mem["due"] if mem else 0,
                "points": points.get(n, []),
                "job": job if job and job["running"] else None,
            }
        )
    current = next((x for x in lessons if x["session"]), None) or next((x for x in lessons if not x["read"]), None)
    return {
        "id": p["id"],
        "kind": "course",
        "status": "ready",
        "lang": p["lang"],
        "language": _lang_info(p["lang"]) | {"dir": language(p["lang"])["dir"]},
        "title": p["title"],
        "material": {"id": p["material_id"], "title": p["book"], "category": p["category"]},
        "lessons": lessons,
        "read": sum(1 for x in lessons if x["read"]),
        "current": current["n"] if current else None,
        "created_at": p["created_at"],
    }


def list_paths(conn: sqlite3.Connection, *, lang: str | None = None) -> list[dict]:
    """Os percursos (os mais recentes primeiro), com a lição (ou o passo) em que cada um está:
    `lessons` conta as lições ou os passos, `read` os lidos ou investigados."""
    sql, params = "SELECT id FROM paths", []
    if lang:
        sql += " WHERE lang = ?"
        params.append(lang)
    out = []
    for r in conn.execute(sql + " ORDER BY updated_at DESC", params).fetchall():
        p = get_path(conn, r["id"])
        items = p["lessons"] if p["kind"] == "course" else p["steps"]
        cur = next((x for x in items if x["n"] == p["current"]), None)
        out.append(
            {k: p[k] for k in ("id", "kind", "status", "lang", "language", "title", "material", "read", "current", "created_at")}
            | {"lessons": len(items), "lesson": cur}
        )
    return out


def touch(conn: sqlite3.Connection, topic_id: int) -> None:
    """O percurso da lição (ou os percursos em que o tema é um passo) sobe na lista: uma leitura
    ou investigação começou."""
    now = _now()
    with conn:
        conn.execute(
            "UPDATE paths SET updated_at = ? WHERE id = (SELECT path_id FROM topics WHERE id = ?)", (now, topic_id)
        )
        conn.execute(
            "UPDATE paths SET updated_at = ? WHERE id IN (SELECT path_id FROM path_steps WHERE topic_id = ?)",
            (now, topic_id),
        )
