"""Percursos a partir de um tema: transformar uma exploração em aprendizagem progressiva.

O estudante explorou um fenômeno (um tema); o percurso põe esse tema numa sequência: o que o
sustenta (passos "base"), o próprio tema e o que se apoia nele (passos "extensao").

- o modelo propõe os passos (título, pedido, por quê e termos de busca), com os capítulos das
  gramáticas da língua como referência do que os livros tratam;
- o código confere cada passo nos livros: os termos precisam achar ao menos MIN_PAGES páginas de
  conteúdo (não índice, sumário ou página curta); passos sem páginas, repetidos ou iguais ao tema
  de origem saem, e um capítulo de gramática correspondente fica como referência ("abrir no livro");
- um passo que corresponde a um tema já explorado na língua aponta para ele;
- os demais viram temas comuns quando o estudante chega neles (montados na fila, com os termos
  conferidos somados aos do plano do tema) e contam como feitos quando a investigação deles é
  encerrada (ou o tema já está demonstrado na memória). Apagar o percurso não apaga os temas.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone

from ..ai.errors import ProviderError
from ..catalog.queries import _lang_info
from . import memory, prompts, relevance, support
from .topics import (
    JsonFn, Progress, clean_queries, create_topic, language, list_topics, list_units, meta_languages,
    prompt_label, search_hits, useful_page,
)  # fmt: skip
from ..i18n import tr, trn

MIN_PAGES = 3  # páginas de conteúdo que os termos de um passo precisam achar nos livros
MIN_STEPS = 3  # contando o tema de origem
MAX_STEPS = 8
MAX_PROPOSED = 12
TRIES = 2  # propostas do modelo, se a primeira não tem passos suficientes conferidos
PROMPT_CHAPTERS = 60
ROLES = ("base", "tema", "extensao")
DONE_STATES = ("demonstrated", "retrieved")


class PathError(Exception):
    """O percurso não pôde ser planejado; a mensagem é mostrada ao usuário."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _role(value) -> str | None:
    v = unicodedata.normalize("NFKD", str(value or "").strip().casefold())
    v = "".join(ch for ch in v if not unicodedata.combining(ch))
    return {"base": "base", "tema": "tema", "extensao": "extensao", "extension": "extensao"}.get(v)


def _same(a: str, b: str) -> bool:
    """O mesmo fenômeno? A maioria das palavras do título mais curto está no outro, e as comuns são
    ao menos metade das do mais longo ("Plural fracto" ≠ "Categorias nominais: solto e fracto")."""
    ta, tb = _stems(a or ""), _stems(b or "")
    if not ta or not tb:
        return False
    common = len(ta & tb)
    return common >= max(1, round(0.6 * min(len(ta), len(tb)))) and common / max(len(ta), len(tb)) >= 0.5


