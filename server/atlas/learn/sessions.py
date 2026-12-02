"""A investigação de um tema (ou a leitura de uma lição) como sessão guardada no servidor.

A sessão nasce quando o estudante abre a atividade e guarda cada passo na hora: as pistas
abertas, a resposta (antes de o tutor ser chamado), o retorno do tutor e, na leitura, as glosas
consultadas, as linhas lidas em voz alta (learn/speaking.py) e as escritas de ouvido no ditado
(learn/lesson_audio.py). Recarregar a página, fechar a aba ou pausar não perde nada; a sessão
continua de onde parou. Há no máximo uma sessão ativa por tema.

Modos: discovery (investigação socrática de um fenômeno: observação, teste, síntese) e reading
(leitura dos textos de uma lição de um percurso: o assunto do texto, perguntas de compreensão,
uma tarefa de escrita; ver learn/lessons.py).

Estados: active (respondendo) → closing (o balanço está na fila, learn/closing.py) → closed.
A atividade é copiada para a sessão no começo, para que reconstruir o tema não mude as etapas
de uma investigação em andamento. As hipóteses entram na memória (attempts) quando são escritas.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from ..ai.prompts import Datum, TutorRequest
from . import closing, exercises, lessons, memory, paths, support
from .topics import get_topic, language, list_units, prompt_name
from ..i18n import N_, tr, trn
from .support import support_label

PENDING_SECONDS = 300  # sem retorno do tutor depois disso, a resposta fica sem retorno
NO_REPLY = N_("O tutor não respondeu a tempo; a sua resposta ficou guardada.")
MAX_LOOKUPS = 200
_WORD_EDGE = ".,;:!?()[]«»“”\"'…–—"


class NotActive(Exception):
    """A sessão já foi encerrada (ou está sendo): não aceita mais respostas."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


