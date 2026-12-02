"""Encerramento de uma investigação: o balanço da sessão, com evidências e correções.

Ao concluir (ou interromper) uma atividade de descoberta, o tutor lê o que o estudante escreveu
em cada etapa, as pistas que ele abriu antes de responder e a análise dos livros, e separa:
- discoveries: o que a sessão trabalhou do fenômeno;
- demonstrated: o que o estudante formulou com as próprias palavras (com a etapa; "com pista"
  quando ele abriu pistas naquela etapa, o que é conferido aqui e não pelo modelo);
  na etapa de previsão, cada forma do livro é conferida aqui na resposta (`checked`), e o
  modelo recebe o resultado em vez de julgar sozinho se a previsão acertou;
- introduced: o que apareceu numa pista, no retorno do tutor ou na síntese, mas ele não formulou;
- difficulties: dificuldades que as respostas mostram.
Cada item pode ser corrigido pelo estudante; as correções ficam guardadas e voltam ao tutor nos
próximos balanços e retornos do tema. Sem modelo configurado (ou se ele falhar), a sessão fica
registrada sem interpretação.

O balanço lê a sessão guardada (learn/sessions.py) e roda como tarefa em segundo plano
(atlas/tasks.py); as hipóteses já entraram na memória quando foram escritas. O balanço não conta
como evidência de domínio: a memória continua vindo dos exercícios.

A leitura de uma lição (modo reading) tem o mesmo balanço, com outro prompt: o modelo recebe o
texto, as perguntas com a resposta esperada, a escrita e as glosas consultadas; o que veio de uma
glosa entra em "apresentado" (via glosa).
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from ..ai.errors import ProviderError
from . import exercises, memory, paths, prompts, support
from . import reading_prompts as rp
from .topics import get_topic, prompt_name
from ..i18n import tr

AsyncJson = Callable[[str, str, dict], Awaitable[dict]]

GROUPS = ("discoveries", "demonstrated", "introduced", "difficulties")
VIA = ("pista", "tutor", "síntese", "glosa")
MAX_ITEMS = 4
MAX_CORRECTIONS = 6
_PUNCT = re.compile(r"[^\w\s]+", re.UNICODE)
_CASE = re.compile(r"(un|an|in|u|a|i)$")  # terminação de caso na transliteração árabe (kibārun → kibār)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(value, limit: int = 400) -> str:
    return " ".join(str(value or "").split())[:limit]


def _form(u: dict) -> dict:
    return {
        "text": u["text"],
        "translit": u["translit"] if u["translit"] and u["translit"] != u["text"] else None,
        "related": u["related"],
        "translation": u["translation"],
    }


def _attested(u: dict, units: dict[int, dict]) -> list[dict]:
    """A forma da etapa e as outras que o tema traz para a mesma base: baḥr dá biḥār e buḥūr, e
    prever qualquer uma delas é prever o que o livro diz."""
    rel = u["related"] or {}
    same = [
        o for o in units.values()
        if o["id"] != u["id"] and not o.get("hidden") and (o["related"] or {}).get("text") == rel.get("text")
        and (o["related"] or {}).get("label") == rel.get("label")
    ]  # fmt: skip
    return [u, *same]


def _check(answer: str, u: dict, units: dict[int, dict], lang: str) -> dict:
    """Uma previsão conferida com o livro: a forma prevista, quando ele a traz, ou a da etapa."""
    hit = next((o for o in _attested(u, units) if exercises.heard_matches(answer, o, lang)), None)
    v = hit or u
    return {"text": v["text"], "translit": _form(v)["translit"], "base": (u["related"] or {}).get("text") or "", "found": hit is not None}


def _steps(disc: list[dict], units: dict[int, dict], lang: str, given: list[dict]) -> list[dict]:
    """As etapas respondidas, com o contexto que o estudante viu (da atividade da sessão)."""
    out = []
    for g in given:
        i, answer = g.get("step"), _clean(g.get("answer"), 2000)
        if not isinstance(i, int) or not 0 <= i < len(disc) or not answer:
            continue
        st = disc[i]
        hints_seen = max(0, min(int(g.get("hints") or 0), len(st.get("hints") or [])))
        shown = [units[u] for u in st.get("unit_ids") or [] if u in units]
        # previsão (como na tela): o estudante viu as formas relacionadas e previu as do livro
        predict = st.get("kind") == "test" and shown and all((u["related"] or {}).get("text") for u in shown)
        checked = [_check(answer, u, units, lang) for u in shown] if predict else None
        out.append(
            {
                "index": i,
                "kind": st.get("kind"),
                "title": st.get("title") or f"Etapa {i + 1}",
                "instruction": (st.get("instruction") or "")
                + (f" Palavras pedidas: {', '.join(st['words'])}." if st.get("words") else ""),
                "forms": [_form(u) for u in shown],
                "checked": checked,
                "hints": (st.get("hints") or [])[:hints_seen],
                "expected": st.get("answer") if st.get("kind") == "question" else None,
                "answer": answer,
                "tutor": _clean(g.get("tutor"), 2000) or None,
            }
        )
    return out


def _norm(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", unicodedata.normalize("NFC", text).casefold()).split())


def _quoted(quote: str, answer: str) -> bool:
    """O trecho citado está na resposta (ignorando caixa, pontuação e espaços)?"""
    q = _norm(quote)
    return len(q) >= 3 and q in _norm(answer)


def _validate(data: dict, steps: list[dict], saw_synthesis: bool) -> dict:
    by_index = {s["index"]: s for s in steps}

    def text_of(v) -> str:
        return _clean(v.get("text") if isinstance(v, dict) else v)

    out: dict[str, list[dict]] = {g: [] for g in GROUPS}
    # previsões de formas: conferidas aqui (o modelo não as julga)
    predicted = {s["index"] for s in steps if s.get("checked")}
    for s in steps:
        for c in s.get("checked") or []:
            form = c["text"] + (f" ({c['translit']})" if c.get("translit") else "")
            base = c.get("base") or ""
            if c["found"]:
                out["demonstrated"].append(
                    {"text": tr("Você previu {form} a partir de {base}, como no livro.", form=form, base=base)
                     if base else tr("Você previu {form}, como no livro.", form=form),
                     "step": s["index"], "aided": bool(s["hints"]), "checked": True}
                )  # fmt: skip
            else:
                out["difficulties"].append(
                    {"text": tr("Para {base}, o livro traz {form}; a sua previsão foi outra.", base=base, form=form)
                     if base else tr("O livro traz {form}; a sua previsão foi outra.", form=form), "checked": True}
                )  # fmt: skip
    for v in data.get("discoveries") or []:
        if t := text_of(v):
            out["discoveries"].append({"text": t})
    for v in data.get("demonstrated") or []:
        t, step = text_of(v), v.get("step") if isinstance(v, dict) else None
        idx = step - 1 if isinstance(step, int) else None  # no prompt as etapas contam de 1
        if not t or idx not in by_index or idx in predicted:
            continue
        quote = _clean(v.get("quote"), 300).strip(" \"'“”«»…")
        if _quoted(quote, by_index[idx]["answer"]):
            out["demonstrated"].append({"text": t, "step": idx, "quote": quote, "aided": bool(by_index[idx]["hints"])})
        else:
            # sem as palavras do estudante, a ideia veio de outro lugar: apresentada, não formulada
            out["introduced"].append({"text": t, "via": "tutor"})
    for v in data.get("introduced") or []:
        via = _clean(v.get("via") if isinstance(v, dict) else "").lower()
        via = via if via in VIA else "tutor"
        if via == "síntese" and not saw_synthesis:
            continue  # o estudante não chegou a ver a síntese
        if t := text_of(v):
            out["introduced"].append({"text": t, "via": via})
    # formas já conferidas com o livro: uma dificuldade do modelo que as cite repete a conferida
    # (previsão errada) ou a contradiz (previsão certa)
    checked_forms = {
        f
        for s in steps
        for c in s.get("checked") or []
        for f in (_norm(c["text"]), _norm(_CASE.sub("", c.get("translit") or "")))
        if len(f) >= 3
    }
    for v in data.get("difficulties") or []:
        t = text_of(v)
        if t and not any(f in _norm(t) for f in checked_forms):
            out["difficulties"].append({"text": t})
    caps = {"demonstrated": MAX_ITEMS + 3, "difficulties": MAX_ITEMS + 3}  # cabem as previsões conferidas
    return {g: items[: caps.get(g, MAX_ITEMS)] for g, items in out.items()}


def corrections(conn: sqlite3.Connection, topic_id: int, limit: int = MAX_CORRECTIONS) -> list[dict]:
    """Correções do estudante aos balanços do tema, das mais recentes para as mais antigas."""
    out = []
    rows = conn.execute(
        "SELECT summary FROM sessions WHERE topic_id = ? AND summary IS NOT NULL ORDER BY ended_at DESC",
        (topic_id,),
    )
    for r in rows:
        summary = json.loads(r["summary"])
        for g in GROUPS:
            out += [{"claim": it["text"], "correction": it["correction"]} for it in summary.get(g, []) if it.get("correction")]
        if len(out) >= limit:
            break
    return out[:limit]


def goals(conn: sqlite3.Connection, lang: str) -> str:
    row = conn.execute("SELECT goals FROM lang_profiles WHERE lang = ?", (lang,)).fetchone()
    return row["goals"] if row else ""


def _prepare(conn: sqlite3.Connection, session_id: str) -> dict | None:
    """O que o balanço lê de uma sessão em encerramento; None se ela não está em encerramento."""
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not row or row["status"] != "closing":
        return None
    topic = get_topic(conn, row["topic_id"])
    disc = json.loads(row["activity"]) if row["activity"] else topic.get("discovery") or {}
    given = [
        {"step": a["step"], "answer": a["answer"], "hints": a.get("hints") or 0,
         "tutor": None if a.get("failed") else a.get("tutor")}
        for a in json.loads(row["answers"])
    ]  # fmt: skip
    steps = _steps(disc.get("steps") or [], {u["id"]: u for u in topic["units"]}, topic["lang"], given)
    asked = [i for i, s in enumerate(disc.get("steps") or []) if s.get("kind") != "synthesis"]
    reading = row["mode"] == "reading"  # a leitura não tem síntese
    saw_synthesis = not reading and bool(asked) and all(i in {s["index"] for s in steps} for i in asked)
    return {"topic": topic, "disc": disc, "steps": steps, "saw_synthesis": saw_synthesis, "mode": row["mode"],
            "lookups": json.loads(row["lookups"]), "spoken": json.loads(row["spoken"]),
            "dictation": json.loads(row["dictation"])}  # fmt: skip


def _save(conn: sqlite3.Connection, session_id: str, steps: list[dict], summary: dict | None,
          model: str | None, error: str | None) -> None:  # fmt: skip
    with conn:
        conn.execute(
            "UPDATE sessions SET status = 'closed', ended_at = ?, steps = ?, summary = ?, summary_lang = ?, model = ?, "
            "error = ? WHERE id = ? AND status = 'closing'",
            (_now(), json.dumps(steps, ensure_ascii=False), json.dumps(summary, ensure_ascii=False) if summary else None,
             support.support_lang(conn) if summary else None, model if summary else None, error, session_id),
        )  # fmt: skip


def finalize(conn: sqlite3.Connection, session_id: str, *, error: str | None = None) -> None:
    """Encerra sem interpretação (sem modelo configurado, ou o balanço parou): a sessão fica
    registrada com as respostas."""
    if p := _prepare(conn, session_id):
        _save(conn, session_id, p["steps"], None, None, error)


async def summarize(
    conn: sqlite3.Connection, session_id: str, *, llm: AsyncJson | None = None, model_label: str | None = None
) -> None:
    """O balanço do tutor (a tarefa "closing"). Refazer uma sessão já encerrada não faz nada."""
    p = _prepare(conn, session_id)
    if p is None:
        return
    topic, disc, steps = p["topic"], p["disc"], p["steps"]
    summary, error = None, None
    # a leitura só em voz alta ou só com ditado (sem respostas escritas) também tem balanço: as
    # palavras não entendidas, as que escaparam no ditado
    if llm is not None and (steps or p["spoken"] or p["dictation"]):
        synth = next((s for s in disc.get("steps") or [] if s.get("kind") == "synthesis"), None)
        if p["mode"] == "reading":
            system = rp.READING_CLOSING_SYSTEM
            user = rp.reading_closing_user(
                language=prompt_name(topic["lang"]), lesson_title=topic["title"], texts=disc.get("texts") or [],
                steps=steps, lookups=p["lookups"], spoken=p["spoken"], dictation=p["dictation"],
                corrections=corrections(conn, topic["id"]), goals=goals(conn, topic["lang"]),
            )  # fmt: skip
        else:
            system = prompts.CLOSING_SYSTEM
            user = prompts.closing_user(
                prompt_name(topic["lang"]), topic["title"], disc.get("concept") or "", steps,
                (synth or {}).get("instruction") or topic.get("summary") or "", p["saw_synthesis"],
                corrections(conn, topic["id"]), goals(conn, topic["lang"]),
            )  # fmt: skip
        try:
            data = await llm(system, user, prompts.CLOSING_SCHEMA)
            summary = _validate(data, steps, p["saw_synthesis"])
            if not steps:
                # só leitura em voz alta ou ditado: nada veio do tutor nem de pistas (glosas, se houve consulta)
                summary["introduced"] = [i for i in summary["introduced"] if i["via"] == "glosa" and p["lookups"]]
        except ProviderError as e:
            error = str(e)
    _save(conn, session_id, steps, summary, model_label, error)


def _next_lesson(conn: sqlite3.Connection, topic_id: int) -> dict | None:
    """A lição seguinte do percurso (para a sugestão depois de uma leitura), ou None."""
    t = conn.execute("SELECT path_id, lesson FROM topics WHERE id = ?", (topic_id,)).fetchone()
    if not t or not t["path_id"]:
        return None
    p = paths.get_path(conn, t["path_id"])
    nxt = next((x for x in p["lessons"] if x["n"] > t["lesson"]), None) if p else None
    if not nxt:
        return None
    return {"path_id": p["id"], "n": nxt["n"], "title": nxt["title"], "topic_id": nxt["topic_id"],
            "status": nxt["status"], "reading": nxt["reading"]}  # fmt: skip


def next_step(conn: sqlite3.Connection, topic_id: int) -> dict:
    """Sugestão de próxima atividade, a partir do estado do tema na memória (numa lição, também
    a lição seguinte do percurso)."""
    m = memory.topic_memory(conn, topic_id)
    lesson = _next_lesson(conn, topic_id)
    if m["due"]:
        kind = "review"
    elif m["state"] in ("presented", "aided") and m["counts"]["units"]:
        kind = "practice"
    elif lesson:
        kind = "lesson"
    elif m["state"] == "demonstrated":
        kind = "wait"
    else:
        kind = "expand"
    return {"kind": kind, "state": m["state"], "due": m["due"], "next_due": m["next_due"], "lesson": lesson,
            "missing": max(0, m["need"] - m["counts"]["demonstrated"] - m["counts"]["retrieved"])}  # fmt: skip


def correct(conn: sqlite3.Connection, session_id: str, group: str, index: int, text: str) -> dict | None:
    """Guarda (ou apaga, com texto vazio) a correção do estudante a um item do balanço."""
    row = conn.execute("SELECT summary FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if not row:
        return None
    summary = json.loads(row["summary"]) if row["summary"] else None
    if not summary or group not in GROUPS or not 0 <= index < len(summary.get(group, [])):
        raise ValueError(tr("Item do balanço não encontrado"))
    item = summary[group][index]
    if text := _clean(text, 600):
        item["correction"] = text
    else:
        item.pop("correction", None)
    with conn:
        conn.execute(
            "UPDATE sessions SET summary = ? WHERE id = ?", (json.dumps(summary, ensure_ascii=False), session_id)
        )
    from .sessions import get_session  # importação tardia: sessions usa este módulo

    return get_session(conn, session_id)


def brief(conn: sqlite3.Connection, session_ids: list[str]) -> dict[str, dict]:
    """Resumo dos balanços para o mapa de aprendizagem: id → contagem por grupo."""
    if not session_ids:
        return {}
    q = ",".join("?" * len(session_ids))
    out = {}
    for r in conn.execute(f"SELECT id, summary FROM sessions WHERE id IN ({q})", session_ids):
        s = json.loads(r["summary"]) if r["summary"] else {}
        out[r["id"]] = {g: len(s.get(g, [])) for g in GROUPS} | {
            "corrected": sum(1 for g in GROUPS for it in s.get(g, []) if it.get("correction"))
        }
    return out
