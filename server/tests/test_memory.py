from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from atlas.learn import exercises, fsrs, memory, sources, topics
from tests.test_learn import FakeModel, extracted  # noqa: F401  (fixture)

T0 = datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc)


def test_fsrs_schedule():
    c = fsrs.review(None, fsrs.GOOD, T0)
    assert c.stability == fsrs.W[2] and (c.due - T0).days == 3 and c.reps == 1
    assert fsrs.review(None, fsrs.AGAIN, T0).due - T0 == fsrs.RELEARN
    assert abs(fsrs.retrievability(10, 10) - fsrs.RETENTION) < 1e-9
    assert abs(fsrs.interval_days(10) - 10) < 1e-6  # com retenção de 90%, intervalo = estabilidade

    later = fsrs.review(c, fsrs.GOOD, c.due)
    assert later.stability > 2 * c.stability and later.due - later.last_review >= timedelta(days=6)
    hard = fsrs.review(c, fsrs.HARD, c.due)
    assert hard.stability < later.stability and hard.difficulty > later.difficulty
    lapse = fsrs.review(later, fsrs.AGAIN, later.due)
    assert lapse.lapses == 1 and lapse.stability < later.stability
    same_day = fsrs.review(c, fsrs.GOOD, T0 + timedelta(hours=1))
    assert same_day.stability > c.stability
    with pytest.raises(ValueError):
        fsrs.review(None, 5, T0)


def test_grade_for():
    assert memory.grade_for("transform", True, 1) == fsrs.GOOD
    assert memory.grade_for("transform", True, 2) == fsrs.HARD
    assert memory.grade_for("transform", False, 1) is None  # ainda cabe a tentativa com pista
    assert memory.grade_for("transform", False, 1, give_up=True) == fsrs.AGAIN
    assert memory.grade_for("meaning", False, 1) == fsrs.AGAIN


@pytest.fixture
def topic(extracted):
    conn = extracted
    tid = topics.create_topic(conn, "nor", "ergatividade")
    topics.build_topic(conn, tid, llm=FakeModel(), model_label="fake")
    units = {u["text"]: u for u in topics.list_units(conn, tid)}
    return conn, tid, units


def _at(monkeypatch, when: datetime) -> None:
    monkeypatch.setattr(memory, "now_utc", lambda: when)


def _answer(conn, tid, unit, exercise, answer, *, key=None, session="s", mode="practice", **kw):
    return exercises.check_answer(
        conn, tid, unit_id=unit["id"], exercise=exercise, key=key, answer=answer, session=session, mode=mode, **kw
    )


def test_memory_states_from_evidence(topic, monkeypatch):
    conn, tid, u = topic
    m = memory.topic_memory(conn, tid, T0)
    assert m["state"] == "presented" and m["counts"]["untouched"] == 4 and m["due"] == 0

    _at(monkeypatch, T0)
    r = _answer(conn, tid, u["Gizonak"], "transform", "gizonak", session="p1")
    assert r["correct"] and r["next_review"].startswith("2026-03-05")  # 3 dias depois
    _answer(conn, tid, u["Txakurrak"], "feature", "ERG", key="caso", session="p1")
    _answer(conn, tid, u["ogia"], "meaning", "a criança", session="p1")  # erro: volta em 10 min
    m = memory.topic_memory(conn, tid, T0)
    assert m["state"] == "aided" and m["counts"]["demonstrated"] == 2 and m["to_review"] == [u["ogia"]["id"]]

    # significado não demonstra o fenômeno quando há exercícios do fenômeno
    _answer(conn, tid, u["Haurra"], "meaning", "a criança", session="p1")
    assert memory.topic_memory(conn, tid, T0)["state"] == "aided"
    _answer(conn, tid, u["Haurra"], "feature", "ABS", key="caso", session="p1")
    m = memory.topic_memory(conn, tid, T0)
    assert m["state"] == "demonstrated" and m["counts"]["practiced"] == 1  # ogia

    # o exemplo errado volta à revisão 10 minutos depois, no exercício mais exigente que tem
    assert exercises.build_review(conn) == []
    _at(monkeypatch, T0 + timedelta(minutes=15))
    review = exercises.build_review(conn)
    assert [ex["unit_id"] for ex in review] == [u["ogia"]["id"]] and review[0]["kind"] == "feature"
    assert review[0]["topic_title"] == "Caso ergativo"

    # quatro dias depois, acertos de primeira contam como recuperação após intervalo
    _at(monkeypatch, T0 + timedelta(days=4))
    due = {ex["unit_id"] for ex in exercises.build_review(conn, n=20)}
    assert {u["Gizonak"]["id"], u["Txakurrak"]["id"], u["Haurra"]["id"], u["ogia"]["id"]} <= due
    _answer(conn, tid, u["Gizonak"], "transform", "Gizonak", session="r1", mode="review")
    _answer(conn, tid, u["Txakurrak"], "feature", "ERG", key="caso", session="r1", mode="review")
    _answer(conn, tid, u["Haurra"], "feature", "ABS", key="caso", session="r1", mode="review")
    m = memory.topic_memory(conn, tid, T0 + timedelta(days=4))
    assert m["state"] == "retrieved" and m["counts"]["retrieved"] == 3
    r1 = m["sessions"][0]
    assert r1["id"] == "r1" and r1["mode"] == "review" and r1["counts"]["retrieved"] == 3
    assert {s["id"] for s in m["sessions"]} == {"p1", "r1"}

    ov = memory.overview(conn, now=T0 + timedelta(days=4))
    assert ov["languages"][0]["topics"][0]["topic_id"] == tid and ov["due"] == 1  # ogia ainda vencido

    # os cartões são derivados das respostas: reconstruir dá o mesmo resultado
    before = [tuple(r) for r in conn.execute("SELECT unit_id, round(stability, 6), due FROM cards ORDER BY unit_id")]
    assert memory.rebuild_cards(conn) == 4
    after = [tuple(r) for r in conn.execute("SELECT unit_id, round(stability, 6), due FROM cards ORDER BY unit_id")]
    assert before == after