def _row(conn: sqlite3.Connection, path_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM paths WHERE id = ?", (path_id,)).fetchone()
    if not row:
        raise LookupError(tr("Percurso não encontrado"))
    if row["kind"] != "topic":
        raise ValueError(tr("Este percurso segue um livro de curso, não um tema"))
    return row


# ---------------------------------------------------------------- criar


def create(conn: sqlite3.Connection, topic_id: int) -> int:
    """O percurso a partir do tema (criado vazio, à espera do plano), ou o que já existe."""
    t = conn.execute("SELECT id, lang, title, kind, status FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t:
        raise LookupError(tr("Tema não encontrado"))
    if t["kind"] != "phenomenon":
        raise ValueError(tr("Só um tema de exploração vira percurso (as lições já fazem parte de um)."))
    if row := conn.execute("SELECT id FROM paths WHERE topic_id = ?", (topic_id,)).fetchone():
        return row["id"]
    if t["status"] != "ready":
        raise ValueError(tr("Monte o tema antes de fazer um percurso a partir dele."))
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO paths (lang, kind, topic_id, title, status, support_lang, created_at, updated_at) "
            "VALUES (?, 'topic', ?, ?, 'planning', ?, ?, ?)",
            (t["lang"], topic_id, support.title(conn, topic_id, t["title"]), support.support_lang(conn), now, now),
        )
    return cur.lastrowid


def replan(conn: sqlite3.Connection, path_id: int) -> None:
    """Marca o percurso para um plano novo (a tarefa da fila refaz os passos)."""
    p = _row(conn, path_id)
    if not p["topic_id"]:
        raise ValueError(tr("O tema de origem do percurso foi apagado."))
    with conn:
        conn.execute("UPDATE paths SET status = 'planning', error = NULL, updated_at = ? WHERE id = ?", (_now(), path_id))


def _finish(conn: sqlite3.Connection, path_id: int, error: str | None) -> None:
    """Fim do plano com erro: sem passos, o percurso fica em erro; com passos, os antigos valem."""
    has_steps = conn.execute("SELECT 1 FROM path_steps WHERE path_id = ? LIMIT 1", (path_id,)).fetchone()
    with conn:
        conn.execute(
            "UPDATE paths SET status = ?, error = ?, updated_at = ? WHERE id = ?",
            ("ready" if has_steps else "error", error, _now(), path_id),
        )


def abort(conn: sqlite3.Connection, path_id: int, error: str | None) -> None:
    """A tarefa do plano caiu ou foi cancelada."""
    if conn.execute("SELECT 1 FROM paths WHERE id = ? AND status = 'planning'", (path_id,)).fetchone():
        _finish(conn, path_id, error or tr("O plano do percurso foi interrompido."))


# ---------------------------------------------------------------- o que os livros tratam


def _stems(text: str) -> set[str]:
    from .planner import _tokens  # importação tardia: o planejador importa este módulo

    return {w[:-1] if w.endswith("s") and len(w) > 4 else w for w in _tokens(text)}


def grammar_chapters(conn: sqlite3.Connection, lang: str) -> list[dict]:
    """Os capítulos (limpos) das gramáticas da língua com texto, as que se dizem gramáticas primeiro."""
    from .planner import _grammar_books, clean_section

    out, seen = [], set()
    for rank, b in enumerate(_grammar_books(conn, lang)):
        rows = conn.execute(
            "SELECT s.title, s.level, s.page_start, p.label FROM sections s "
            "LEFT JOIN pages p ON p.material_id = s.material_id AND p.page = s.page_start "
            "WHERE s.material_id = ? AND s.page_start IS NOT NULL ORDER BY s.ord",
            (b["id"],),
        ).fetchall()
        for r in rows:
            title = clean_section(r["title"])
            if not title or (b["id"], title.casefold()) in seen:
                continue
            seen.add((b["id"], title.casefold()))
            out.append(
                {"material_id": b["id"], "book": b["title"], "origin": b["origin"], "title": title, "level": r["level"], "rank": rank,
                 "page": r["page_start"], "label": r["label"] or str(r["page_start"]), "stems": _stems(title)}
            )  # fmt: skip
    return out


_PART = re.compile(r"(?i)^(part|teil|del|partie|parte)\b|^title$")


def _prompt_chapters(chapters: list[dict]) -> list[str]:
    """Os capítulos que vão no pedido ao modelo: os de primeiro nível, sem repetir títulos (nem
    o título do livro, as divisões em partes etc.)."""
    out, seen = [], set()
    top = min((c["level"] for c in chapters), default=1)
    for c in chapters:
        key = c["title"].casefold()
        if _PART.match(c["title"]) or key in c["book"].casefold() or c["book"].casefold() in key:
            continue
        if c["level"] <= top + 1 and key not in seen:
            seen.add(c["title"].casefold())
            out.append(c["title"])
        if len(out) >= PROMPT_CHAPTERS:
            break
    return out


_NEGATION = frozenset({"non", "nicht", "ikke", "sans"})


def chapter_for(chapters: list[dict], queries: list[str]) -> dict | None:
    """O capítulo cujo título contém todas as palavras do termo principal do passo (o primeiro; os
    outros costumam ser vizinhos do fenômeno e dariam referências erradas): nas gramáticas de fato
    primeiro, os capítulos (não as subseções) primeiro e, entre eles, o título mais justo. Um
    título negado ("Non-triliteral verbs") não serve para "triliteral verbs"."""
    best, best_key = None, None
    for q in queries[:1]:
        qs = _stems(q)
        if not qs:
            continue
        for c in chapters:
            if not qs <= c["stems"] or (c["stems"] & _NEGATION) - qs:
                continue
            key = (c["rank"], c["level"], -len(qs) / len(c["stems"]))
            if best_key is None or key < best_key:
                best, best_key = c, key
    if not best:
        return None
    return {k: best[k] for k in ("material_id", "book", "origin", "title", "page", "label")}


def book_pages(conn: sqlite3.Connection, lang: str, queries: list[str]) -> tuple[int, int]:
    """Páginas de conteúdo (e livros) em que os termos aparecem. Um termo de uma palavra na escrita
    da língua só conta nos livros que explicam nela (ver `relevance.form_term`)."""
    script = language(lang)["script"]
    keys = {
        (r["material_id"], r["page"])
        for q in queries
        for r in search_hits(conn, lang, q, limit=200)
        if useful_page(r["text"])
        and (not relevance.form_term(q, script) or relevance.explains_in_own_language(r["meta_lang"], r["category"], lang))
    }
    return len(keys), len({m for m, _ in keys})


def _topic_pages(conn: sqlite3.Connection, topic_id: int) -> tuple[int, int]:
    r = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT material_id) FROM topic_pages WHERE topic_id = ?", (topic_id,)
    ).fetchone()
    return r[0], r[1]


