"""Pontos da lição: o que uma lição de curso explica além dos textos (gramática, usos, pronúncia).

O modelo propõe e o código confere:
- o título da seção precisa estar numa linha das páginas da lição (o título do livro, não um nome
  inventado). A lista de conteúdos do começo da lição repete os títulos: entre as ocorrências,
  vale a que tem mais exemplos nas páginas seguintes;
- cada exemplo precisa estar nas páginas da seção (a do título e as SPAN seguintes). Um exemplo em
  inglês (a tradução do livro, um comentário) sai pelo filtro de metalinguagem. Um ponto sem
  exemplo achado sai, com o motivo;
- o nome em português e o resumo da regra são do modelo, mostrados como dele.

Um ponto de gramática que corresponde a um tema já montado na língua aponta para ele: pelo nome,
pelo termo do livro ou pelo significado (learn/meaning.py: a busca pelo título do ponto cai nas
páginas dos exemplos do tema, e as frases são parecidas). Os outros viram temas de exploração
quando o estudante pede ("Investigar este ponto"): o tema é montado na fila, com o título do livro
como termo de busca. O tema continua existindo se a lição for
preparada de novo ou apagada.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone

from ..ai.errors import ProviderError
from ..content.text import SCRIPT_RANGES
from ..db import get_setting, set_setting
from . import meaning, memory, metalang, paths, support
from . import reading_prompts as rp
from .topics import JsonFn, Progress, create_topic, language, list_topics, prompt_name
from ..i18n import N_, tr

MAX_POINTS = 8
MAX_EXAMPLES = 6
SPAN = 2  # páginas depois da do título em que os exemplos da seção podem estar
KINDS = ("grammar", "use", "pronunciation")
KIND_LABEL = {"grammar": N_("gramática"), "use": N_("uso"), "pronunciation": N_("pronúncia")}
# títulos que não são pontos: exercícios, textos, vocabulário, os que agrupam seções
_NOT_POINT = re.compile(
    r"^(?:exercises?|exercicios?|oppgaver?|ovelser?|ovningar?|ubungen?|dialogues?|dialog|reading(?: text)?|"
    r"texts?|vocabulary|glossary|key to|language points|language in use|grammar|in this lesson)\b"
    r"|^pronunciation practice$"
)
_LEADING_NUMBER = re.compile(r"^\d+ ")
_QUOTES = "\"'“”‘’«»"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _squash(value) -> str:
    return " ".join(str(value or "").split())


def _kind(value) -> str | None:
    v = unicodedata.normalize("NFKD", _squash(value).casefold())
    v = "".join(ch for ch in v if not unicodedata.combining(ch))
    return {"gramatica": "grammar", "grammar": "grammar", "uso": "use", "use": "use",
            "pronuncia": "pronunciation", "pronunciation": "pronunciation"}.get(v)  # fmt: skip


def _setting_key(topic_id: int) -> str:
    return f"lesson_points:{topic_id}"


# ---------------------------------------------------------------- conferência nas páginas


def _page_keys(pages: list[dict], non_latin: bool) -> list[tuple[int, list[str]]]:
    """(página, chaves das linhas) de cada página, sem as linhas vazias."""
    from .lessons import line_key  # importação tardia: lessons importa este módulo

    return [(p["page"], [k for ln in (p["text"] or "").splitlines() if (k := line_key(ln, non_latin))]) for p in pages]


def _heading_pages(hk: str, page_keys: list[tuple[int, list[str]]]) -> list[int]:
    """As páginas em que o título está numa linha (sozinho, com um número antes, com poucas
    palavras depois, ou quebrado em duas linhas)."""
    n = len(hk.split())
    out = []
    for page, keys in page_keys:
        lines = [_LEADING_NUMBER.sub("", k) for k in keys]
        pairs = [f"{lines[i]} {lines[i + 1]}" for i in range(len(lines) - 1)]
        if any(k == hk or (k.startswith(hk + " ") and len(k.split()) <= n + 4) for k in lines) or hk in pairs:
            out.append(page)
    return out


def _span(page_keys: list[tuple[int, list[str]]], page: int) -> list[tuple[int, str]]:
    """(página, texto comparável) da página do título e das SPAN seguintes da lição."""
    at = next(i for i, (p, _) in enumerate(page_keys) if p == page)
    return [(p, " " + " ".join(keys) + " ") for p, keys in page_keys[at : at + SPAN + 1]]


def _examples_in(examples: list[dict], span: list[tuple[int, str]], non_latin: bool) -> list[dict]:
    from .lessons import line_key

    out, seen = [], set()
    for ex in examples:
        k = line_key(ex["text"], non_latin)
        if len(k.replace(" ", "")) < 2 or k in seen:
            continue
        page = next((p for p, text in span if f" {k} " in text), None)
        if page is not None:
            seen.add(k)
            out.append(ex | {"page": page})
    return out


def ground_points(
    conn: sqlite3.Connection, lang: str, raw_points, pages: list[dict], *, skip_titles: tuple[str, ...] = ()
) -> tuple[list[dict], list[dict]]:
    """Os pontos do modelo que ficam (na ordem do livro) e os que saíram, com o motivo."""
    from .lessons import line_key

    non_latin = language(lang)["script"] in SCRIPT_RANGES
    page_keys = _page_keys(pages, non_latin)
    order = {p: i for i, (p, _) in enumerate(page_keys)}
    skip = {line_key(t, non_latin) for t in skip_titles}
    kept: list[dict] = []
    dropped: list[dict] = []
    seen: set[str] = set()
    for raw in (raw_points if isinstance(raw_points, list) else [])[: MAX_POINTS * 2]:
        if not isinstance(raw, dict):
            continue
        heading = _squash(raw.get("heading"))[:120]
        if len(heading) > 2 and heading[0] in _QUOTES and heading[-1] in _QUOTES:
            heading = heading[1:-1].strip()  # o título inteiro entre aspas
        hk = _LEADING_NUMBER.sub("", line_key(heading, non_latin))
        if len(hk) < 3:
            continue
        kind = _kind(raw.get("kind"))
        if hk in seen:
            continue
        seen.add(hk)
        if _NOT_POINT.match(hk) or hk in skip or not kind:
            dropped.append({"heading": heading, "reason": "não é um ponto explicado pela lição"})
            continue
        at = _heading_pages(hk, page_keys)
        if not at:
            dropped.append({"heading": heading, "reason": "o título não está nas páginas da lição"})
            continue
        examples = []
        for ex in raw.get("examples") or []:
            text = _squash(ex.get("text") if isinstance(ex, dict) else ex)[:120]
            if text:
                examples.append({"text": text, "translation": _squash(ex.get("translation") if isinstance(ex, dict) else "")[:160]})
        examples, _ = metalang.filter_units(conn, lang, [ex | {"evidence": "text"} for ex in examples])
        # um comentário do livro que cita formas ("Pamela and hun are the subjects") também sai
        examples = [{k: ex[k] for k in ("text", "translation")} for ex in examples
                    if non_latin or metalang.metalanguage_share(conn, lang, ex["text"]) <= 0.5]  # fmt: skip

        def count(page: int, span: bool = True) -> int:
            window = _span(page_keys, page) if span else _span(page_keys, page)[:1]
            return len(_examples_in(examples, window, non_latin))

        # a ocorrência do título com mais exemplos logo depois; no empate, a mais adiante
        # (a lista de conteúdos do começo da lição vem antes da seção)
        best = max(at, key=lambda p: (count(p), order[p]))
        if not count(best):
            # o título só está na lista de conteúdos, e a seção o diz com outras palavras ("How to
            # negate…" × "How to make a simple sentence negative"): vale a página, dali em diante,
            # com mais exemplos (ao menos 2)
            later = [p for p, _ in page_keys if order[p] >= min(order[x] for x in at)]
            alt = max(later, key=lambda p: (count(p, span=False), -order[p]))
            best = alt if count(alt, span=False) >= 2 else best
        found = _examples_in(examples, _span(page_keys, best), non_latin)[:MAX_EXAMPLES]
        if not found:
            dropped.append({"heading": heading, "reason": "nenhum exemplo achado nas páginas da seção"})
            continue
        kept.append(
            {"kind": kind, "heading": heading, "title": _squash(raw.get("title"))[:90] or heading,
             "summary": _squash(raw.get("summary"))[:400], "page": best, "examples": found}
        )  # fmt: skip
    kept.sort(key=lambda x: order[x["page"]])  # estável: a ordem do modelo dentro da página
    while len(kept) > MAX_POINTS:
        dropped.append({"heading": kept.pop()["heading"], "reason": "pontos demais"})
    return kept, dropped


# ---------------------------------------------------------------- temas de exploração


def _matching_topic(conn: sqlite3.Connection, lang: str, point: dict) -> int | None:
    """Um tema já montado na língua sobre o mesmo ponto: pelo nome ou pelo termo do livro e, se
    não, pelo significado (as páginas dos exemplos do tema e a semelhança das frases)."""
    from .topic_paths import _same  # importação tardia: topic_paths importa o planejador

    if point["kind"] != "grammar":
        return None
    for t in list_topics(conn, lang):
        if t["status"] == "error":
            continue
        if (_same(point["title"], t["title"]) or _same(point["title"], t["request"])
                or any(_same(point["heading"], q) for q in t["queries"] or [])):  # fmt: skip
            return t["id"]
    same = meaning.topics(conn, lang, [point["heading"], point["title"]], strict=True)
    return same[0]["id"] if same else None


def save(conn: sqlite3.Connection, topic_id: int, points: list[dict], dropped: list[dict], *, proposed: int) -> None:
    """Grava os pontos da lição (os temas já ligados a um ponto de mesmo título continuam ligados)."""
    from .lessons import line_key

    lang = conn.execute("SELECT lang FROM topics WHERE id = ?", (topic_id,)).fetchone()["lang"]
    non_latin = language(lang)["script"] in SCRIPT_RANGES
    linked = {
        line_key(r["heading"], non_latin): r["point_topic_id"]
        for r in conn.execute("SELECT heading, point_topic_id FROM lesson_points WHERE topic_id = ?", (topic_id,))
        if r["point_topic_id"]
    }
    now = _now()
    with conn:
        conn.execute("DELETE FROM lesson_points WHERE topic_id = ?", (topic_id,))
        for n, p in enumerate(points):
            tid = linked.get(line_key(p["heading"], non_latin)) or _matching_topic(conn, lang, p)
            conn.execute(
                """INSERT INTO lesson_points (topic_id, n, kind, heading, title, summary, page, examples,
                                              point_topic_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (topic_id, n, p["kind"], p["heading"], p["title"], p["summary"], p["page"],
                 json.dumps(p["examples"], ensure_ascii=False), tid, now),
            )  # fmt: skip
    set_setting(conn, _setting_key(topic_id),
                json.dumps({"at": now, "proposed": proposed, "kept": len(points), "dropped": dropped}, ensure_ascii=False))  # fmt: skip