@contextmanager
def _write(conn: sqlite3.Connection):
    """Leitura e escrita da sessão numa transação só (duas abas não se atropelam)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def _row(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not row:
        raise LookupError(tr("Sessão não encontrada"))
    return row


def _where(texts: list[dict], q: dict) -> str:
    """A pista de uma pergunta de compreensão: onde reler."""
    t = texts[q["text"]] if q.get("text") is not None and q["text"] < len(texts) else texts[0]
    lines = q.get("lines") or []
    nums = ", ".join(str(i + 1) for i in lines)
    if len(texts) > 1:
        if not nums:
            return tr("Releia “{title}”.", title=t["title"])
        return trn("Releia “{title}”, linha {lines}.", "Releia “{title}”, linhas {lines}.", len(lines),
                   title=t["title"], lines=nums)
    if not nums:
        return tr("Releia o texto.")
    return trn("Releia o texto, linha {lines}.", "Releia o texto, linhas {lines}.", len(lines), lines=nums)


def _reading_labels(act: dict, support: str) -> dict:
    """Os nomes das etapas, o enunciado da leitura e as pistas de uma leitura: são do Isogloss (não
    do tutor), refeitos na língua da interface também na cópia guardada na sessão."""
    texts, n = act.get("texts") or [], 0
    for st in act.get("steps") or []:
        if st.get("kind") == "read":
            st["title"] = tr("Leitura")
            st["instruction"] = tr(
                "Leia o texto. Toque numa palavra para ver a glosa e no número de uma linha para ver a tradução. "
                "Depois, em {language} e em poucas linhas: do que o texto trata?",
                language=support,
            )
        elif st.get("kind") == "question":
            n += 1
            st["title"] = tr("Compreensão {n}", n=n)
            if texts:
                st["hints"] = [_where(texts, st)]
        elif st.get("kind") == "write":
            st["title"] = tr("Escrita")
    return act


def _reading_activity(topic: dict, support: str) -> dict | None:
    """A leitura da lição como sessão: o assunto do texto, as perguntas e a escrita."""
    content = topic.get("reading")
    if not content or not content.get("texts"):
        return None
    texts = content["texts"]
    steps = [{"kind": "read", "hints": [], "unit_ids": []}]
    for q in content.get("questions") or []:
        steps.append({"kind": "question", "instruction": q["question"], "answer": q["answer"], "text": q["text"],
                      "lines": q["lines"], "unit_ids": []})  # fmt: skip
    w = content.get("writing") or {}
    words = w.get("words") or []
    # as palavras pedidas fazem parte do enunciado (não são pista)
    steps.append({"kind": "write", "instruction": w.get("instruction") or "", "hints": [], "words": words,
                  "unit_ids": []})  # fmt: skip
    return _reading_labels({"kind": "reading", "texts": texts, "steps": steps}, support)


def _activity(topic: dict, support: str) -> dict | None:
    """A atividade como o estudante a verá: a leitura de uma lição, ou a descoberta de um tema
    (sem os exemplos ocultados). `support`: a língua de apoio, dita na língua da interface."""
    if topic.get("kind") == "lesson":
        return _reading_activity(topic, support)
    disc = topic.get("discovery")
    if not disc or not disc.get("steps"):
        return None
    hidden = {u["id"] for u in topic["units"] if u["hidden"]}
    steps = [st | {"unit_ids": [i for i in st.get("unit_ids") or [] if i not in hidden]} for st in disc["steps"]]
    return disc | {"steps": _hints_without_answers(steps, topic["units"], topic["lang"])}


def _hints_without_answers(steps: list[dict], units: list[dict], lang: str) -> list[dict]:
    """Uma pista não entrega a previsão: no teste, o estudante vê as formas relacionadas e prevê
    as do livro, e a pista que traz uma dessas formas ("o plural de yawm é ʼayyām") sai, em
    qualquer etapa. A conferência é a mesma da resposta (closing.py): se a pista, dada como
    resposta, contaria como previsão certa, ela entrega a resposta."""
    by_id = {u["id"]: u for u in units}
    answers = []
    for st in steps:
        shown = [by_id[i] for i in st.get("unit_ids") or [] if i in by_id]
        if st.get("kind") == "test" and shown and all((u["related"] or {}).get("text") for u in shown):
            answers += shown
    if not answers:
        return steps
    return [
        st | {"hints": [h for h in st["hints"] if not any(exercises.heard_matches(h, u, lang) for u in answers)]}
        if st.get("hints") else st
        for st in steps
    ]


def _datum_text(u: dict) -> str:
    """A forma como o tutor a recebe: texto, transliteração e a forma relacionada."""
    parts = [u["text"]]
    if u.get("translit") and u["translit"] != u["text"]:
        parts.append(f"({u['translit']})")
    rel = u.get("related") or {}
    if rel.get("text"):
        rt = rel.get("translit")
        parts.append(f"— {rel.get('label') or 'forma de base'}: {rel['text']}" + (f" ({rt})" if rt and rt != rel["text"] else ""))
    return " ".join(parts)


# ---------------------------------------------------------------- leitura

def _active_row(conn: sqlite3.Connection, topic_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sessions WHERE topic_id = ? AND status = 'active' ORDER BY started_at DESC LIMIT 1",
        (topic_id,),
    ).fetchone()


def active_id(conn: sqlite3.Connection, topic_id: int) -> str | None:
    row = _active_row(conn, topic_id)
    return row["id"] if row else None


def active_brief(conn: sqlite3.Connection, topic_id: int) -> dict | None:
    """A investigação em andamento do tema (para a página do tema), ou None."""
    row = _active_row(conn, topic_id)
    return brief(row) if row else None


def brief(row: sqlite3.Row) -> dict:
    act = json.loads(row["activity"]) if row["activity"] else {}
    steps = act.get("steps") or []
    return {
        "id": row["id"],
        "status": row["status"],
        "step_index": row["step_index"],
        "step_count": len(steps),
        "answer_count": len(json.loads(row["answers"])),
        "started_at": row["started_at"],
        "updated_at": row["updated_at"],
    }


def _topic_ref(conn: sqlite3.Connection, r: sqlite3.Row) -> dict:
    return {"id": r["topic_id"], "title": support.title(conn, r["topic_id"], r["title"]), "language": language(r["lang"]), "kind": r["kind"],
            "path_id": r["path_id"], "lesson": r["lesson"]}  # fmt: skip


_SELECT = ("SELECT s.*, t.title, t.lang, t.kind, t.path_id, t.lesson FROM sessions s "
           "JOIN topics t ON t.id = s.topic_id")  # fmt: skip


def list_active(conn: sqlite3.Connection, *, lang: str | None = None) -> list[dict]:
    """Sessões em andamento (investigações e leituras), as mais recentes primeiro."""
    sql, params = _SELECT + " WHERE s.status = 'active'", []
    if lang:
        sql += " AND t.lang = ?"
        params.append(lang)
    rows = conn.execute(sql + " ORDER BY s.updated_at DESC", params).fetchall()
    return [brief(r) | {"mode": r["mode"], "topic": _topic_ref(conn, r)} for r in rows]


def get_session(conn: sqlite3.Connection, session_id: str) -> dict | None:
    from .. import jobs  # importação tardia: jobs registra tarefas que usam este módulo

    r = conn.execute(_SELECT + " WHERE s.id = ?", (session_id,)).fetchone()
    if not r:
        return None
    answers = json.loads(r["answers"])
    now = datetime.now(timezone.utc)
    for a in answers:
        if a.get("pending") and (now - datetime.fromisoformat(a["at"])).total_seconds() > PENDING_SECONDS:
            a.pop("pending")
            a["failed"] = tr(NO_REPLY)
    activity = texts = tracks = book = line_audio = points = None
    d = support.topic_strings(conn, r["topic_id"])
    if r["status"] == "active" and r["activity"]:
        act = support.localize_reading(d, json.loads(r["activity"]))
        if r["mode"] == "reading":
            act = _reading_labels(act, support_label(conn))
        units = {u["id"]: u for u in list_units(conn, r["topic_id"], include_hidden=True)}
        activity = [
            {k: st.get(k) for k in ("kind", "title", "instruction")}
            | ({"words": st["words"]} if st.get("words") else {})
            | {"hints": st.get("hints") or [], "units": [units[i] for i in st.get("unit_ids") or [] if i in units]}
            for st in act["steps"]
        ]
        if r["mode"] == "reading":
            texts = act.get("texts") or []
            src = paths.lesson_pages(conn, r["topic_id"])
            tracks = paths.lesson_tracks(conn, src["material_id"], src["lesson"])
            shown = sorted({ln["page"] for t in texts for ln in t["lines"]})
            labels = dict(conn.execute(
                f"SELECT page, label FROM pages WHERE material_id = ? AND page IN ({','.join('?' * len(shown))})",
                (src["material_id"], *shown),
            ).fetchall()) if shown else {}  # fmt: skip
            # o número impresso de cada página dos textos (como nas fontes do tutor)
            book = {"id": src["material_id"], "title": src["book"], "labels": {p: lb for p, lb in labels.items() if lb}}
            line_audio = _line_audio(conn, r["topic_id"], texts)
            points = _points(conn, r["topic_id"])
    return brief(r) | {
        "topic": _topic_ref(conn, r),
        "mode": r["mode"],
        "texts": texts,  # leitura: os textos da lição, linha a linha, com página e tradução do tutor
        "tracks": tracks,  # leitura: as faixas do curso ligadas à lição
        "book": book,  # leitura: o livro do percurso (para abrir as páginas)
        "lookups": json.loads(r["lookups"]),
        "spoken": json.loads(r["spoken"]),  # leitura: a última leitura em voz alta de cada linha
        "audio": line_audio,  # leitura: o trecho da gravação de cada linha e o estado da preparação
        "dictation": json.loads(r["dictation"]),  # leitura: a última tentativa de ditado de cada linha
        "points": points,  # leitura: os pontos da lição (gramática, usos, pronúncia) e o estado da busca
        "ended_at": r["ended_at"],
        "hints": r["hints"],
        "minutes": r["minutes"],  # a duração escolhida ao começar (configuração da sessão), ou None
        "answers": answers,
        "activity": activity,
        "steps": support.localize_steps(d, json.loads(r["steps"])) if r["steps"] else None,  # as etapas como o balanço as leu
        "summary": support.localize_summary(support.session_strings(conn, session_id), json.loads(r["summary"]))
        if r["summary"] else None,
        "model": r["model"],
        "error": r["error"],
        "job": jobs.latest(conn, "closing", session_id=session_id) if r["status"] == "closing" else None,
        "next": closing.next_step(conn, r["topic_id"]) if r["status"] != "active" else None,
    }


def _line_audio(conn: sqlite3.Connection, topic_id: int, texts: list[dict]) -> dict:
    """Os trechos da gravação das linhas da leitura e o estado da preparação do áudio."""
    from .. import jobs  # importação tardia: jobs registra tarefas que usam este módulo
    from ..config import get_settings
    from . import lesson_audio

    return lesson_audio.for_texts(conn, topic_id, texts) | {
        "status": lesson_audio.status(conn, get_settings().library_root, topic_id),
        "job": jobs.latest(conn, "lesson_audio", topic_id=topic_id),
    }


def _points(conn: sqlite3.Connection, topic_id: int) -> dict:
    """Os pontos da lição e o estado da busca (feita na preparação, ou depois, na fila)."""
    from .. import jobs
    from . import lesson_points

    return {
        "items": lesson_points.for_lesson(conn, topic_id),
        "checked": lesson_points.checked(conn, topic_id),
        "job": jobs.latest(conn, "lesson_points", topic_id=topic_id),
    }


# ---------------------------------------------------------------- escrita

def start(
    conn: sqlite3.Connection, topic_id: int, *, session_id: str | None = None, minutes: int | None = None
) -> dict:
    """Começa a investigação do tema (ou a leitura da lição), ou devolve a que está em andamento.
    `minutes`: a duração escolhida na configuração da sessão (vale também para a retomada)."""
    topic = get_topic(conn, topic_id)
    if not topic:
        raise LookupError(tr("Tema não encontrado"))
    if current := active_id(conn, topic_id):
        if minutes:
            with conn:
                conn.execute("UPDATE sessions SET minutes = ? WHERE id = ?", (minutes, current))
        return get_session(conn, current)
    act = _activity(topic, support_label(conn))
    if not act:
        raise ValueError(
            tr("A lição ainda não tem texto de leitura") if topic["kind"] == "lesson" else tr("O tema ainda não tem uma investigação")
        )
    sid, now = session_id or str(uuid.uuid4()), _now()
    mode = "reading" if topic["kind"] == "lesson" else "discovery"
    with conn:
        conn.execute(
            "INSERT INTO sessions (id, topic_id, mode, status, started_at, updated_at, activity, minutes) "
            "VALUES (?, ?, ?, 'active', ?, ?, ?, ?)",
            (sid, topic_id, mode, now, now, json.dumps(act, ensure_ascii=False), minutes),
        )
    paths.touch(conn, topic_id)
    return get_session(conn, sid)


def _open_row(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
    row = _row(conn, session_id)
    if row["status"] != "active":
        raise NotActive(tr("A investigação já foi encerrada"))
    return row


def open_hint(conn: sqlite3.Connection, session_id: str) -> None:
    """Abre a próxima pista da etapa atual (as pistas abertas entram no balanço)."""
    with _write(conn):
        row = _open_row(conn, session_id)
        steps = json.loads(row["activity"])["steps"]
        i = row["step_index"]
        available = len(steps[i].get("hints") or []) if i < len(steps) else 0
        conn.execute(
            "UPDATE sessions SET hints = ?, updated_at = ? WHERE id = ?",
            (min(row["hints"] + 1, available), _now(), session_id),
        )


def record_answer(
    conn: sqlite3.Connection, session_id: str, step: int, answer: str
) -> TutorRequest | lessons.ReadingTurn | None:
    """Guarda a resposta e passa à etapa seguinte; devolve o pedido ao tutor (None se a etapa já
    tinha sido respondida, por um clique duplo ou um reenvio)."""
    answer = _clean(answer, 2000)
    with _write(conn):
        row = _open_row(conn, session_id)
        answers = json.loads(row["answers"])
        if any(a["step"] == step for a in answers):
            return None
        act = json.loads(row["activity"])
        steps = act["steps"]
        if step != row["step_index"] or not 0 <= step < len(steps) or steps[step].get("kind") == "synthesis":
            raise ValueError(tr("Esta etapa não está aberta para resposta"))
        if not answer:
            raise ValueError(tr("Escreva a resposta"))
        answers.append({"step": step, "answer": answer, "hints": row["hints"], "tutor": None, "failed": None,
                        "sources": [], "pending": True, "at": _now()})  # fmt: skip
        conn.execute(
            "UPDATE sessions SET answers = ?, step_index = ?, hints = 0, updated_at = ? WHERE id = ?",
            (json.dumps(answers, ensure_ascii=False), step + 1, _now(), session_id),
        )
    if row["mode"] == "reading":
        kind = "writing" if steps[step]["kind"] == "write" else "reading"
        memory.record_attempt(
            conn, topic_id=row["topic_id"], unit_id=None, exercise=kind, answer=answer, correct=None,
            session=session_id, mode="reading",
        )  # fmt: skip
        return lessons.reading_turn(conn, row["topic_id"], act, step, answer)
    memory.record_attempt(
        conn, topic_id=row["topic_id"], unit_id=None, exercise="discovery", answer=answer, correct=None,
        session=session_id, mode="discovery",
    )  # fmt: skip

    topic = get_topic(conn, row["topic_id"])
    units = {u["id"]: u for u in topic["units"]}
    st = steps[step]
    shown = [units[i] for i in st.get("unit_ids") or [] if i in units]
    return TutorRequest(
        language=prompt_name(topic["lang"]),
        topic=topic["title"],
        stepIndex=step,
        stepCount=len(steps),
        instruction=st.get("instruction"),
        data=[Datum(text=_datum_text(u), gloss=u.get("gloss"), translation=u.get("translation")) for u in shown],
        userAnswer=answer,
        topicId=topic["id"],
    )


def set_tutor(
    conn: sqlite3.Connection, session_id: str, step: int, *,
    text: str | None = None, sources: list[dict] = (), failed: str | None = None,
) -> None:  # fmt: skip
    """Guarda o retorno do tutor (ou a falha) à resposta de uma etapa."""
    with _write(conn):
        row = _row(conn, session_id)
        answers = json.loads(row["answers"])
        for a in answers:
            if a["step"] == step:
                a.pop("pending", None)
                a.update(tutor=text, failed=failed, sources=list(sources))
        conn.execute(
            "UPDATE sessions SET answers = ?, updated_at = ? WHERE id = ?",
            (json.dumps(answers, ensure_ascii=False), _now(), session_id),
        )


def lookup_context(conn: sqlite3.Connection, session_id: str, text: int, line: int, word: str) -> dict:
    """O que a glosa de uma palavra precisa: a frase em que ela está e a glosa já conhecida
    (do vocabulário do livro ou de uma consulta anterior), se houver."""
    row = _open_row(conn, session_id)
    if row["mode"] != "reading":
        raise ValueError(tr("Glosas só na leitura de uma lição"))
    texts = json.loads(row["activity"]).get("texts") or []
    if not 0 <= text < len(texts) or not 0 <= line < len(texts[text]["lines"]):
        raise ValueError(tr("Linha não encontrada"))
    ln = texts[text]["lines"][line]
    word = _clean(word, 80).strip(_WORD_EDGE)
    lang = conn.execute("SELECT lang FROM topics WHERE id = ?", (row["topic_id"],)).fetchone()["lang"]
    if not word or not lessons.word_key(word, lang):
        raise ValueError(tr("Escolha uma palavra do texto"))
    return {
        "topic_id": row["topic_id"], "word": word, "key": lessons.word_key(word, lang), "line": ln["text"],
        "translation": ln.get("translation"), "language": prompt_name(lang),
        "found": lessons.find_gloss(conn, row["topic_id"], lang, word),
    }  # fmt: skip


def add_lookup(conn: sqlite3.Connection, session_id: str, gloss: dict) -> None:
    """Guarda a palavra consultada (uma vez por palavra) para o balanço."""
    with _write(conn):
        row = _open_row(conn, session_id)
        looked = json.loads(row["lookups"])
        key = gloss.get("key") or gloss["word"].casefold()
        if any((g.get("key") or g["word"].casefold()) == key for g in looked) or len(looked) >= MAX_LOOKUPS:
            return
        looked.append({k: gloss.get(k) for k in ("word", "key", "source", "form", "translation")} | {"at": _now()})
        conn.execute(
            "UPDATE sessions SET lookups = ?, updated_at = ? WHERE id = ?",
            (json.dumps(looked, ensure_ascii=False), _now(), session_id),
        )


def request_close(conn: sqlite3.Connection, session_id: str) -> str:
    """Encerra a investigação: "closing" (o balanço vem a seguir), "discarded" (nada foi
    respondido, lido em voz alta nem escrito no ditado: a sessão é apagada) ou o estado em que ela
    já estava."""
    with _write(conn):
        row = _row(conn, session_id)
        if row["status"] != "active":
            return row["status"]
        if not any(json.loads(row[k]) for k in ("answers", "spoken", "dictation")):
            conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            return "discarded"
        conn.execute("UPDATE sessions SET status = 'closing', updated_at = ? WHERE id = ?", (_now(), session_id))
    return "closing"
