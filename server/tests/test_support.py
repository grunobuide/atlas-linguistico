"""Língua de apoio (Fase 15): o que o tutor escreveu fica na língua em que foi feito, e a troca
traduz o que falta (learn/support.py)."""

from __future__ import annotations

import json

from atlas import i18n
from atlas.db import set_setting
from atlas.learn import closing, lesson_points, lessons, sessions, support, topic_paths, topics
from tests.test_closing import BALANCE, FakeJson, _close
from tests.test_learn import FakeModel, extracted  # noqa: F401  (fixture)
from tests.test_memory import topic  # noqa: F401  (fixture)


class FakeTranslator:
    """Traduz prefixando a língua: "o homem" → "EN: o homem". Guarda os lotes."""

    def __init__(self, prefix: str = "EN: "):
        self.prefix, self.batches = prefix, []

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        assert schema is support.SCHEMA
        items = json.loads(user.split("\n\n", 1)[1])
        self.batches.append(items)
        return {"items": [{"n": it["n"], "text": self.prefix + it["text"]} for it in items]}


def test_topic_strings_follow_the_support_language(topic):
    conn, tid, units = topic
    before = {u["id"]: u["translation"] for u in topics.list_units(conn, tid)}
    steps = topics.get_topic(conn, tid)["discovery"]["steps"]
    assert support.support_lang(conn) == "pt" and support.pending(conn) == 0

    set_setting(conn, "support_lang", "en")
    # sem a tradução, vale o original
    assert {u["id"]: u["translation"] for u in topics.list_units(conn, tid)} == before
    assert support.pending(conn) == 1

    fake = FakeTranslator()
    r = support.run(conn, "en", llm=fake, model_label="fake")
    assert r == {"lang": "en", "topics": 1, "paths": 0, "sessions": 0, "glosses": 0, "untranslated": 0}
    assert support.pending(conn) == 0
    sent = [it for b in fake.batches for it in b]
    # a tradução de um exemplo vai com o original (a forma na língua estudada)
    assert any(it.get("original") == "Gizonak" and it["text"] == "o homem" for it in sent)
    now = {u["id"]: u["translation"] for u in topics.list_units(conn, tid)}
    assert all(now[i] == f"EN: {t}" for i, t in before.items() if t)
    t = topics.get_topic(conn, tid)
    assert [s["instruction"] for s in t["discovery"]["steps"]] == [f"EN: {s['instruction']}" for s in steps]
    assert t["units"][0]["translation"].startswith("EN: ")
    # o nome e o resumo do tema, e os rótulos dos exemplos
    assert (t["title"], t["summary"]) == ("EN: Caso ergativo", "EN: Marcação do sujeito de verbos transitivos.")
    assert [x["title"] for x in topics.list_topics(conn) if x["id"] == tid] == ["EN: Caso ergativo"]
    assert all(u[k].startswith("EN: ") for u in t["units"] for k in ("label", "gloss") if u.get(k))

    # de volta ao português: o original
    set_setting(conn, "support_lang", "pt")
    assert {u["id"]: u["translation"] for u in topics.list_units(conn, tid)} == before

    # montar de novo em inglês: o tema passa a ser em inglês, com os significados traduzidos
    set_setting(conn, "support_lang", "en")
    support.adopt(conn, tid)
    row = conn.execute("SELECT support_lang FROM topics WHERE id = ?", (tid,)).fetchone()
    assert row["support_lang"] == "en"
    assert conn.execute("SELECT COUNT(*) FROM support_texts WHERE kind = 'topic'").fetchone()[0] == 0
    assert {u["id"]: u["translation"] for u in topics.list_units(conn, tid)} == now


class EchoTranslator(FakeTranslator):
    """Devolve os textos como vieram (o que alguns modelos locais fazem) nas primeiras `echoes` vezes."""

    def __init__(self, echoes: int):
        super().__init__()
        self.echoes, self.users = echoes, []

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        self.users.append(user)
        user = user.split("\n\nAtenção:")[0]
        if len(self.users) <= self.echoes:
            items = json.loads(user.split("\n\n", 1)[1])
            return {"items": [{"n": it["n"], "text": it["text"]} for it in items]}
        return super().__call__(system, user, schema)


