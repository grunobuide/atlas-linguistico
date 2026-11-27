"""Mapa de conhecimento: os nós (temas, passos, lições, pontos, competências), as ligações que o
código já conhece e os estados vindos da memória."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from atlas.learn import knowledge_map, memory, paths
from tests.test_paths import insert_course

NOW = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)
DAY = "2026-01-01T00:00:00+00:00"


def topic(conn, lang, title, *, status="ready", kind="phenomenon", path_id=None, lesson=None) -> int:
    with conn:
        return conn.execute(
            "INSERT INTO topics (lang, request, title, status, kind, path_id, lesson, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (lang, title, title, status, kind, path_id, lesson, DAY, DAY),
        ).lastrowid


def units(conn, topic_id, texts) -> list[int]:
    with conn:
        return [
            conn.execute(
                "INSERT INTO units (topic_id, text, evidence, created_at) VALUES (?, ?, 'text', ?)", (topic_id, t, DAY)
            ).lastrowid
            for t in texts
        ]


def right(conn, topic_id, unit_ids, at) -> None:
    for uid in unit_ids:
        memory.record_attempt(conn, topic_id=topic_id, unit_id=uid, exercise="transform", answer="x", correct=True,
                              grade=3, session=f"p-{at:%d}", now=at)  # fmt: skip


def topic_path(conn, lang, origin, steps) -> int:
    """Um percurso de tema; `steps`: (papel, título, tema ou None)."""
    with conn:
        pid = conn.execute(
            "INSERT INTO paths (lang, kind, topic_id, title, status, created_at, updated_at) "
            "VALUES (?, 'topic', ?, 'Percurso', 'ready', ?, ?)",
            (lang, origin, DAY, DAY),
        ).lastrowid
        for n, (role, title, tid) in enumerate(steps, 1):
            conn.execute(
                "INSERT INTO path_steps (path_id, n, role, title, request, why, topic_id) VALUES (?, ?, ?, ?, ?, '', ?)",
                (pid, n, role, title, title, tid),
            )
    return pid


def by_id(m):
    return {n["id"]: n for n in m["nodes"]}


def test_the_map_joins_paths_lessons_points_and_skills(conn):
    # árabe: um percurso de tema (um passo ainda sem tema, o tema de origem, um passo em montagem)
    plural = topic(conn, "ara", "Plural fracto")
    later = topic(conn, "ara", "Plural regular", status="new")
    ara_path = topic_path(conn, "ara", plural, [("base", "Raízes e padrões", None), ("tema", "Plural fracto", plural),
                                                 ("extensao", "Plural regular", later)])  # fmt: skip
    dual = topic(conn, "ara", "Dual")  # solto, sem respostas
    ids = units(conn, plural, ["kutub", "buyut", "qulub"])
    right(conn, plural, ids, NOW - timedelta(days=3))
    right(conn, plural, ids, NOW - timedelta(days=1))  # de primeira depois de um intervalo

    # norueguês: um livro de curso com a lição 1 lida; um ponto virou tema (que também abre um percurso)
    cid = paths.create_path(conn, insert_course(conn))
    lesson1 = topic(conn, "nor", "Lição 1 · Pamela og Håkon", kind="lesson", path_id=cid, lesson=1)
    v2 = topic(conn, "nor", "Verbo em segundo lugar")
    nor_path = topic_path(conn, "nor", v2, [("tema", "Verbo em segundo lugar", v2)])
    with conn:
        conn.execute(
            "INSERT INTO sessions (id, topic_id, mode, status, started_at, updated_at, ended_at) "
            "VALUES ('r1', ?, 'reading', 'closed', ?, ?, ?)",
            (lesson1, DAY, DAY, DAY),
        )
        for n, kind, title, ptid in ((0, "grammar", "Verbo em segundo lugar", v2), (1, "use", "Cumprimentos", None)):
            conn.execute(
                "INSERT INTO lesson_points (topic_id, n, kind, heading, title, summary, page, examples, "
                "point_topic_id, created_at) VALUES (?, ?, ?, ?, ?, '', 1, '[{\"text\": \"Hei\", \"page\": 1}]', ?, ?)",
                (lesson1, n, kind, title, title, ptid, DAY),
            )
    memory.record_attempt(conn, topic_id=lesson1, unit_id=None, exercise="reading", answer="Da Inglaterra.",
                          correct=None, session="r1", mode="reading", now=NOW)  # fmt: skip

    m = knowledge_map.build(conn)
    nodes = by_id(m)
    edges = {(e["from"], e["to"], e["kind"]) for e in m["edges"]}
    assert {lg["code"] for lg in m["languages"]} == {"ara", "nor"}

    # o percurso de tema: base → tema → extensão; o que ainda não foi montado está perto
    assert nodes[f"s{ara_path}.1"]["state"] == "nearby" and nodes[f"s{ara_path}.1"]["role"] == "base"
    assert nodes[f"t{plural}"]["state"] == "retrieved" and nodes[f"t{plural}"]["origin"]
    assert nodes[f"t{plural}"]["forms"] == ["kutub", "buyut", "qulub"]
    assert nodes[f"t{later}"]["state"] == "nearby"
    assert {(f"s{ara_path}.1", f"t{plural}", "step"), (f"t{plural}", f"t{later}", "step")} <= edges
    assert nodes[f"t{dual}"]["state"] == "presented" and nodes[f"t{dual}"]["group"] == "o.ara"

    # o livro: a lição preparada e a seguinte (as outras contadas), na ordem
    course = next(g for g in m["groups"] if g["id"] == f"c{cid}")
    assert course["lessons"] == 4 and course["more"] == 2
    assert nodes[f"l{cid}.1"]["state"] == "aided"  # uma resposta aberta da leitura: prática com auxílio
    assert nodes[f"l{cid}.2"]["state"] == "nearby" and nodes[f"l{cid}.2"]["topic_id"] is None
    assert (f"l{cid}.1", f"l{cid}.2", "order") in edges
    # o ponto que virou tema é o tema, no primeiro grupo que o alcançou (o percurso); o outro é ponto
    assert nodes[f"t{v2}"]["group"] == f"p{nor_path}"
    assert (f"l{cid}.1", f"t{v2}", "point") in edges
    point = nodes[f"q{lesson1}.1"]
    assert point["kind"] == "point" and point["state"] == "presented" and point["forms"] == ["Hei"]
    assert sum(1 for n in m["nodes"] if n.get("topic_id") == v2) == 1  # aparece uma vez

    # competências: a mesma regra dos temas, sobre as respostas da língua
    assert nodes["k.ara.forms"]["state"] == "retrieved"
    assert nodes["k.ara.forms"]["exercised"] == [f"t{plural}"]
    assert nodes["k.ara.analysis"]["state"] == "nearby"
    assert nodes["k.nor.reading"]["state"] == "aided"  # respostas abertas nunca demonstram


def test_api_map(api_env):
    from atlas.api import app

    with TestClient(app) as client:
        r = client.get("/api/map")
    assert r.status_code == 200
    assert set(r.json()) == {"languages", "groups", "nodes", "edges", "evidence_min"}
