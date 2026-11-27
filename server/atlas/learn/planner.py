"""Configuração de sessão: a partir da língua (ou surpresa), do modo, da duração e de um tema
opcional em linguagem natural, o código escolhe o que fazer agora (sem modelo).

As opções vêm do que já existe: sessões em andamento, revisões vencidas, temas a investigar ou
praticar, a próxima lição (ou o próximo passo) de um percurso, um livro de curso para começar um
percurso, um tema investigado para virar percurso e, para a exploração, um capítulo do sumário de
uma gramática da língua (o tema sai do livro, não do modelo). Cada opção tem uma prioridade (o que está em andamento, o que vence, o que avança o
estado na memória) e uma estimativa de minutos; uma opção que não cabe na duração escolhida perde
prioridade, e prática e revisão são dimensionadas para caber. Com a língua surpresa, a ordem das
línguas é sorteada e as opções se alternam entre elas.

Um tema escrito acha o que já existe pelas palavras do título e, com o índice de busca semântica da
língua, pelo significado (learn/meaning.py): os temas e os pontos de lição em cujas páginas a busca
pelo pedido cai. Com a surpresa e um tema novo, a língua é a dos livros que tratam do pedido.
"""

from __future__ import annotations

import random
import re
import sqlite3
import unicodedata

from . import meaning, memory, paths, sessions, support
from .topics import language, list_topics
from ..catalog import study
from ..i18n import N_, in_text, tr, trn

DURATIONS = (5, 10, 20)
MODES = ("explore", "progressive")
PER_MINUTE = 1.5  # exercícios por minuto (prática e revisão)
STEP_MINUTES = 3.5  # uma etapa de investigação ou de leitura, com o retorno do tutor
BUILD_MINUTES = 4  # montar um tema ou preparar uma lição (na fila)
MAX_OPTIONS = 8
TESTED = N_("Hipótese, teste e síntese com os dados dos livros.")

_WORD = re.compile(r"[^\W\d_]{3,}")
_STOP = frozenset(
    "the and with for from its into das dos das que com para uma por nos nas não sem são "
    "und der die das mit von og med som".split()
)
_FRONT = re.compile(
    r"(?i)^(book ?cover|cover|copyright|preface|foreword|forord|contents|table of contents|abbreviations?|"
    r"index|register|bibliography|references|literatur|acknowledg|introduction|einleitung|innledning|map|"
    r"title page|dedication|answers?|key to|keys?$|glossary|appendix|anhang|untitled|about |list of|"
    r"further reading|notes?$|vocabulary|wordlist|transcription|symbols)"
)
_SCAN = re.compile(r"(?i)^(?:image|img|page|seite|side|bild|scan|file)\W*\d+$")  # marcadores de PDF escaneado
_GRAMMAR = re.compile(r"(?i)gramm|grammaire|syntax|morpholog|verbs?\b|essential")
# seções de enciclopédia, não de gramática, nos artigos da Wikipédia do Language-DB-V1
_ENCYCLOPEDIC = re.compile(
    r"(?i)^(history|etymology|classification|geograph|status|official|demograph|dialects?|varieties|"
    r"literature|origins?|computing|unicode|in popular|overview|background|development|sociolinguist|"
    r"standardi[sz]ation|reforms?|names?\b|terminology|comparison|written|spoken|usage)"
)
_NUMBERING = re.compile(
    r"(?i)^\s*(?:(?:chapter|chap\.|part|unit|lesson|section|kapitel|kapittel|del|leksjon|teil)\s*)?"
    r"(?:[\dIVXLC]+(?:\.\d+)*)\.?\s*[:.)–-]?\s+"
)


def exercises_for(minutes: int) -> int:
    """Quantos exercícios cabem na duração (prática e revisão)."""
    return max(4, min(30, round(minutes * PER_MINUTE)))


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(_norm(text or "")) if w not in _STOP}


def matches(request: str, *texts: str) -> bool:
    """O pedido em linguagem natural corresponde a um título? (a maioria das palavras dele aparece)"""
    req = _tokens(request)
    if not req:
        return False
    whole = re.compile(rf"(?<!\w){re.escape(_norm(request).strip())}(?!\w)")
    for t in texts:
        if not t:
            continue
        if whole.search(_norm(t)):
            return True
        if len(req & _tokens(t)) >= max(1, round(0.6 * len(req))):
            return True
    return False


