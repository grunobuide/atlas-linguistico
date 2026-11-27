"""Memória pedagógica: cartões de revisão por exemplo, estado de cada tema e as evidências.

Tudo deriva da tabela `attempts` (as respostas do estudante); `cards` é um cache reconstruível.

Estados de um tema (do mais fraco ao mais forte), sempre com as sessões que os sustentam:
- presented: o tema foi montado e apresentado, sem respostas ainda;
- aided: houve hipóteses ou exercícios, mas ainda sem acertos independentes suficientes;
- demonstrated: pelo menos EVIDENCE_MIN exemplos acertados de primeira, sem pista;
- retrieved: pelo menos EVIDENCE_MIN exemplos acertados de primeira depois de um intervalo
  de RETRIEVAL_DAYS ou mais desde a resposta anterior ao mesmo exemplo.
Só contam como evidência do fenômeno os exercícios do fenômeno (formar a forma, classificar
por traço); o de significado conta só quando o tema não tem outros. Numa lição de percurso, o
vocabulário é o conteúdo: todos os exercícios contam. As respostas abertas (hipóteses de uma
investigação, compreensão e escrita de uma leitura) mostram prática com auxílio, nunca domínio.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone

from . import fsrs, support
from .topics import language

RETRIEVAL_DAYS = 1.0
EVIDENCE_MIN = 3
SESSIONS_SHOWN = 12
STATES = ("presented", "aided", "demonstrated", "retrieved")
OPEN = ("discovery", "reading", "writing", "speaking", "dictation")  # respostas abertas, sem nota (a leitura
# em voz alta e o ditado são conferidos pelo código, mas são prática com auxílio, não domínio: as linhas
# dos textos não são exemplos do tema)
WRITTEN = ("transform", "listen", "recall")  # o primeiro erro dá pista (nova tentativa)


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def grade_for(exercise: str, correct: bool, try_n: int, give_up: bool = False) -> int | None:
    """Nota FSRS de uma resposta; None quando ainda cabe nova tentativa (primeiro erro com pista)."""
    if correct:
        return fsrs.GOOD if try_n <= 1 else fsrs.HARD
    if give_up or exercise not in WRITTEN or try_n >= 2:
        return fsrs.AGAIN
    return None


# ---------------------------------------------------------------- cartões


def _load_card(conn: sqlite3.Connection, unit_id: int) -> fsrs.Card | None:
    r = conn.execute("SELECT * FROM cards WHERE unit_id = ?", (unit_id,)).fetchone()
    if not r:
        return None
    return fsrs.Card(
        stability=r["stability"], difficulty=r["difficulty"], reps=r["reps"], lapses=r["lapses"],
        last_review=_parse(r["last_review"]), due=_parse(r["due"]),
    )  # fmt: skip


def _save_card(conn: sqlite3.Connection, unit_id: int, topic_id: int, c: fsrs.Card) -> None:
    conn.execute(
        """INSERT INTO cards (unit_id, topic_id, stability, difficulty, reps, lapses, last_review, due)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(unit_id) DO UPDATE SET stability = excluded.stability,
             difficulty = excluded.difficulty, reps = excluded.reps, lapses = excluded.lapses,
             last_review = excluded.last_review, due = excluded.due""",
        (unit_id, topic_id, c.stability, c.difficulty, c.reps, c.lapses, _iso(c.last_review), _iso(c.due)),
    )


def record_attempt(
    conn: sqlite3.Connection,
    *,
    topic_id: int,
    unit_id: int | None,
    exercise: str,
    answer: str,
    correct: bool | None,
    try_n: int = 1,
    grade: int | None = None,
    session: str | None = None,
    mode: str = "practice",
    spoken: bool = False,
    now: datetime | None = None,
) -> fsrs.Card | None:
    """Registra uma resposta; com nota, atualiza o cartão do exemplo e o devolve.
    `spoken`: dita em voz alta (o reconhecedor de fala transcreveu), não escrita."""
    now = now or now_utc()
    card = _load_card(conn, unit_id) if unit_id and grade else None
    elapsed = (now - card.last_review).total_seconds() / 86400 if card else None
    with conn:
        conn.execute(
            "INSERT INTO attempts (topic_id, unit_id, exercise, answer, correct, try_n, created_at, "
            "session, mode, grade, elapsed_days, spoken) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                topic_id, unit_id, exercise, (answer or "")[:2000],
                None if correct is None else int(correct), try_n, _iso(now),
                (session or "")[:64] or None, mode, grade, elapsed, int(spoken),
            ),
        )  # fmt: skip
        if unit_id and grade:
            card = fsrs.review(card, grade, now)
            _save_card(conn, unit_id, topic_id, card)
            return card
    return None


def rebuild_cards(conn: sqlite3.Connection) -> int:
    """Recalcula todos os cartões (e os intervalos das respostas) a partir das respostas."""
    cards: dict[int, fsrs.Card] = {}
    topic_of: dict[int, int] = {}
    with conn:
        rows = conn.execute(
            "SELECT id, topic_id, unit_id, grade, created_at FROM attempts "
            "WHERE unit_id IS NOT NULL AND grade IS NOT NULL ORDER BY created_at, id"
        ).fetchall()
        for r in rows:
            at = _parse(r["created_at"])
            prev = cards.get(r["unit_id"])
            elapsed = (at - prev.last_review).total_seconds() / 86400 if prev else None
            conn.execute("UPDATE attempts SET elapsed_days = ? WHERE id = ?", (elapsed, r["id"]))
            cards[r["unit_id"]] = fsrs.review(prev, r["grade"], at)
            topic_of[r["unit_id"]] = r["topic_id"]
        conn.execute("DELETE FROM cards")
        for unit_id, c in cards.items():
            _save_card(conn, unit_id, topic_of[unit_id], c)
    return len(cards)


def due_cards(
    conn: sqlite3.Connection, *, lang: str | None = None, kind: str | None = None, limit: int = 20,
    now: datetime | None = None,
) -> list[sqlite3.Row]:  # fmt: skip
    """Exemplos com revisão vencida, os mais atrasados primeiro (ocultos e temas em montagem saem);
    `kind`: só os dos temas de exploração ("phenomenon") ou só os das lições ("lesson")."""
    where, params = ["c.due <= ?", "u.hidden = 0", "t.status = 'ready'"], [_iso(now or now_utc())]
    if lang:
        where.append("t.lang = ?")
        params.append(lang)
    if kind:
        where.append("t.kind = ?")
        params.append(kind)
    return conn.execute(
        f"""SELECT c.unit_id, c.topic_id, c.due FROM cards c
            JOIN units u ON u.id = c.unit_id JOIN topics t ON t.id = c.topic_id
            WHERE {" AND ".join(where)} ORDER BY c.due LIMIT ?""",
        [*params, limit],
    ).fetchall()


# ---------------------------------------------------------------- mapa de aprendizagem


def _evidence_kinds(conn: sqlite3.Connection, topic_id: int) -> set[str] | None:
    """Exercícios que contam como evidência do fenômeno; None = todos (tema sem outros)."""
    t = conn.execute("SELECT features FROM topics WHERE id = ?", (topic_id,)).fetchone()
    has_features = bool(json.loads(t["features"])) if t else False
    paired = conn.execute(
        "SELECT 1 FROM units WHERE topic_id = ? AND hidden = 0 AND related IS NOT NULL "
        "AND json_extract(related, '$.text') <> '' LIMIT 1",
        (topic_id,),
    ).fetchone()
    return {"transform", "feature"} if paired or has_features else None


def _counts_as_evidence(exercise: str, kinds: set[str] | None) -> bool:
    return kinds is None or exercise.split(":")[0] in kinds


def topic_memory(conn: sqlite3.Connection, topic_id: int, now: datetime | None = None) -> dict:
    """Estado do tema, níveis por exemplo e sessões que sustentam a avaliação."""
    now = now or now_utc()
    t = conn.execute("SELECT id, lang, title, status FROM topics WHERE id = ?", (topic_id,)).fetchone()
    lang = language(t["lang"])
    units = {
        r["id"]: r
        for r in conn.execute("SELECT id, text, translit FROM units WHERE topic_id = ? AND hidden = 0", (topic_id,))
    }
    kinds = _evidence_kinds(conn, topic_id)
    attempts = conn.execute(
        "SELECT * FROM attempts WHERE topic_id = ? ORDER BY created_at, id", (topic_id,)
    ).fetchall()

    level: dict[int, str] = {}
    last_grade: dict[int, int] = {}
    sessions: dict[str, dict] = {}
    rank = {"practiced": 1, "demonstrated": 2, "retrieved": 3}
    for a in attempts:
        key = a["session"] or f"{a['mode']}:{a['created_at'][:10]}"
        s = sessions.setdefault(
            key,
            {"id": key, "mode": a["mode"], "started_at": a["created_at"], "items": [], "hypotheses": [],
             "read_aloud": 0, "dictated": 0, "counts": {"first": 0, "hint": 0, "wrong": 0, "retrieved": 0}},
        )  # fmt: skip
        if a["exercise"] == "speaking":
            s["read_aloud"] += 1  # linhas lidas em voz alta (o que foi ouvido não é hipótese)
            continue
        if a["exercise"] == "dictation":
            s["dictated"] += 1  # linhas escritas de ouvido
            continue
        if a["exercise"] in OPEN:
            if a["answer"]:
                s["hypotheses"].append(a["answer"])
            continue
        uid, g = a["unit_id"], a["grade"]
        if g is None or uid not in units:
            continue
        evidence = _counts_as_evidence(a["exercise"], kinds)
        retrieved = g == fsrs.GOOD and evidence and (a["elapsed_days"] or 0) >= RETRIEVAL_DAYS
        lvl = "retrieved" if retrieved else "demonstrated" if g == fsrs.GOOD and evidence else "practiced"
        if rank[lvl] > rank.get(level.get(uid, ""), 0):
            level[uid] = lvl
        last_grade[uid] = g
        s["counts"]["first" if g == fsrs.GOOD else "hint" if g == fsrs.HARD else "wrong"] += 1
        s["counts"]["retrieved"] += retrieved
        s["items"].append(
            {"unit_id": uid, "text": units[uid]["text"], "exercise": a["exercise"].split(":")[0],
             "grade": g, "retrieved": retrieved, "spoken": bool(a["spoken"])}
        )  # fmt: skip

    counts = {
        "units": len(units),
        "retrieved": sum(1 for v in level.values() if v == "retrieved"),
        "demonstrated": sum(1 for v in level.values() if v == "demonstrated"),
        "practiced": sum(1 for v in level.values() if v == "practiced"),
    }
    counts["untouched"] = counts["units"] - counts["retrieved"] - counts["demonstrated"] - counts["practiced"]
    need = min(EVIDENCE_MIN, max(1, counts["units"]))
    if counts["retrieved"] >= need:
        state = "retrieved"
    elif counts["retrieved"] + counts["demonstrated"] >= need:
        state = "demonstrated"
    elif level or any(s["hypotheses"] or s["read_aloud"] or s["dictated"] for s in sessions.values()):
        state = "aided"
    else:
        state = "presented"

    due_rows = conn.execute(
        "SELECT c.due FROM cards c JOIN units u ON u.id = c.unit_id "
        "WHERE c.topic_id = ? AND u.hidden = 0 ORDER BY c.due",
        (topic_id,),
    ).fetchall()
    due_now = sum(1 for r in due_rows if _parse(r["due"]) <= now)
    upcoming = next((r["due"] for r in due_rows if _parse(r["due"]) > now), None)
    shown = sorted(sessions.values(), key=lambda s: s["started_at"], reverse=True)[:SESSIONS_SHOWN]
    # investigações: as encerradas têm balanço (closing.py); a ativa pode ser retomada (sessions.py)
    status = dict(conn.execute("SELECT id, status FROM sessions WHERE topic_id = ?", (topic_id,)).fetchall())
    for s in shown:
        s["closed"] = status.get(s["id"]) in ("closing", "closed")
        s["active"] = status.get(s["id"]) == "active"
    return {
        "topic_id": topic_id,
        "title": support.title(conn, topic_id, t["title"]),
        "status": t["status"],
        "language": lang,
        "state": state,
        "counts": counts,
        "need": need,
        "to_review": sorted(uid for uid, g in last_grade.items() if g < fsrs.GOOD),
        "unit_levels": level,
        "due": due_now,
        "next_due": upcoming,
        "sessions": shown,
    }


def overview(conn: sqlite3.Connection, *, lang: str | None = None, now: datetime | None = None) -> dict:
    now = now or now_utc()
    # lições entram no mapa quando têm respostas (as preparadas e ainda não lidas, não)
    sql, params = (
        "SELECT id FROM topics t WHERE status IN ('ready', 'building') AND (t.kind = 'phenomenon' "
        "OR EXISTS (SELECT 1 FROM attempts a WHERE a.topic_id = t.id))",
        [],
    )
    if lang:
        sql += " AND lang = ?"
        params.append(lang)
    topics = [topic_memory(conn, r["id"], now) for r in conn.execute(sql + " ORDER BY updated_at DESC", params)]
    by_lang: dict[str, list[dict]] = defaultdict(list)
    for t in topics:
        by_lang[t["language"]["code"]].append(t)
    upcoming = sorted(t["next_due"] for t in topics if t["next_due"])
    return {
        "due": sum(t["due"] for t in topics),
        "next_due": upcoming[0] if upcoming else None,
        "languages": [
            {"language": items[0]["language"], "topics": items} for items in by_lang.values()
        ],
    }