# ---------------------------------------------------------------- conferir os passos


def check_steps(
    conn: sqlite3.Connection, lang: str, origin: sqlite3.Row, proposed: list, chapters: list[dict]
) -> tuple[list[dict], list[dict]]:
    """Os passos que ficam (em ordem: base, tema, extensão) e os que saíram, com o motivo."""
    existing = [t for t in list_topics(conn, lang) if t["status"] != "error" and t["id"] != origin["id"]]
    queries = json.loads(origin["queries"] or "[]")
    pages, books = _topic_pages(conn, origin["id"])
    tema = {
        "role": "tema", "title": origin["title"], "request": origin["request"], "why": "", "queries": queries,
        "pages": pages, "books": books, "chapter": chapter_for(chapters, queries), "topic_id": origin["id"],
    }  # fmt: skip
    kept: list[dict] = []
    dropped: list[dict] = []
    has_origin = False
    for raw in (proposed or [])[:MAX_PROPOSED]:
        if not isinstance(raw, dict):
            continue
        title = " ".join(str(raw.get("title") or "").split())[:90]
        request = " ".join(str(raw.get("request") or "").split())[:200] or title
        why = " ".join(str(raw.get("why") or "").split())[:300]
        role = _role(raw.get("role"))
        if not title:
            continue
        if role == "tema" and not has_origin:
            has_origin = True
            kept.append(tema | {"why": why})
            continue
        if _same(title, origin["title"]) or _same(title, origin["request"]):
            dropped.append({"title": title, "reason": "é o próprio tema"})
            continue
        if any(_same(title, k["title"]) for k in kept):
            dropped.append({"title": title, "reason": "repete outro passo"})
            continue
        if role not in ("base", "extensao"):
            role = "extensao" if has_origin else "base"
        step = {"role": role, "title": title, "request": request, "why": why}
        topic = next((t for t in existing if _same(title, t["title"]) or _same(title, t["request"])), None)
        if topic:  # já explorado: o tema existente é o passo
            pages, books = _topic_pages(conn, topic["id"])
            q = topic["queries"]
            kept.append(step | {"queries": q, "pages": pages, "books": books, "chapter": chapter_for(chapters, q), "topic_id": topic["id"]})
            continue
        q = clean_queries(raw.get("queries"), limit=4)
        pages, books = book_pages(conn, lang, q) if q else (0, 0)
        if pages < MIN_PAGES:
            dropped.append({"title": title, "reason": trn("os livros quase não tratam disso ({n} página)", "os livros quase não tratam disso ({n} páginas)", pages)})
            continue
        kept.append(step | {"queries": q, "pages": pages, "books": books, "chapter": chapter_for(chapters, q), "topic_id": None})

    if not has_origin:  # o modelo esqueceu o tema: entra depois das bases
        at = sum(1 for k in kept if k["role"] == "base")
        kept.insert(at, tema)
    kept.sort(key=lambda k: ROLES.index(k["role"]))  # estável: a ordem do modelo dentro de cada papel
    while len(kept) > MAX_STEPS:
        ext = [i for i, k in enumerate(kept) if k["role"] == "extensao"]
        cut = ext[-1] if len(ext) > 2 else next(i for i, k in enumerate(kept) if k["role"] != "tema")
        dropped.append({"title": kept.pop(cut)["title"], "reason": "passos demais"})
    return kept, dropped