def ready_languages(conn: sqlite3.Connection) -> list[str]:
    """Línguas com livros já lidos (texto extraído): as que aceitam sessões. Com línguas
    escolhidas no assistente, só elas (se alguma já tem texto)."""
    return study.first(conn, [
        r[0]
        for r in conn.execute(
            "SELECT lang FROM materials WHERE text_pages > 0 AND lang IS NOT NULL AND duplicate_of IS NULL "
            "GROUP BY lang ORDER BY SUM(text_pages) DESC"
        )
    ])  # fmt: skip


# ---------------------------------------------------------------- opções


def _option(kind: str, mode: str | None, lang: str, *, verb: str, title: str, why: str, minutes: float,
            score: float, action: dict, context: str = "", needs_model: bool = False) -> dict:  # fmt: skip
    return {
        "kind": kind,
        "mode": mode,
        "language": language(lang),
        "verb": verb,
        "title": title,
        "context": context,
        "why": why,
        "minutes": max(1, round(minutes)),
        "score": score,
        "needs_model": needs_model,
        "action": action,
    }


def _practice_why(m: dict, *, lesson: bool) -> str:
    c, need = m["counts"], m["need"]
    if m["state"] == "aided":
        missing = max(1, need - c["demonstrated"] - c["retrieved"])
        why = trn("Praticado com auxílio: {n} acerto de primeira para “demonstrado”.",
                  "Praticado com auxílio: {n} acertos de primeira para “demonstrado”.", missing)
    elif m["state"] == "presented":
        why = tr("Ainda sem respostas suas.")
    elif m["state"] == "demonstrated":
        why = tr("Demonstrado; falta recuperar depois de um intervalo.")
    else:
        why = tr("Já recuperado após intervalo: prática de manutenção.")
    return (tr("Vocabulário de uma lição lida: lembrar a forma a partir do significado.") + " " if lesson else "") + why


PRACTICE_SCORE = {"aided": 3.2, "presented": 2.6, "demonstrated": 2.0, "retrieved": 1.0}


def _resume_options(conn: sqlite3.Connection, lang: str) -> tuple[list[dict], set[int]]:
    out, going = [], set()
    for s in sessions.list_active(conn, lang=lang):
        going.add(s["topic"]["id"])
        reading = s["mode"] == "reading"
        left = max(1, s["step_count"] - s["step_index"])
        out.append(
            _option(
                "resume", "progressive" if reading else "explore", lang,
                verb=tr("Continuar a leitura") if reading else tr("Continuar a investigação"),
                title=s["topic"]["title"],
                why=tr("Você parou na etapa {i} de {n}.", i=min(s["step_index"] + 1, s["step_count"]), n=s["step_count"]),
                minutes=left * STEP_MINUTES, score=5.0,
                action={"type": "session", "topic_id": s["topic"]["id"]},
            )  # fmt: skip
        )
    return out, going


def _review_options(conn: sqlite3.Connection, lang: str, minutes: int, mode: str | None) -> list[dict]:
    kinds = {None: None, "explore": "phenomenon", "progressive": "lesson"}
    out = []
    for m in ([mode] if mode else [None]):
        kind = kinds[m]
        due = len(memory.due_cards(conn, lang=lang, kind=kind, limit=1000))
        if not due:
            continue
        n = min(due, exercises_for(minutes))
        if n < due:
            why = tr("{due} exemplos com revisão vencida; {n} cabem em {minutes} minutos.", due=due, n=n, minutes=minutes)
        else:
            why = trn("{n} exemplo com revisão vencida, antes de ser esquecido.",
                      "{n} exemplos com revisão vencida, antes de serem esquecidos.", due)
        if kind == "phenomenon":
            title = trn("{n} exemplo dos temas", "{n} exemplos dos temas", n)
        elif kind == "lesson":
            title = trn("{n} exemplo das lições", "{n} exemplos das lições", n)
        else:
            title = trn("{n} exemplo", "{n} exemplos", n)
        out.append(
            _option(
                "review", m, lang, verb=tr("Revisar"), title=title, why=why,
                # vence logo: prioridade alta quando enche a sessão, menor quando são poucos exemplos
                minutes=n / PER_MINUTE, score=2.2 + 1.5 * min(1.0, due / exercises_for(minutes)),
                action={"type": "review", "lang": lang, "kind": kind, "n": n},
            )  # fmt: skip
        )
    return out