def test_a_batch_sent_back_untranslated_is_asked_again(topic):
    conn, tid, _ = topic
    set_setting(conn, "support_lang", "en")

    # copiou duas vezes: nada é guardado, e o tema continua por traduzir
    r = support.run(conn, "en", llm=EchoTranslator(echoes=99), model_label="fake")
    assert r["untranslated"] == 1 and support.pending(conn) == 1
    assert conn.execute("SELECT COUNT(*) FROM support_texts").fetchone()[0] == 0

    # copiou uma vez: o segundo pedido insiste na língua e a tradução é guardada
    echo = EchoTranslator(echoes=1)
    r = support.run(conn, "en", llm=echo, model_label="fake")
    assert r["untranslated"] == 0 and support.pending(conn) == 0
    assert "não copie o original" in echo.users[1]
    assert topics.get_topic(conn, tid)["title"] == "EN: Caso ergativo"


def test_closing_and_glosses_follow_the_support_language(topic):
    conn, tid, _ = topic
    s = _close(conn, tid, "s1", [{"step": 0, "answer": "o verbo é transitivo"}], llm=FakeJson(BALANCE))
    assert conn.execute("SELECT summary_lang FROM sessions WHERE id = 's1'").fetchone()[0] == "pt"
    original = s["summary"]["discoveries"][0]["text"]

    ctx = {"topic_id": tid, "word": "katua", "key": "katua"}
    lessons.save_gloss(conn, ctx, {"lemma": "katu", "translation": "o gato", "note": "absolutivo"}, "fake")

    set_setting(conn, "support_lang", "en")
    assert support.pending(conn) == 3  # o tema, o balanço e a glosa
    assert lessons.find_gloss(conn, tid, "nor", "katua")["translation"] == "o gato"  # até a tradução

    support.run(conn, "en", llm=FakeTranslator(), model_label="fake")
    assert sessions.get_session(conn, "s1")["summary"]["discoveries"][0]["text"] == f"EN: {original}"
    g = lessons.find_gloss(conn, tid, "nor", "katua")
    assert (g["translation"], g["note"]) == ("EN: o gato", "EN: absolutivo")
    # uma glosa nova fica na língua de apoio atual
    lessons.save_gloss(conn, ctx | {"word": "ogia", "key": "ogia"}, {"translation": "the bread"}, "fake")
    assert conn.execute("SELECT lang FROM glosses WHERE key = 'ogia'").fetchone()[0] == "en"

    set_setting(conn, "support_lang", "pt")
    assert sessions.get_session(conn, "s1")["summary"]["discoveries"][0]["text"] == original
    assert lessons.find_gloss(conn, tid, "nor", "katua")["translation"] == "o gato"
    # um balanço feito com a língua de apoio em inglês fica marcado com ela
    set_setting(conn, "support_lang", "en")
    _close(conn, tid, "s2", [{"step": 0, "answer": "o verbo é transitivo"}], llm=FakeJson(BALANCE))
    assert conn.execute("SELECT summary_lang FROM sessions WHERE id = 's2'").fetchone()[0] == "en"
    assert closing.GROUPS


def test_deleting_a_topic_drops_its_translations(topic):
    conn, tid, _ = topic
    set_setting(conn, "support_lang", "es")
    support.run(conn, "es", llm=FakeTranslator("ES: "), model_label="fake")
    assert conn.execute("SELECT COUNT(*) FROM support_texts").fetchone()[0] == 1
    with conn:
        conn.execute("DELETE FROM topics WHERE id = ?", (tid,))
    assert conn.execute("SELECT COUNT(*) FROM support_texts").fetchone()[0] == 0


def test_prompts_ask_for_the_support_language():
    from atlas.learn import prompts, reading_prompts

    texts = [v for m in (prompts, reading_prompts) for v in vars(m).values() if isinstance(v, str)]
    assert sum(support.TOKEN in t for t in texts) >= 8
    assert not [t[:60] for t in texts if "portugu" in t.lower()]
    assert support.voice("Responda em «apoio».", "en") == "Responda em inglês."
    assert support.voice("Traduza para o «apoio».", "pt") == "Traduza para o português brasileiro."
    assert support.voice("em «apoio»", None) == "em português brasileiro"


def test_the_tutor_feedback_ends_asking_for_the_support_language():
    """O retorno do tutor na investigação: o pedido da língua vem também no fim, porque um modelo
    pequeno tende a responder na língua do prompt (em português) mesmo com a regra no sistema."""
    from atlas.ai.prompts import TutorRequest, build_user_prompt

    user = build_user_prompt(TutorRequest(language="árabe", topic="Plural", userAnswer="x"))
    assert support.voice(user, "en").splitlines()[-1].endswith("Escreva o retorno em inglês.")


