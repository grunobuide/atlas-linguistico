"""Perfil de uma língua: temas, competências observadas, sessões, objetivos e materiais.

Nada de nível global: cada competência mostra só as respostas que a sustentam (quantas, de
primeira, com pista, a rever, quando foi a última), e cada tema tem o seu estado na memória.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from . import closing, memory, paths
from . import sessions as sessions_mod  # "sessions" já nomeia o histórico, abaixo
from .topics import language, list_topics
from ..catalog.study import study_langs
from ..i18n import N_, tr

# exercício → competência (do mais analítico ao mais receptivo)
SKILLS = (
    ("analysis", N_("Análise"), N_("Hipóteses nas investigações e classificação dos exemplos por traço.")),
    ("forms", N_("Formas"), N_("Produzir por escrito a forma pedida: a partir da forma relacionada ou do significado.")),
    ("listening", N_("Escuta"), N_("Reconhecer a forma no trecho da gravação do curso e escrever de ouvido as "
                                  "linhas das lições (ditado).")),
    ("meaning", N_("Significado"), N_("Reconhecer o que a forma significa.")),
    ("reading", N_("Leitura"), N_("Compreensão dos textos das lições: respostas abertas, comentadas pelo tutor.")),
    ("writing", N_("Escrita"), N_("Frases escritas nas lições, com o retorno do tutor.")),
    ("speaking", N_("Fala"), N_("Dizer as formas em voz alta nos exercícios e ler as linhas das lições; conta o que o "
                               "reconhecedor de fala local entendeu, um indício de pronúncia.")),
)  # fmt: skip
SKILL_OF = {
    "discovery": "analysis", "feature": "analysis", "transform": "forms", "recall": "forms", "listen": "listening",
    "meaning": "meaning", "reading": "reading", "writing": "writing", "speaking": "speaking",
    "dictation": "listening",
}  # fmt: skip
SESSIONS_SHOWN = 15


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def skills(conn: sqlite3.Connection, lang: str) -> list[dict]:
    """Respostas da língua por competência; só as finais (com nota) e as hipóteses."""
    rows = conn.execute(
        f"""SELECT a.exercise, a.grade, a.unit_id, a.topic_id, a.session, a.created_at, a.spoken, a.correct
            FROM attempts a JOIN topics t ON t.id = a.topic_id
            WHERE t.lang = ? AND (a.grade IS NOT NULL OR a.exercise IN ({",".join("?" * len(memory.OPEN))}))""",
        (lang, *memory.OPEN),
    ).fetchall()
    acc = {
        key: {"key": key, "label": tr(label), "desc": tr(desc), "answers": 0, "first": 0, "hint": 0, "wrong": 0,
              "units": set(), "topics": set(), "sessions": set(), "hypotheses": 0, "recognized": 0,
              "last_at": None}
        for key, label, desc in SKILLS
    }  # fmt: skip
    for r in rows:
        # resposta dita em voz alta: conta para a fala (a forma escrita fica com "Formas")
        s = acc["speaking" if r["spoken"] else SKILL_OF.get(r["exercise"].split(":")[0], "meaning")]
        s["topics"].add(r["topic_id"])
        s["last_at"] = max(s["last_at"] or "", r["created_at"])
        if r["exercise"] in memory.OPEN:
            s["hypotheses"] += 1  # respostas abertas: hipóteses, compreensão, escrita, linhas lidas
            s["recognized"] += r["correct"] == 1  # linha lida com quase todas as palavras entendidas
            if r["session"]:
                s["sessions"].add(r["session"])
            continue
        s["answers"] += 1
        s["units"].add(r["unit_id"])
        s["first" if r["grade"] == 3 else "hint" if r["grade"] == 2 else "wrong"] += 1
    out = []
    for s in acc.values():
        out.append(s | {"units": len(s["units"]), "topics": len(s["topics"]), "sessions": len(s["sessions"])})
    return out


def materials(conn: sqlite3.Connection, lang: str) -> dict:
    row = conn.execute(
        """SELECT COUNT(*) AS total,
                  COALESCE(SUM(text_pages > 0), 0) AS with_text,
                  COALESCE(SUM(has_audio OR kind = 'audio'), 0) AS with_audio
           FROM materials WHERE lang = ? AND duplicate_of IS NULL AND category != 'catalogo'""",
        (lang,),
    ).fetchone()
    used = [
        dict(r)
        for r in conn.execute(
            """SELECT m.id, m.title, m.has_audio, COUNT(u.id) AS units,
                      COUNT(DISTINCT u.topic_id) AS topics, MIN(u.page) AS first_page
               FROM units u JOIN topics t ON t.id = u.topic_id JOIN materials m ON m.id = u.material_id
               WHERE t.lang = ? AND u.hidden = 0
               GROUP BY m.id ORDER BY units DESC, m.title LIMIT 8""",
            (lang,),
        )
    ]
    return dict(row) | {"used": used}


def sessions(topics: list[dict]) -> list[dict]:
    """Sessões de todos os temas da língua, as mais recentes primeiro."""
    out = []
    for t in topics:
        for s in t["memory"]["sessions"] if t.get("memory") else []:
            out.append(s | {"topic_id": t["id"], "topic_title": t["title"]})
    out.sort(key=lambda s: s["started_at"], reverse=True)
    return out[:SESSIONS_SHOWN]


def resume(topics: list[dict], active: list[dict] = ()) -> list[dict]:
    """Temas para retomar ou aprofundar, do mais urgente ao menos urgente: primeiro as
    investigações em andamento."""
    out = [
        {"topic_id": a["topic"]["id"], "title": a["topic"]["title"], "kind": "continue", "session_id": a["id"],
         "mode": a["mode"], "step": a["step_index"] + 1, "steps": a["step_count"], "order": -1}
        for a in active
    ]  # fmt: skip
    going = {a["topic"]["id"] for a in active}
    for t in topics:
        m = t.get("memory")
        if not m or t["id"] in going:
            continue
        if m["due"]:
            out.append({"topic_id": t["id"], "title": t["title"], "kind": "review", "due": m["due"], "order": 0})
        elif m["state"] in ("presented", "aided"):
            if t.get("kind") == "lesson" and (m["state"] == "presented" or not m["counts"]["units"]):
                continue  # lição ainda não praticada: quem a sugere é o percurso
            missing = max(0, m["need"] - m["counts"]["demonstrated"] - m["counts"]["retrieved"])
            kind = "investigate" if m["state"] == "presented" and not m["sessions"] else "practice"
            out.append({"topic_id": t["id"], "title": t["title"], "kind": kind, "missing": missing, "order": 1})
        elif m["state"] == "demonstrated" and m["next_due"]:
            out.append({"topic_id": t["id"], "title": t["title"], "kind": "wait", "next_due": m["next_due"], "order": 2})
    out.sort(key=lambda x: x["order"])
    return out


def profile(conn: sqlite3.Connection, lang: str) -> dict:
    topics = list_topics(conn, lang, lessons=True)
    for t in topics:
        t["memory"] = memory.topic_memory(conn, t["id"]) if t["status"] in ("ready", "building") else None
    return {
        "language": language(lang),
        "goals": closing.goals(conn, lang),
        "paths": paths.list_paths(conn, lang=lang),
        "topics": [
            {k: t[k] for k in ("id", "title", "status", "units", "books", "practiced_at")}
            | ({"state": t["memory"]["state"], "counts": t["memory"]["counts"], "due": t["memory"]["due"],
                "next_due": t["memory"]["next_due"]} if t["memory"] else {})  # fmt: skip
            for t in topics
            if t["kind"] != "lesson"  # as lições aparecem nos percursos
        ],
        "skills": skills(conn, lang),
        "sessions": sessions(topics),
        "resume": resume(topics, sessions_mod.list_active(conn, lang=lang)),
        "materials": materials(conn, lang),
    }


def set_goals(conn: sqlite3.Connection, lang: str, goals: str) -> str:
    text = "\n".join(" ".join(line.split()) for line in goals.strip().splitlines()).strip()[:2000]
    with conn:
        conn.execute(
            """INSERT INTO lang_profiles (lang, goals, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(lang) DO UPDATE SET goals = excluded.goals, updated_at = excluded.updated_at""",
            (lang, text, _now()),
        )
    return text


def languages(conn: sqlite3.Connection) -> list[dict]:
    """Línguas com temas ou objetivos: as "suas" línguas."""
    rows = conn.execute(
        """SELECT lang, COUNT(*) AS topics, MAX(updated_at) AS updated_at FROM topics
             WHERE kind = 'phenomenon' GROUP BY lang
           UNION ALL SELECT lang, 0, updated_at FROM paths
           UNION ALL SELECT lang, 0, updated_at FROM lang_profiles WHERE goals <> ''"""
    ).fetchall()
    by: dict[str, dict] = {}
    for r in rows:
        cur = by.setdefault(r["lang"], {"language": language(r["lang"]), "topics": 0, "updated_at": ""})
        cur["topics"] += r["topics"]
        cur["updated_at"] = max(cur["updated_at"], r["updated_at"] or "")
    for code in study_langs(conn):  # as escolhidas no assistente, mesmo antes do primeiro tema
        by.setdefault(code, {"language": language(code), "topics": 0, "updated_at": ""})
    return sorted(by.values(), key=lambda x: x["updated_at"], reverse=True)