def _topic_options(conn: sqlite3.Connection, lang: str, minutes: int, going: set[int]) -> list[dict]:
    """Temas de exploração (investigar, praticar) e o vocabulário das lições lidas (praticar)."""
    out = []
    investigated = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT topic_id FROM sessions WHERE mode = 'discovery' AND status IN ('closing', 'closed')"
        )
    }
    read = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT topic_id FROM sessions WHERE mode = 'reading' AND status IN ('closing', 'closed')"
        )
    }
    steps = {
        r["topic_id"]: r["n"]
        for r in conn.execute(
            "SELECT topic_id, json_array_length(json_extract(content, '$.steps')) AS n "
            "FROM activities WHERE kind = 'discovery'"
        )
    }
    today = memory.now_utc().date().isoformat()
    for t in list_topics(conn, lang, lessons=True):
        if t["status"] != "ready" or t["id"] in going:
            continue
        lesson = t["kind"] == "lesson"
        if lesson and t["id"] not in read:
            continue  # lição ainda não lida: quem a sugere é o percurso
        m = memory.topic_memory(conn, t["id"])
        if not lesson and t["id"] not in investigated and steps.get(t["id"]) and m["state"] == "presented":
            out.append(
                _option(
                    "investigate", "explore", lang, verb=tr("Investigar"), title=t["title"],
                    why=tr("Tema montado e ainda não investigado: hipótese, teste e síntese com os dados dos livros."),
                    minutes=steps[t["id"]] * STEP_MINUTES, score=3.5,
                    action={"type": "session", "topic_id": t["id"]},
                )  # fmt: skip
            )
        if t["units"] < 3:
            continue
        n = min(exercises_for(minutes), t["units"] * 2)
        score = PRACTICE_SCORE[m["state"]] - (0.4 if lesson else 0)
        if (t.get("practiced_at") or "")[:10] == today:
            score -= 0.4  # já praticado hoje: dá lugar a outra coisa
        out.append(
            _option(
                "practice", "progressive" if lesson else "explore", lang,
                verb=tr("Praticar o vocabulário") if lesson else tr("Praticar"), title=t["title"],
                why=_practice_why(m, lesson=lesson), minutes=n / PER_MINUTE, score=score,
                action={"type": "practice", "topic_id": t["id"], "n": n},
            )  # fmt: skip
        )
    return out


def _step_option(lang: str, p: dict, going: set[int]) -> dict | None:
    """O próximo passo de um percurso de tema: investigar o tema do passo, ou montá-lo antes."""
    cur = p["lesson"]
    if p["status"] != "ready" or not cur or cur["topic_id"] in going:
        return None
    ctx = tr("{path} · passo {n} de {total}", path=p["title"], n=cur["n"], total=p["lessons"])
    why = cur["why"] or tr("O próximo passo do seu percurso.")
    if cur["status"] == "ready" and cur["discovery"]:
        return _option(
            "investigate", "progressive", lang, verb=tr("Investigar"), title=cur["title"], context=ctx,
            why=f"{why} {tr(TESTED)}",
            minutes=3 * STEP_MINUTES, score=4.0, action={"type": "session", "topic_id": cur["topic_id"]},
        )  # fmt: skip
    if cur["status"] == "ready":
        return None  # tema com poucos exemplos: o estudante decide na página do tema
    building = bool(cur.get("job")) or cur["status"] == "building"
    return _option(
        "prepare", "progressive", lang, verb=tr("Montar e investigar"), title=cur["title"], context=ctx,
        why=f"{why} " + (tr("O tema já está sendo montado.") if building
                         else trn("O tema é montado antes a partir de {n} página dos livros (alguns minutos, na fila).",
                                  "O tema é montado antes a partir de {n} páginas dos livros (alguns minutos, na fila).",
                                  cur["pages"])),
        minutes=3 * STEP_MINUTES + BUILD_MINUTES, score=3.8 if building else 3.6,
        action={"type": "step", "path_id": p["id"], "step": cur["n"]}, needs_model=not building,
    )  # fmt: skip


