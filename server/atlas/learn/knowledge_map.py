"""Mapa de conhecimento: o território explorado em cada língua e o que está perto, como um atlas.

Nós (`kind`):
- topic: os temas de exploração, e os passos de um percurso de tema que ainda não viraram tema;
- lesson: as lições de um livro de curso seguido: as preparadas, as anteriores a elas e a seguinte
  (as outras ficam contadas no grupo, em `more`);
- point: os pontos de uma lição (gramática, usos, pronúncia). O ponto que virou tema de exploração
  é o próprio tema: a lição leva a ele;
- skill: as competências do perfil da língua (learn/profile.py).

Ligações (de → para, "leva a") são só as que o código já conhece: os passos de um percurso de tema,
em ordem (base → tema → extensão); a ordem das lições de um livro; a lição e os seus pontos. As
competências não têm ligações: o painel mostra os temas em que foram exercitadas.

Cada nó fica em um grupo (um percurso de tema, um livro de curso, os outros temas da língua, as
competências). Um tema que está em mais de um lugar aparece uma vez, no primeiro grupo que o
alcança (os percursos de tema, depois os livros, depois os temas soltos), e as ligações dos outros
grupos chegam a ele de lá.

O estado vem da memória (learn/memory.py): apresentado, praticado com auxílio, demonstrado,
recuperado após intervalo. "nearby" é o que está perto e ainda não foi visto: um passo ou uma lição
ainda não montados, um ponto de uma lição não lida, uma competência sem respostas. A competência
segue a regra dos temas sobre as respostas de todos os temas da língua: EVIDENCE_MIN exemplos de
primeira, sem pista (demonstrada), ou de primeira depois de um intervalo (recuperada); as
respostas abertas (hipóteses, leitura, escrita, linhas lidas ou ditadas) mostram só prática com
auxílio. Nada bloqueia e nada pontua: todo nó abre, e o estudante começa por onde quiser.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict

from . import fsrs, memory, paths, profile, support
from .lesson_points import KIND_LABEL
from .topics import language
from ..i18n import tr

NEARBY = "nearby"
FORMS_SHOWN = 3
SESSIONS_SHOWN = 6
TOPICS_SHOWN = 8  # temas em que uma competência foi exercitada, no painel


def _light_sessions(sessions: list[dict]) -> list[dict]:
    """As sessões da memória sem as respostas (o painel mostra as datas e o que cada uma teve)."""
    return [
        {"id": s["id"], "mode": s["mode"], "started_at": s["started_at"], "closed": s.get("closed", False),
         "active": s.get("active", False), "counts": s["counts"], "hypotheses": len(s["hypotheses"]),
         "read_aloud": s["read_aloud"], "dictated": s["dictated"]}
        for s in sessions[:SESSIONS_SHOWN]
    ]  # fmt: skip


class _Map:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.topics = {
            r["id"]: r
            for r in conn.execute("SELECT id, lang, kind, title, status, path_id, lesson, updated_at FROM topics")
        }
        self.nodes: dict[str, dict] = {}
        self.edges: list[dict] = []
        self.groups: list[dict] = []
        self.node_of: dict[int, str] = {}  # tema (ou lição) → nó
        self._mem: dict[int, dict] = {}

    # ------------------------------------------------------------ peças

    def memory(self, topic_id: int) -> dict:
        if topic_id not in self._mem:
            self._mem[topic_id] = memory.topic_memory(self.conn, topic_id)
        return self._mem[topic_id]

    def evidence(self, topic_id: int | None) -> dict:
        """O estado do tema na memória (os não montados estão perto)."""
        t = self.topics.get(topic_id) if topic_id else None
        if not t or t["status"] != "ready":
            return {"state": NEARBY}
        m = self.memory(topic_id)
        return {"state": m["state"], "counts": m["counts"], "need": m["need"], "due": m["due"],
                "next_due": m["next_due"], "sessions": _light_sessions(m["sessions"])}  # fmt: skip

    def forms(self, topic_id: int) -> list[str]:
        return [
            r[0]
            for r in self.conn.execute(
                "SELECT text FROM units WHERE topic_id = ? AND hidden = 0 ORDER BY id LIMIT ?", (topic_id, FORMS_SHOWN)
            )
        ]

    def add(self, node: dict) -> str:
        self.nodes[node["id"]] = node
        return node["id"]

    def link(self, a: str | None, b: str, kind: str) -> None:
        if a and a != b:
            self.edges.append({"from": a, "to": b, "kind": kind})

    def topic(self, topic_id: int, group: str, **extra) -> str:
        """O nó do tema (criado no grupo, se ainda não está em outro)."""
        if nid := self.node_of.get(topic_id):
            return nid
        t = self.topics[topic_id]
        nid = self.add(
            {"id": f"t{topic_id}", "kind": "topic", "lang": t["lang"], "group": group, "topic_id": topic_id,
             "title": support.title(self.conn, topic_id, t["title"]), "status": t["status"],
             "forms": self.forms(topic_id)}
            | self.evidence(topic_id) | extra
        )  # fmt: skip
        self.node_of[topic_id] = nid
        return nid

    def group(self, **g) -> str:
        self.groups.append(g)
        return g["id"]

    # ------------------------------------------------------------ grupos

    def topic_paths(self) -> None:
        for p in self.conn.execute("SELECT * FROM paths WHERE kind = 'topic' ORDER BY updated_at DESC").fetchall():
            steps = self.conn.execute("SELECT * FROM path_steps WHERE path_id = ? ORDER BY n", (p["id"],)).fetchall()
            if not steps:
                continue  # o plano ainda não chegou (ou não deu certo): o tema de origem fica solto
            d = support.path_strings(self.conn, p["id"])
            gid = self.group(id=f"p{p['id']}", lang=p["lang"], kind="path", path_id=p["id"],
                             title=support.localize_text(d, p["title"]))  # fmt: skip
            prev = None
            for s in steps:
                extra = {"path_id": p["id"], "step": s["n"], "role": s["role"],
                         "origin": bool(s["topic_id"]) and s["topic_id"] == p["topic_id"]}  # fmt: skip
                if s["topic_id"] in self.topics:
                    nid = self.topic(s["topic_id"], gid, **extra)
                else:
                    nid = self.add(
                        {"id": f"s{p['id']}.{s['n']}", "kind": "topic", "lang": p["lang"], "group": gid,
                         "title": support.localize_text(d, s["title"]), "why": support.localize_text(d, s["why"]),
                         "status": None, "forms": [], "state": NEARBY} | extra
                    )  # fmt: skip
                self.link(prev, nid, "step")
                prev = nid

    def courses(self) -> None:
        rows = self.conn.execute(
            "SELECT p.*, m.title AS book FROM paths p JOIN materials m ON m.id = p.material_id "
            "WHERE p.kind = 'course' ORDER BY p.updated_at DESC"
        ).fetchall()
        for p in rows:
            lm = paths.lesson_map(self.conn, p["material_id"])
            if not lm:
                continue
            numbers = list(lm)
            lesson_topics = {t["lesson"]: tid for tid, t in self.topics.items() if t["path_id"] == p["id"]}
            prepared = [i for i, n in enumerate(numbers) if n in lesson_topics]
            shown = numbers[: (max(prepared) + 2) if prepared else 1]  # até a seguinte à última preparada
            titles = paths.section_titles(self.conn, p["material_id"], {n: lm[n] for n in shown})
            read = dict(
                self.conn.execute(
                    """SELECT t.lesson, COUNT(*) FROM sessions s JOIN topics t ON t.id = s.topic_id
                       WHERE t.path_id = ? AND s.mode = 'reading' AND s.status IN ('closing', 'closed')
                       GROUP BY t.lesson""",
                    (p["id"],),
                ).fetchall()
            )
            gid = self.group(id=f"c{p['id']}", lang=p["lang"], kind="course", path_id=p["id"], title=p["book"],
                             lessons=len(numbers), more=len(numbers) - len(shown))  # fmt: skip
            prev = None
            for n in shown:
                tid = lesson_topics.get(n)
                t = self.topics.get(tid) if tid else None
                nid = self.add(
                    {"id": f"l{p['id']}.{n}", "kind": "lesson", "lang": p["lang"], "group": gid, "path_id": p["id"],
                     "lesson": n, "topic_id": tid, "status": t["status"] if t else None, "read": read.get(n, 0),
                     "title": support.title(self.conn, tid, t["title"]) if t else paths.lesson_title(n, titles.get(n)),
                     "forms": []}
                    | self.evidence(tid)
                )  # fmt: skip
                if tid:
                    self.node_of[tid] = nid
                self.link(prev, nid, "order")
                prev = nid
                if tid:
                    self.points(tid, nid, gid, p["id"], p["lang"], bool(read.get(n)))

    def points(self, lesson_topic: int, lesson_node: str, gid: str, path_id: int, lang: str, read: bool) -> None:
        d = support.topic_strings(self.conn, lesson_topic)
        for r in self.conn.execute("SELECT * FROM lesson_points WHERE topic_id = ? ORDER BY n", (lesson_topic,)):
            ptid = r["point_topic_id"]
            if ptid in self.topics and self.topics[ptid]["kind"] == "phenomenon":
                self.link(lesson_node, self.topic(ptid, gid, point=True), "point")
                continue
            examples = json.loads(r["examples"] or "[]")
            nid = self.add(
                {"id": f"q{lesson_topic}.{r['n']}", "kind": "point", "lang": lang, "group": gid,
                 "lesson_topic": lesson_topic, "path_id": path_id, "n": r["n"], "point_kind": r["kind"],
                 "kind_label": tr(KIND_LABEL[r["kind"]]) if r["kind"] in KIND_LABEL else r["kind"],
                 "title": support.localize_text(d, r["title"]), "heading": r["heading"],
                 "summary": support.localize_text(d, r["summary"]),
                 "forms": [ex["text"] for ex in examples[:FORMS_SHOWN] if ex.get("text")],
                 # um ponto da lição lida foi apresentado com ela; o de uma lição ainda não lida está perto
                 "state": "presented" if read else NEARBY}
            )  # fmt: skip
            self.link(lesson_node, nid, "point")

    def loose_topics(self) -> None:
        by_lang: dict[str, list[int]] = defaultdict(list)
        for tid, t in sorted(self.topics.items(), key=lambda kv: kv[1]["updated_at"], reverse=True):
            if t["kind"] == "phenomenon" and tid not in self.node_of:
                by_lang[t["lang"]].append(tid)
        for lang, ids in by_lang.items():
            gid = self.group(id=f"o.{lang}", lang=lang, kind="topics")
            for tid in ids:
                self.topic(tid, gid)

    def skills(self, lang: str) -> None:
        rows = self.conn.execute(
            f"""SELECT a.exercise, a.grade, a.unit_id, a.topic_id, a.elapsed_days, a.spoken, a.created_at
                FROM attempts a JOIN topics t ON t.id = a.topic_id
                WHERE t.lang = ? AND (a.grade IS NOT NULL OR a.exercise IN ({",".join("?" * len(memory.OPEN))}))""",
            (lang, *memory.OPEN),
        ).fetchall()
        acc = {
            key: {"answers": 0, "first": 0, "hint": 0, "wrong": 0, "open": 0, "shown": set(), "alone": set(),
                  "later": set(), "topics": {}, "last_at": None}
            for key, _label, _desc in profile.SKILLS
        }  # fmt: skip
        for r in rows:
            s = acc["speaking" if r["spoken"] else profile.SKILL_OF.get(r["exercise"].split(":")[0], "meaning")]
            s["topics"][r["topic_id"]] = max(s["topics"].get(r["topic_id"], ""), r["created_at"])
            s["last_at"] = max(s["last_at"] or "", r["created_at"])
            if r["exercise"] in memory.OPEN:
                s["open"] += 1
                continue
            s["answers"] += 1
            s["first" if r["grade"] == fsrs.GOOD else "hint" if r["grade"] == fsrs.HARD else "wrong"] += 1
            if r["grade"] == fsrs.GOOD and r["unit_id"]:
                s["alone"].add(r["unit_id"])
                if (r["elapsed_days"] or 0) >= memory.RETRIEVAL_DAYS:
                    s["later"].add(r["unit_id"])
        gid = self.group(id=f"k.{lang}", lang=lang, kind="skills")
        for key, label, desc in profile.SKILLS:
            s = acc[key]
            if len(s["later"]) >= memory.EVIDENCE_MIN:
                state = "retrieved"
            elif len(s["alone"] | s["later"]) >= memory.EVIDENCE_MIN:
                state = "demonstrated"
            elif s["answers"] or s["open"]:
                state = "aided"
            else:
                state = NEARBY
            recent = sorted(s["topics"], key=lambda tid: s["topics"][tid], reverse=True)
            self.add(
                {"id": f"k.{lang}.{key}", "kind": "skill", "lang": lang, "group": gid, "skill": key,
                 "title": tr(label), "desc": tr(desc), "state": state, "forms": [],
                 "stats": {"answers": s["answers"], "first": s["first"], "hint": s["hint"], "wrong": s["wrong"],
                           "open": s["open"], "alone": len(s["alone"] | s["later"]), "later": len(s["later"]),
                           "topics": len(s["topics"]), "last_at": s["last_at"]},
                 "exercised": [self.node_of[tid] for tid in recent if tid in self.node_of][:TOPICS_SHOWN]}
            )  # fmt: skip


def build(conn: sqlite3.Connection) -> dict:
    """O mapa de todas as línguas: grupos, nós e ligações (o navegador desenha e filtra)."""
    m = _Map(conn)
    m.topic_paths()
    m.courses()
    m.loose_topics()
    langs = [lg["language"]["code"] for lg in profile.languages(conn)]
    present = {n["lang"] for n in m.nodes.values()}
    langs = [c for c in langs if c in present] + sorted(present - set(langs))
    for code in langs:
        m.skills(code)
    order = {code: i for i, code in enumerate(langs)}
    m.groups.sort(key=lambda g: order.get(g["lang"], len(order)))  # estável: a ordem de cada língua fica
    return {
        "languages": [language(code) for code in langs],
        "groups": m.groups,
        "nodes": list(m.nodes.values()),
        "edges": m.edges,
        "evidence_min": memory.EVIDENCE_MIN,
    }