def plan(
    conn: sqlite3.Connection, path_id: int, *, llm: JsonFn, model_label: str, progress: Progress | None = None
) -> dict:
    """O modelo propõe os passos; o código confere e grava os que ficam."""
    progress = progress or (lambda *_: None)
    p = _row(conn, path_id)
    origin = conn.execute("SELECT * FROM topics WHERE id = ?", (p["topic_id"],)).fetchone() if p["topic_id"] else None
    if not origin:
        _finish(conn, path_id, tr("O tema de origem do percurso foi apagado."))
        raise PathError(tr("O tema de origem do percurso foi apagado."))
    try:
        label = prompt_label(p["lang"])
        examples = [
            u["text"] + (f" ({u['translit']})" if u.get("translit") else "")
            + (f" '{u['translation']}'" if u.get("translation") else "")
            for u in list_units(conn, origin["id"])[:6]
        ]  # fmt: skip
        chapters = grammar_chapters(conn, p["lang"])
        explored = [t["title"] for t in list_topics(conn, p["lang"]) if t["id"] != origin["id"] and t["status"] == "ready"]
        user = prompts.path_user(
            language=label, meta_languages=meta_languages(conn, p["lang"]), title=origin["title"],
            summary=origin["summary"] or "", examples=examples, chapters=_prompt_chapters(chapters),
            explored=explored[:15],
        )  # fmt: skip
        # uma segunda proposta, com o que não passou na conferência, se a primeira ficou curta
        for attempt in range(TRIES):
            progress("plan", attempt, TRIES)
            data = llm(prompts.PATH_SYSTEM, user, prompts.PATH_SCHEMA)
            progress("check", attempt, TRIES)
            steps, dropped = check_steps(conn, p["lang"], origin, data.get("steps") or [], chapters)
            if len(steps) >= MIN_STEPS:
                break
            user += prompts.path_retry(dropped)
        progress("check", TRIES, TRIES)
        if len(steps) < MIN_STEPS:
            raise PathError(
                tr("Os livros não têm material para um percurso a partir de “{title}”: {kept}, {dropped}.",
                   title=origin["title"],
                   kept=trn("{n} passo conferido", "{n} passos conferidos", len(steps)),
                   dropped=trn("{n} descartado", "{n} descartados", len(dropped)))
            )
        title = " ".join(str(data.get("title") or "").split())[:90] or origin["title"]
        summary = " ".join(str(data.get("summary") or "").split())[:300] or None
        now = _now()
        with conn:
            conn.execute("DELETE FROM path_steps WHERE path_id = ?", (path_id,))
            for n, s in enumerate(steps, 1):
                conn.execute(
                    "INSERT INTO path_steps (path_id, n, role, title, request, why, queries, pages, books, chapter, topic_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (path_id, n, s["role"], s["title"], s["request"], s["why"] or None,
                     json.dumps(s["queries"], ensure_ascii=False), s["pages"], s["books"],
                     json.dumps(s["chapter"], ensure_ascii=False) if s["chapter"] else None, s["topic_id"]),
                )  # fmt: skip
            conn.execute(
                "UPDATE paths SET title = ?, summary = ?, status = 'ready', error = NULL, model = ?, updated_at = ?, "
                "support_lang = ? WHERE id = ?",
                (title, summary, model_label, now, support.support_lang(conn), path_id),
            )
            # feito agora, na língua de apoio atual: as traduções do plano anterior não valem mais
            conn.execute("DELETE FROM support_texts WHERE kind = 'path' AND ref = ?", (str(path_id),))
        return {"steps": len(steps), "dropped": dropped}
    except (ProviderError, PathError) as e:
        _finish(conn, path_id, str(e))
        raise


def run_plan(conn: sqlite3.Connection, path_id: int, settings, *, llm=None, progress: Progress | None = None) -> dict:
    """O plano com o provedor de IA configurado (tarefa da fila)."""
    from ..ai.providers import JsonModel

    model = llm or JsonModel(conn, settings)
    try:
        return plan(conn, path_id, llm=model, model_label=getattr(model, "label", "?"), progress=progress)
    finally:
        if llm is None:
            model.close()


# ---------------------------------------------------------------- seguir


def prepare_step(conn: sqlite3.Connection, path_id: int, n: int, *, before_build=None) -> dict:
    """O tema do passo, criado se ainda não existe. `build`: ele precisa ser montado (na fila),
    com os termos conferidos do passo em `queries`. `before_build()` é chamado antes de criar o
    tema (a API confere ali que há um modelo)."""
    p = _row(conn, path_id)
    s = conn.execute("SELECT * FROM path_steps WHERE path_id = ? AND n = ?", (path_id, n)).fetchone()
    if not s:
        raise LookupError(tr("Passo não encontrado"))
    queries = json.loads(s["queries"])
    t = conn.execute("SELECT id, status FROM topics WHERE id = ?", (s["topic_id"],)).fetchone() if s["topic_id"] else None
    if t:
        build = t["status"] in ("new", "error")
        if build and before_build:
            before_build()
        return {"topic_id": t["id"], "build": build, "queries": queries}
    if before_build:
        before_build()
    tid = create_topic(conn, p["lang"], s["request"])
    with conn:
        conn.execute("UPDATE path_steps SET topic_id = ? WHERE path_id = ? AND n = ?", (tid, path_id, n))
        conn.execute("UPDATE paths SET updated_at = ? WHERE id = ?", (_now(), path_id))
    return {"topic_id": tid, "build": True, "queries": queries}