def _topic_path_option(conn: sqlite3.Connection, lang: str, plist: list[dict]) -> dict | None:
    """Sem percurso de tema na língua: o tema investigado mais recente pode virar um."""
    if any(p["kind"] == "topic" for p in plist):
        return None
    row = conn.execute(
        """SELECT t.id, t.title FROM topics t JOIN sessions s ON s.topic_id = t.id
           WHERE t.lang = ? AND t.kind = 'phenomenon' AND t.status = 'ready' AND s.mode = 'discovery'
             AND s.status = 'closed'
           ORDER BY s.ended_at DESC LIMIT 1""",
        (lang,),
    ).fetchone()
    if not row:
        return None
    return _option(
        "new_path", "progressive", lang, verb=tr("Fazer um percurso a partir do tema"),
        title=support.title(conn, row["id"], row["title"]),
        why=tr("Você investigou este tema. O tutor propõe uma sequência em volta dele (o que o sustenta e o "
               "que vem depois), e cada passo é conferido nos livros. O plano leva alguns minutos, na fila."),
        minutes=BUILD_MINUTES, score=1.8, action={"type": "topic_path", "topic_id": row["id"]}, needs_model=True,
    )  # fmt: skip


def _path_options(conn: sqlite3.Connection, lang: str, going: set[int]) -> list[dict]:
    """A próxima lição (ou passo) de cada percurso; sem percurso de curso na língua, um livro para
    começar; sem percurso de tema, um tema investigado para virar percurso."""
    out = []
    plist = paths.list_paths(conn, lang=lang)
    for p in plist:
        if p["kind"] == "topic":
            if o := _step_option(lang, p, going):
                out.append(o)
            continue
        cur = p["lesson"]
        if not cur or (cur["topic_id"] in going):
            continue
        ctx = p["title"]
        reading_minutes = (2 + 3) * STEP_MINUTES  # leitura, 3 perguntas e escrita
        if cur["status"] == "ready" and cur["reading"]:
            out.append(
                _option(
                    "read", "progressive", lang, verb=tr("Ler"), title=cur["title"], context=ctx,
                    why=tr("A próxima lição do seu percurso: textos com glosas, perguntas e uma escrita curta."),
                    minutes=reading_minutes, score=4.0,
                    action={"type": "session", "topic_id": cur["topic_id"]},
                )  # fmt: skip
            )
        else:
            preparing = bool(cur.get("job"))
            out.append(
                _option(
                    "prepare", "progressive", lang, verb=tr("Preparar e ler"), title=cur["title"], context=ctx,
                    why=(tr("A próxima lição do seu percurso; ela já está sendo preparada.") if preparing
                         else tr("A próxima lição do seu percurso; ela é preparada antes da leitura (alguns minutos, na fila).")),
                    minutes=reading_minutes + BUILD_MINUTES, score=3.8 if preparing else 3.6,
                    action={"type": "lesson", "path_id": p["id"], "lesson": cur["n"]}, needs_model=not preparing,
                )  # fmt: skip
            )
    if not any(p["kind"] == "course" for p in plist) and (cands := paths.candidates(conn, lang)):
        c = cands[0]
        name = in_text(language(lang)["name"])
        if c["tracks"]:
            why = tr("Livro de curso com {n} lições, com faixas de áudio; você ainda não segue um percurso em "
                     "{language}. A primeira lição é preparada antes (alguns minutos).", n=c["lessons"], language=name)
        else:
            why = tr("Livro de curso com {n} lições; você ainda não segue um percurso em {language}. A primeira "
                     "lição é preparada antes (alguns minutos).", n=c["lessons"], language=name)
        out.append(
            _option(
                "new_path", "progressive", lang, verb=tr("Começar um percurso"), title=c["title"], why=why,
                minutes=(2 + 3) * STEP_MINUTES + BUILD_MINUTES, score=2.5,
                action={"type": "path", "material_id": c["material_id"]}, needs_model=True,
            )  # fmt: skip
        )
    if o := _topic_path_option(conn, lang, plist):
        out.append(o)
    return out


_POINTS = """SELECT p.topic_id AS lesson_id, p.n, p.title, p.heading, p.page, pg.label, p.point_topic_id,
                  l.title AS lesson_title, x.title AS path_title, t.status AS topic_status,
                  EXISTS (SELECT 1 FROM activities a WHERE a.topic_id = t.id AND a.kind = 'discovery') AS discovery
           FROM lesson_points p
           JOIN topics l ON l.id = p.topic_id
           JOIN paths x ON x.id = l.path_id
           LEFT JOIN pages pg ON pg.material_id = x.material_id AND pg.page = p.page
           LEFT JOIN topics t ON t.id = p.point_topic_id
           WHERE l.lang = ? AND p.kind = 'grammar'"""


def _point_row(conn: sqlite3.Connection, r: sqlite3.Row | None) -> dict | None:
    """Uma linha de _POINTS com os nomes na língua atual."""
    if r is None:
        return None
    return dict(r) | {"title": support.localize_text(support.topic_strings(conn, r["lesson_id"]), r["title"]),
                      "lesson_title": support.title(conn, r["lesson_id"], r["lesson_title"])}  # fmt: skip