def test_give_up_counts_as_error(topic, monkeypatch):
    conn, tid, u = topic
    _at(monkeypatch, T0)
    r = _answer(conn, tid, u["Gizonak"], "transform", "x", try_n=1)
    assert not r["reveal"] and "next_review" not in r
    assert conn.execute("SELECT grade FROM attempts").fetchone()[0] is None
    r = _answer(conn, tid, u["Gizonak"], "transform", "", try_n=2, give_up=True)
    assert r["reveal"] and not r["correct"] and r["expected"]["text"] == "Gizonak"
    assert conn.execute("SELECT grade FROM attempts ORDER BY id DESC").fetchone()[0] == fsrs.AGAIN
    # o exemplo errado volta primeiro na prática
    assert exercises.build_practice(conn, tid, n=4, seed=1)[0]["unit_id"] == u["Gizonak"]["id"]


def test_hypotheses_count_as_aided_practice(topic):
    conn, tid, _ = topic
    exercises.record_open_answer(conn, tid, "-k marca quem faz a ação", session="d1")
    m = memory.topic_memory(conn, tid)
    assert m["state"] == "aided" and m["sessions"][0]["hypotheses"] == ["-k marca quem faz a ação"]


def test_passages_for_the_tutor(topic):
    conn, tid, u = topic
    ps = sources.passages(conn, tid, forms=["Gizonak"], question="por que o ergative leva -k?")
    assert ps and ps[0]["title"] == "Norwegian Step by Step" and "Gizonak" in ps[0]["text"]
    assert ps[0]["page"] == u["Gizonak"]["source"]["page"]
    assert len({p["page"] for p in ps}) == len(ps) <= 3
    assert set(sources.public(ps)[0]) == {"material_id", "title", "origin", "page", "label"}
    assert sources._terms("Por que o plural de كتاب é كتب?", "Arab") == ["plural", "كتاب", "كتب"]


def test_excerpt_centers_on_the_form():
    text = "a " * 2000 + "ALVO aqui " + "b " * 2000
    ex = sources._excerpt(text, ["alvo"], chars=400)
    assert "ALVO" in ex and ex.startswith("…") and ex.endswith("…") and len(ex) <= 402


def test_concurrent_connections_migrate_once(tmp_path):
    """Requisições simultâneas na subida do servidor não podem aplicar a mesma migração duas vezes."""
    import sqlite3
    import threading

    from atlas import db

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)  # sem WAL: as conexões novas também disputam a troca de modo
    for i, script in enumerate(db.MIGRATIONS[:3], start=1):
        old.executescript(script)
        old.execute(f"PRAGMA user_version = {i}")
    old.execute(
        "INSERT INTO topics (lang, request, title, status, created_at, updated_at) "
        "VALUES ('nor', 'x', 'X', 'ready', '2026-01-01', '2026-01-01')"
    )
    old.execute(
        "INSERT INTO units (topic_id, text, evidence, created_at) VALUES (1, 'Gizonak', 'text', '2026-01-01')"
    )
    old.execute(
        "INSERT INTO attempts (topic_id, unit_id, exercise, answer, correct, try_n, created_at) "
        "VALUES (1, 1, 'transform', 'gizonak', 1, 1, '2026-01-01T10:00:00+00:00')"
    )
    old.commit()
    old.close()

    errors: list[Exception] = []

    def open_db():
        try:
            db.connect(path).close()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=open_db) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    c = db.connect(path)
    assert c.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert c.execute("SELECT grade FROM attempts").fetchone()[0] == fsrs.GOOD  # nota preenchida na migração
    assert c.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 1  # cartão reconstruído
    c.close()