def extract(
    conn: sqlite3.Connection, topic_id: int, *, llm: JsonFn, pages: list[dict] | None = None,
    progress: Progress | None = None,
) -> dict:  # fmt: skip
    """Pede os pontos ao modelo, confere nas páginas e grava. Devolve contagens."""
    from .lessons import MAX_LESSON_PAGES, _pages, _prompt_text, reading

    progress = progress or (lambda *_: None)
    src = paths.lesson_pages(conn, topic_id)
    t = conn.execute("SELECT lang FROM topics WHERE id = ?", (topic_id,)).fetchone()
    lang = language(t["lang"])
    if pages is None:
        pages = _pages(conn, src["material_id"], src["pages"][:MAX_LESSON_PAGES])
    if not pages:
        raise ValueError(tr("Não encontrei as páginas desta lição no livro."))
    progress("points", 0, 1)
    script_note = f"escrita {lang['script']}, {'da direita para a esquerda' if lang['dir'] == 'rtl' else 'da esquerda para a direita'}"
    data = llm(
        rp.POINTS_SYSTEM,
        rp.points_user(language=prompt_name(lang["code"]), script_note=script_note, book=src["book"], lesson=src["lesson"],
                       text=_prompt_text(pages)),  # fmt: skip
        rp.POINTS_SCHEMA,
    )
    raw = data.get("points") if isinstance(data.get("points"), list) else []
    titles = tuple(x["title"] for x in (reading(conn, topic_id) or {}).get("texts", []))
    kept, dropped = ground_points(conn, t["lang"], raw, pages, skip_titles=titles)
    save(conn, topic_id, kept, dropped, proposed=len(raw))
    progress("points", 1, 1)
    return {"proposed": len(raw), "points": len(kept), "dropped": len(dropped)}