def _point_row_option(lang: str, r: dict, why: str) -> dict | None:
    """Investigar o tema de um ponto de lição, ou montá-lo antes (None: tema com poucos exemplos;
    o estudante decide na página do tema)."""
    tid = r["point_topic_id"]
    ctx = f"{r['lesson_title']} · {r['path_title']}"
    why = tr("{why} (“{heading}”, p. {page}).", why=why, heading=r["heading"], page=r["label"] or r["page"])
    if r["topic_status"] == "ready":
        if not r["discovery"]:
            return None
        return _option(
            "investigate", None, lang, verb=tr("Investigar"), title=r["title"], context=ctx,
            why=f"{why} {tr(TESTED)}",
            minutes=3 * STEP_MINUTES, score=3.0, action={"type": "session", "topic_id": tid},
        )  # fmt: skip
    building = r["topic_status"] == "building"
    return _option(
        "prepare", None, lang, verb=tr("Montar e investigar"), title=r["title"], context=ctx,
        why=f"{why} " + (tr("O tema já está sendo montado.") if building
                         else tr("O tema é montado antes a partir dos livros (alguns minutos, na fila).")),
        minutes=3 * STEP_MINUTES + BUILD_MINUTES, score=3.1 if building else 2.9,
        action={"type": "point", "topic_id": r["lesson_id"], "n": r["n"]}, needs_model=not building,
    )  # fmt: skip


def _point_option(conn: sqlite3.Connection, lang: str, going: set[int]) -> dict | None:
    """Um ponto de gramática de uma lição já lida (a mais recente primeiro) ainda não investigado:
    investigar o tema do ponto, ou montá-lo antes. É a exploração que nasce do percurso."""
    rows = conn.execute(
        _POINTS
        + """
             AND EXISTS (SELECT 1 FROM sessions s WHERE s.topic_id = l.id AND s.mode = 'reading'
                           AND s.status IN ('closing', 'closed'))
             AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.topic_id = p.point_topic_id AND s.mode = 'discovery'
                               AND s.status IN ('closing', 'closed'))
           ORDER BY (SELECT MAX(s.ended_at) FROM sessions s WHERE s.topic_id = l.id AND s.mode = 'reading') DESC,
                    p.n""",
        (lang,),
    ).fetchall()
    for r in rows:
        if r["point_topic_id"] in going:
            continue
        if o := _point_row_option(lang, _point_row(conn, r), tr("Um ponto de gramática da lição que você leu")):
            return o
    return None


def clean_section(title: str) -> str | None:
    """Um título de capítulo como pedido de tema ("Chapter 22 Triptotes and diptotes" →
    "Triptotes and diptotes"); None para capa, índice, numeração solta etc."""
    t = re.sub(r"[.…·_]{2,}", " ", title or "")
    t = _NUMBERING.sub("", t).strip(" .:-–")
    t = re.sub(r"\s+", " ", t)
    if not t or _FRONT.match(t) or _SCAN.match(t) or len(t) > 90 or sum(ch.isalpha() for ch in t) < 5:
        return None
    if t.isupper():
        t = t[0] + t[1:].lower()
    return t


def _grammar_books(conn: sqlite3.Connection, lang: str) -> list[sqlite3.Row]:
    """As gramáticas da língua com texto e sumário; as que se dizem gramáticas primeiro (a categoria
    também junta sociolinguística e fonologia)."""
    books = conn.execute(
        "SELECT DISTINCT m.id, m.title, m.origin FROM materials m JOIN sections s ON s.material_id = m.id "
        "WHERE m.lang = ? AND m.category = 'gramatica' AND m.text_pages > 0 AND m.duplicate_of IS NULL "
        "ORDER BY m.id",
        (lang,),
    ).fetchall()
    return sorted(books, key=lambda b: not _GRAMMAR.search(b["title"]))


def _sections(conn: sqlite3.Connection, book: sqlite3.Row) -> list[dict]:
    rows = conn.execute(
        "SELECT s.title, s.page_start, p.label FROM sections s "
        "LEFT JOIN pages p ON p.material_id = s.material_id AND p.page = s.page_start "
        "WHERE s.material_id = ? ORDER BY s.ord",
        (book["id"],),
    ).fetchall()
    out = []
    for r in rows:
        if (req := clean_section(r["title"])) and not (book["origin"] == "ldb" and _ENCYCLOPEDIC.match(req)):
            out.append({"request": req, "book": book["title"], "page": r["label"] or r["page_start"]})
    return out