def test_lesson_names_follow_the_interface(conn):
    """O nome e o pedido de uma lição são do Isogloss, não do tutor: refeitos na língua da interface."""
    with i18n.using("en"):
        assert support.title(None, None, "Lição 3 · Pamela og Håkon") == "Lesson 3 · Pamela og Håkon"
        assert support.title(None, None, "Lección 2") == "Lesson 2"
        t = support.localize_topic(conn, {"id": 1, "kind": "lesson", "title": "Lição 1", "request": "Lição 1 de Norwegian Step by Step",
                                          "support_lang": "en"})  # fmt: skip
        assert (t["title"], t["request"]) == ("Lesson 1", "Lesson 1 of Norwegian Step by Step")
    with i18n.using("es"):
        assert support.title(None, None, "Lesson 4 · På jobb") == "Lección 4 · På jobb"
    assert support.bare_lesson_title("Lesson 2") and support.bare_lesson_title("Lição 12")
    assert not support.bare_lesson_title("Lição 2 · Håkon på jobb") and not support.bare_lesson_title("Caso ergativo")


def test_points_and_topic_paths_follow_the_support_language(topic):
    conn, tid, _ = topic
    now = "2026-01-01T00:00:00+00:00"
    with conn:
        conn.execute(
            "INSERT INTO lesson_points (topic_id, n, kind, heading, title, summary, page, examples, created_at) "
            "VALUES (?, 0, 'grammar', 'The ergative', 'O caso ergativo', 'O sujeito transitivo leva -k.', 1, ?, ?)",
            (tid, '[{"text": "Gizonak", "translation": "o homem", "page": 1}]', now),
        )
        pid = conn.execute(
            "INSERT INTO paths (lang, kind, topic_id, title, summary, status, created_at, updated_at) "
            "VALUES ('nor', 'topic', ?, 'Casos do basco', 'Do absolutivo ao ergativo.', 'ready', ?, ?)",
            (tid, now, now),
        ).lastrowid
        conn.execute(
            "INSERT INTO path_steps (path_id, n, role, title, request, why, topic_id) "
            "VALUES (?, 1, 'tema', 'Caso ergativo', 'ergatividade', 'O ponto de partida.', ?)",
            (pid, tid),
        )
    set_setting(conn, "support_lang", "en")
    assert support.pending(conn) == 2  # o tema (com o ponto) e o percurso
    r = support.run(conn, "en", llm=FakeTranslator(), model_label="fake")
    assert (r["topics"], r["paths"]) == (1, 1) and support.pending(conn) == 0

    (pt,) = lesson_points.for_lesson(conn, tid)
    assert (pt["title"], pt["summary"]) == ("EN: O caso ergativo", "EN: O sujeito transitivo leva -k.")
    assert pt["examples"][0]["translation"] == "EN: o homem" and pt["kind_label"] == "gramática"  # interface: pt
    with i18n.using("en"):
        assert lesson_points.for_lesson(conn, tid)[0]["kind_label"] == "grammar"
    p = topic_paths.get(conn, pid)
    assert (p["title"], p["summary"]) == ("EN: Casos do basco", "EN: Do absolutivo ao ergativo.")
    assert (p["steps"][0]["title"], p["steps"][0]["why"]) == ("EN: Caso ergativo", "EN: O ponto de partida.")
    assert p["steps"][0]["topic_title"] == "EN: Caso ergativo" and p["origin"]["title"] == "EN: Caso ergativo"

    # montar o tema de novo em inglês: o ponto que fica leva a tradução
    support.adopt(conn, tid)
    row = conn.execute("SELECT title, examples FROM lesson_points WHERE topic_id = ?", (tid,)).fetchone()
    assert row["title"] == "EN: O caso ergativo" and "EN: o homem" in row["examples"]
    assert conn.execute("SELECT title FROM topics WHERE id = ?", (tid,)).fetchone()[0] == "EN: Caso ergativo"
    # apagar o percurso leva as traduções dele
    with conn:
        conn.execute("DELETE FROM paths WHERE id = ?", (pid,))
    assert conn.execute("SELECT COUNT(*) FROM support_texts WHERE kind = 'path'").fetchone()[0] == 0