def run_extract(conn: sqlite3.Connection, topic_id: int, settings, *, llm=None, progress: Progress | None = None) -> dict:
    """Acha os pontos de uma lição já preparada, com o provedor de IA configurado (tarefa "lesson_points")."""
    from ..ai.providers import JsonModel

    model = llm or JsonModel(conn, settings)
    try:
        return extract(conn, topic_id, llm=model, progress=progress)
    finally:
        if llm is None:
            model.close()


def try_extract(conn: sqlite3.Connection, topic_id: int, *, llm: JsonFn, pages: list[dict]) -> dict | None:
    """Na preparação da lição: os pontos, se o modelo responder (sem eles a lição fica pronta)."""
    try:
        return extract(conn, topic_id, llm=llm, pages=pages)
    except (ProviderError, ValueError):
        return None


# ---------------------------------------------------------------- leitura


def checked(conn: sqlite3.Connection, topic_id: int) -> dict | None:
    """O resultado da última conferência (quando, quantos propostos, os que saíram e por quê)."""
    raw = get_setting(conn, _setting_key(topic_id))
    return json.loads(raw) if raw else None


def for_lesson(conn: sqlite3.Connection, topic_id: int) -> list[dict]:
    """Os pontos da lição, cada um com o tema de exploração (estado na memória, investigação)."""
    from .. import jobs  # importação tardia: jobs registra tarefas que usam os módulos de learn

    rows = conn.execute(
        """SELECT p.*, t.title AS topic_title, t.status AS topic_status,
                  EXISTS (SELECT 1 FROM activities a WHERE a.topic_id = t.id AND a.kind = 'discovery') AS discovery,
                  (SELECT COUNT(*) FROM sessions s WHERE s.topic_id = t.id AND s.mode = 'discovery'
                     AND s.status IN ('closing', 'closed')) AS investigated,
                  (SELECT id FROM sessions s WHERE s.topic_id = t.id AND s.status = 'active' LIMIT 1) AS session
           FROM lesson_points p LEFT JOIN topics t ON t.id = p.point_topic_id
           WHERE p.topic_id = ? ORDER BY p.n""",
        (topic_id,),
    ).fetchall()
    labels = dict(
        conn.execute(
            "SELECT p.page, p.label FROM pages p JOIN topics t ON t.id = ? JOIN paths x ON x.id = t.path_id "
            "WHERE p.material_id = x.material_id",
            (topic_id,),
        ).fetchall()
    )
    out = []
    for r in rows:
        tid = r["point_topic_id"]
        topic = None
        if tid:
            job = jobs.latest(conn, "topic", topic_id=tid)
            mem = memory.topic_memory(conn, tid) if r["topic_status"] == "ready" else None
            topic = {
                "id": tid, "title": support.title(conn, tid, r["topic_title"]), "status": r["topic_status"], "discovery": bool(r["discovery"]),
                "investigated": r["investigated"], "session": r["session"], "state": mem["state"] if mem else None,
                "job": job if job and job["running"] else None,
            }  # fmt: skip
        out.append(
            {"n": r["n"], "kind": r["kind"], "kind_label": tr(KIND_LABEL[r["kind"]]) if r["kind"] in KIND_LABEL else r["kind"], "heading": r["heading"],
             "title": r["title"], "summary": r["summary"], "page": r["page"], "label": labels.get(r["page"]) or str(r["page"]),
             "examples": [ex | {"label": labels.get(ex.get("page")) or str(ex.get("page"))} for ex in json.loads(r["examples"])],
             "topic": topic}
        )  # fmt: skip
    return support.localize_points(support.topic_strings(conn, topic_id), out)