def toc_suggestion(conn: sqlite3.Connection, lang: str, rnd: random.Random, taken: list[str]) -> dict | None:
    """Um capítulo do sumário de uma gramática da língua (livro com texto), que ainda não é tema."""
    books = _grammar_books(conn, lang)
    rnd.shuffle(books)
    books.sort(key=lambda b: not _GRAMMAR.search(b["title"]))  # sorteia entre as gramáticas de fato
    for b in books:
        options = [s for s in _sections(conn, b) if not any(matches(s["request"], t) or matches(t, s["request"]) for t in taken)]
        if options:
            return rnd.choice(options)
    return None


def toc_hits(conn: sqlite3.Connection, lang: str, request: str) -> list[dict]:
    """Capítulos das gramáticas da língua cujo título corresponde ao pedido."""
    return [s for b in _grammar_books(conn, lang) for s in _sections(conn, b) if matches(request, s["request"])]


def _toc_option(conn: sqlite3.Connection, lang: str, rnd: random.Random) -> dict | None:
    topics = [t for t in list_topics(conn, lang) if t["status"] != "error"]
    taken = [x for t in topics for x in (t["title"], t["request"])]
    s = toc_suggestion(conn, lang, rnd, taken)
    if not s:
        return None
    alone = not any(t["status"] == "ready" for t in topics)
    return _option(
        "new_topic", "explore", lang, verb=tr("Montar e investigar"), title=s["request"],
        context=f"{s['book']}, p. {s['page']}",
        why=tr("Um capítulo do sumário de uma gramática da língua, ainda não investigado. O tutor monta o tema "
               "a partir dos livros (alguns minutos, na fila)."),
        minutes=3 * STEP_MINUTES + BUILD_MINUTES, score=3.0 if alone else 1.5,
        action={"type": "topic", "lang": lang, "request": s["request"]}, needs_model=True,
    )  # fmt: skip


def _fit(o: dict, minutes: int) -> float:
    """Prioridade ajustada à duração: o que passa muito do tempo (ou é curto demais) perde."""
    ratio = o["minutes"] / minutes
    return o["score"] - 2.0 * max(0.0, ratio - 1.3) - 1.0 * max(0.0, 0.4 - ratio)


def _unique_sessions(opts: list[dict]) -> list[dict]:
    """Uma sessão por tema: o passo de um percurso e o mesmo tema na exploração viram uma opção só
    (a de maior prioridade)."""
    best: dict[int, dict] = {}
    for o in opts:
        a = o["action"]
        if a["type"] == "session" and (a["topic_id"] not in best or o["score"] > best[a["topic_id"]]["score"]):
            best[a["topic_id"]] = o
    return [o for o in opts if o["action"]["type"] != "session" or best[o["action"]["topic_id"]] is o]


def language_options(conn: sqlite3.Connection, lang: str, *, minutes: int, mode: str | None,
                     rnd: random.Random) -> list[dict]:  # fmt: skip
    """As opções da língua, da mais indicada à menos indicada."""
    opts, going = _resume_options(conn, lang)
    opts += _review_options(conn, lang, minutes, mode)
    opts += _topic_options(conn, lang, minutes, going)
    if mode != "progressive" and (o := _toc_option(conn, lang, rnd)) is not None:
        opts.append(o)
    if mode != "explore":
        opts += _path_options(conn, lang, going)
    if (o := _point_option(conn, lang, going)) is not None:
        opts.append(o)  # nos dois modos: explora um ponto que o percurso apresentou
    if mode:
        opts = [o for o in opts if o["mode"] in (mode, None)]
    opts = _unique_sessions(opts)
    for o in opts:
        o["fit"] = _fit(o, minutes) + rnd.uniform(0, 0.2)
    return sorted(opts, key=lambda o: -o["fit"])


# ---------------------------------------------------------------- pedido em linguagem natural