def next_steps(conn: sqlite3.Connection, topic_id: int) -> list[tuple[int, int]]:
    """(percurso, passo) seguintes ao passo deste tema, ainda sem tema montado."""
    return [
        (r["path_id"], r["n"])
        for r in conn.execute(
            """SELECT nx.path_id, nx.n FROM path_steps s
               JOIN path_steps nx ON nx.path_id = s.path_id AND nx.n = s.n + 1
               LEFT JOIN topics t ON t.id = nx.topic_id
               WHERE s.topic_id = ? AND (nx.topic_id IS NULL OR t.status = 'new')""",
            (topic_id,),
        )
    ]


def get(conn: sqlite3.Connection, path_id: int) -> dict:
    from .. import jobs  # importação tardia: jobs registra tarefas que usam os módulos de learn
    from .sessions import brief

    p = _row(conn, path_id)
    rows = conn.execute(
        """SELECT s.*, t.title AS topic_title, t.status, t.error,
                  (SELECT COUNT(*) FROM units u WHERE u.topic_id = t.id AND u.hidden = 0) AS units,
                  EXISTS (SELECT 1 FROM activities a WHERE a.topic_id = t.id AND a.kind = 'discovery') AS discovery,
                  (SELECT COUNT(*) FROM sessions x WHERE x.topic_id = t.id AND x.mode = 'discovery'
                     AND x.status IN ('closing', 'closed')) AS investigated
           FROM path_steps s LEFT JOIN topics t ON t.id = s.topic_id
           WHERE s.path_id = ? ORDER BY s.n""",
        (path_id,),
    ).fetchall()
    ids = [r["topic_id"] for r in rows if r["topic_id"]]
    active = {
        r["topic_id"]: brief(r)
        for r in conn.execute(
            f"SELECT * FROM sessions WHERE status = 'active' AND topic_id IN ({','.join('?' * len(ids))})", ids
        )
    } if ids else {}  # fmt: skip
    steps = []
    for r in rows:
        tid = r["topic_id"] if r["status"] else None
        job = jobs.latest(conn, "topic", topic_id=tid) if tid else None
        mem = memory.topic_memory(conn, tid) if tid and r["status"] == "ready" else None
        state = mem["state"] if mem else None
        steps.append(
            {
                "n": r["n"],
                "role": r["role"],
                "title": r["title"],
                "request": r["request"],
                "why": r["why"],
                "queries": json.loads(r["queries"]),
                "pages": r["pages"],
                "books": r["books"],
                "chapter": json.loads(r["chapter"]) if r["chapter"] else None,
                "origin": bool(tid) and tid == p["topic_id"],
                "topic_id": tid,
                "topic_title": support.title(conn, tid, r["topic_title"]),
                "status": r["status"],  # None = tema ainda não montado
                "error": r["error"],
                "units": r["units"] or 0,
                "discovery": bool(r["discovery"]),
                "investigated": r["investigated"] or 0,
                "session": active.get(tid),
                "state": state,
                "due": mem["due"] if mem else 0,
                "done": bool(r["investigated"]) or state in DONE_STATES,
                "job": job if job and job["running"] else None,
            }
        )
    current = next((x for x in steps if x["session"]), None) or next((x for x in steps if not x["done"]), None)
    plan_job = jobs.latest(conn, "path", topic_id=p["topic_id"]) if p["topic_id"] else None
    origin = conn.execute("SELECT id, title FROM topics WHERE id = ?", (p["topic_id"],)).fetchone() if p["topic_id"] else None
    return support.localize_path(support.path_strings(conn, path_id), {
        "id": p["id"],
        "kind": "topic",
        "lang": p["lang"],
        "language": _lang_info(p["lang"]) | {"dir": language(p["lang"])["dir"]},
        "title": p["title"],
        "summary": p["summary"],
        "status": p["status"],
        "error": p["error"],
        "model": p["model"],
        "origin": dict(origin) | {"title": support.title(conn, origin["id"], origin["title"])} if origin else None,
        "job": plan_job if plan_job and plan_job["running"] else None,
        "material": None,
        "steps": steps,
        "read": sum(1 for x in steps if x["done"]),
        "current": current["n"] if current else None,
        "created_at": p["created_at"],
    })