def investigate(conn: sqlite3.Connection, topic_id: int, n: int, *, before_build=None) -> dict:
    """O tema de exploração do ponto, criado se ainda não existe. `build`: ele precisa ser montado
    (na fila), com o título do livro em `queries`. `before_build()` é chamado antes de criar o
    tema (a API confere ali que há um modelo)."""
    p = conn.execute("SELECT * FROM lesson_points WHERE topic_id = ? AND n = ?", (topic_id, n)).fetchone()
    if not p:
        raise LookupError(tr("Ponto não encontrado"))
    if p["kind"] != "grammar":
        raise ValueError(tr("Só os pontos de gramática viram temas de exploração"))
    queries = [p["heading"]]
    t = conn.execute("SELECT id, status FROM topics WHERE id = ?", (p["point_topic_id"],)).fetchone() if p["point_topic_id"] else None
    if t:
        build = t["status"] in ("new", "error")
        if build and before_build:
            before_build()
        return {"topic_id": t["id"], "build": build, "queries": queries}
    lang = conn.execute("SELECT lang FROM topics WHERE id = ?", (topic_id,)).fetchone()["lang"]
    # um tema montado depois dos pontos pode já tratar do mesmo assunto
    if tid := _matching_topic(conn, lang, dict(p)):
        with conn:
            conn.execute("UPDATE lesson_points SET point_topic_id = ? WHERE id = ?", (tid, p["id"]))
        status = conn.execute("SELECT status FROM topics WHERE id = ?", (tid,)).fetchone()["status"]
        build = status in ("new", "error")
        if build and before_build:
            before_build()
        return {"topic_id": tid, "build": build, "queries": queries}
    if before_build:
        before_build()
    tid = create_topic(conn, lang, p["title"])
    with conn:
        conn.execute("UPDATE lesson_points SET point_topic_id = ? WHERE id = ?", (tid, p["id"]))
    return {"topic_id": tid, "build": True, "queries": queries}