def _meaning_options(conn: sqlite3.Connection, lang: str, found: dict, everything: list[dict],
                     taken: list[dict], mode: str | None) -> list[dict]:  # fmt: skip
    """Os temas e os pontos de lição que tratam do pedido pelo significado (learn/meaning.py), além
    dos que o título já achou. Vêm depois dos achados pelas palavras."""
    have = {o["action"].get("topic_id") for o in taken}
    have |= {(o["action"]["topic_id"], o["action"]["n"]) for o in taken if o["action"]["type"] == "point"}
    have.discard(None)
    out: list[dict] = []

    def topic(tid: int, title: str, why: str) -> None:
        have.add(tid)
        opts = [o for o in everything if o["action"].get("topic_id") == tid and o["action"]["type"] in ("session", "practice")]
        if not opts:
            opts = [_option("open_topic", "explore", lang, verb=tr("Abrir o tema"), title=title, why=tr("Um tema seu."),
                            minutes=STEP_MINUTES, score=2.0, action={"type": "open_topic", "topic_id": tid})]  # fmt: skip
        out.extend(dict(o, why=f"{why} {o['why']}", score=o["score"] - 0.3) for o in opts if not mode or o["mode"] in (mode, None))

    for t in found["topics"]:
        if t["id"] not in have:
            topic(t["id"], t["title"], tr("Pelo significado: os livros tratam do seu pedido nas páginas dos exemplos deste tema."))
    for p in found["points"]:
        if p["point_topic_id"] in have or (p["lesson_id"], p["n"]) in have:
            continue
        r = _point_row(conn, conn.execute(_POINTS + " AND p.topic_id = ? AND p.n = ?", (lang, p["lesson_id"], p["n"])).fetchone())
        if r["topic_status"] == "ready":
            topic(r["point_topic_id"], r["title"], tr("Pelo significado: o tema de um ponto de lição que trata do seu pedido."))
            continue
        o = _point_row_option(lang, r, tr("Pelo significado: um ponto de gramática de uma lição que trata do seu pedido"))
        if o and (not mode or o["mode"] in (mode, None)):
            have.add((p["lesson_id"], p["n"]))
            out.append(dict(o, score=o["score"] - 0.3))
    return out


def _request_options(conn: sqlite3.Connection, langs: list[str], request: str, *, minutes: int,
                     mode: str | None, rnd: random.Random) -> list[dict]:  # fmt: skip
    """O que corresponde ao pedido: uma lição dos percursos, um tema já montado (pelo título ou pelo
    significado), um ponto de lição, ou um tema novo."""
    out = []
    near: dict[str, float] = {}  # a nota da página mais próxima do pedido, nas línguas com índice
    for lang in langs:
        everything = language_options(conn, lang, minutes=minutes, mode=None, rnd=rnd)
        topics = {t["id"]: t for t in list_topics(conn, lang, lessons=True)}
        found = meaning.understand(conn, lang, request)
        apart = found["apart"] if found else set()
        for o in everything:
            tid = o["action"].get("topic_id")
            t = topics.get(tid) if tid else None
            title_hit = matches(request, o["title"]) or (t and matches(request, t["request"] or ""))
            if o["kind"] in ("new_topic", "new_path") or not title_hit or tid in apart:
                continue  # `apart`: uma palavra coincide, mas os livros tratam do pedido em outras páginas
            if mode and o["mode"] != mode:
                continue
            out.append(o)
        if mode != "explore":  # lições de um percurso que ainda não aparecem como próxima
            for p in paths.list_paths(conn, lang=lang):
                full = paths.get_path(conn, p["id"])
                for ls in full["lessons"]:
                    if ls["n"] == full["current"] or not matches(request, ls["title"]):
                        continue
                    ready = ls["status"] == "ready" and ls["reading"]
                    out.append(
                        _option(
                            "read" if ready else "prepare", "progressive", lang,
                            verb=tr("Ler") if ready else tr("Preparar e ler"), title=ls["title"], context=p["title"],
                            why=tr("Uma lição do seu percurso sobre o assunto pedido."),
                            minutes=(2 + 3) * STEP_MINUTES + (0 if ready else BUILD_MINUTES), score=3.5,
                            action=({"type": "session", "topic_id": ls["topic_id"]} if ready
                                    else {"type": "lesson", "path_id": p["id"], "lesson": ls["n"]}),
                            needs_model=not ready,
                        )  # fmt: skip
                    )
        for t in topics.values():  # um tema pedido que ainda está sendo montado
            if t["kind"] == "phenomenon" and t["status"] in ("new", "building") and matches(request, t["title"], t["request"]):
                out.append(
                    _option(
                        "open_topic", "explore", lang, verb=tr("Acompanhar a montagem"), title=t["title"],
                        why=tr("O tema está sendo montado a partir dos livros."), minutes=BUILD_MINUTES, score=3.0,
                        action={"type": "open_topic", "topic_id": t["id"]},
                    )  # fmt: skip
                )
        if found:
            near[lang] = found["score"]
            out += _meaning_options(conn, lang, found, everything, [o for o in out if o["language"]["code"] == lang], mode)
    for o in out:
        o["fit"] = _fit(o, minutes) + rnd.uniform(0, 0.2)
    out.sort(key=lambda o: -o["fit"])
    # o tema novo vai para a língua do que já existe; senão, para uma cujas gramáticas tratam do
    # assunto no sumário (com a surpresa, sorteada entre elas); senão, com o índice de todas as
    # línguas, para a dos livros mais próximos do pedido; senão, para uma sorteada
    hits = {code: toc_hits(conn, code, request) for code in ([out[0]["language"]["code"]] if out else langs)}
    with_hits = [code for code, h in hits.items() if h]
    by_meaning = not out and not with_hits and len(langs) > 1 and len(near) == len(langs)
    if out:
        lang = out[0]["language"]["code"]
    elif by_meaning:
        lang = max(near, key=near.get)
    else:
        lang = rnd.choice(with_hits or langs)
    hit = (hits.get(lang) or [None])[0]
    exists = {o["kind"] for o in out} & {"investigate", "practice", "resume", "open_topic"}
    if mode != "progressive" or not out:
        name = in_text(language(lang)["name"])
        why = [tr("Ainda não há tema sobre isso em {language}.", language=name) if not exists else tr("Um tema novo.")]
        if hit:
            why.append(tr("O sumário de uma gramática da língua trata disso."))
        elif by_meaning:
            why.append(tr("Pelo significado, são os livros desta língua que mais tratam disso."))
        why.append(tr("O tutor monta a partir dos livros (alguns minutos, na fila)."))
        new = _option(
            "new_topic", "explore", lang, verb=tr("Montar e investigar"), title=request.strip(),
            context=f"{hit['book']}, p. {hit['page']}" if hit else "",
            why=" ".join(why),
            minutes=3 * STEP_MINUTES + BUILD_MINUTES, score=0,
            action={"type": "topic", "lang": lang, "request": request.strip()}, needs_model=True,
        )  # fmt: skip
        if mode == "progressive":
            new["why"] = tr("Nenhuma lição dos seus percursos trata disso; o tema será de exploração.") + " " + new["why"]
        out.append(new)
    return out


# ---------------------------------------------------------------- plano


def plan(conn: sqlite3.Connection, *, lang: str | None = None, mode: str | None = None, minutes: int = 10,
         request: str = "", seed: int | None = None, model: bool = True) -> dict:  # fmt: skip
    """As opções para a sessão, da mais indicada à menos indicada. `model`: há um modelo real para
    montar temas e preparar lições (sem ele, essas opções vêm bloqueadas, no fim)."""
    rnd = random.Random(seed)
    minutes = min(DURATIONS, key=lambda d: abs(d - minutes))
    mode = mode if mode in MODES else None
    request = (request or "").strip()
    ready = ready_languages(conn)
    langs = [lang] if lang else ready
    surprise = not lang
    if surprise:
        rnd.shuffle(langs)

    if not langs:
        options = []
    elif request:
        # com a surpresa, o que já existe em alguma língua; senão, um tema novo numa língua sorteada
        options = _request_options(conn, langs, request, minutes=minutes, mode=mode, rnd=rnd)
    else:
        per_lang = [language_options(conn, code, minutes=minutes, mode=mode, rnd=rnd) for code in langs]
        if not model:  # sem modelo, as línguas com algo pronto primeiro
            per_lang.sort(key=lambda opts: all(o["needs_model"] for o in opts))
        options = []
        for i in range(max((len(x) for x in per_lang), default=0)):
            options += [x[i] for x in per_lang if i < len(x)]  # com a surpresa, alterna as línguas

    for o in options:
        o["blocked"] = (
            tr("Montar temas e preparar lições exige um modelo real (Configurações).") if o["needs_model"] and not model else None
        )
        o.pop("score", None)
        o.pop("fit", None)
    options.sort(key=lambda o: o["blocked"] is not None)  # estável: a ordem se mantém entre as liberadas
    return {
        "lang": lang,
        "surprise": surprise,
        "mode": mode,
        "minutes": minutes,
        "request": request,
        "languages": ready,
        "options": options[:MAX_OPTIONS],
    }
