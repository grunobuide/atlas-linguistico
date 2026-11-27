"""Do que trata um pedido, pelo significado (learn/meaning.py): os temas e os pontos de lição em
cujas páginas a busca semântica cai, na Home e na ligação dos pontos a temas. Com o embedder falso
de tests/test_vectors.py: o Ollama não entra nos testes."""

from __future__ import annotations

import json

import pytest

from atlas import config
from atlas.content import vectors
from atlas.content.text import search_form
from atlas.learn import lesson_points, meaning, paths, planner
from atlas.learn.topics import create_topic
from tests.test_paths import insert_course
from tests.test_vectors import PAGES, fake_embed

NOW = "2026-01-01T00:00:00+00:00"
# página longa sem nenhum conceito do modelo falso: é o que sobra perto de um pedido sem relação
NEUTRAL = "Leksjon. Skriv setninger om familien og om byen. " * 8


def set_page(conn, mid: int, page: int, text: str) -> None:
    with conn:
        conn.execute(
            "UPDATE pages SET text = ?, search = ? WHERE material_id = ? AND page = ?", (text, search_form(text), mid, page)
        )


def phenomenon(conn, lang: str, title: str, queries: list[str], pages: list[tuple[int, int]]) -> int:
    """Um tema de exploração pronto, com um exemplo conferido em cada página dada."""
    tid = create_topic(conn, lang, title.lower())
    with conn:
        conn.execute("UPDATE topics SET title = ?, status = 'ready', queries = ? WHERE id = ?", (title, json.dumps(queries), tid))
        for mid, page in pages:
            conn.execute(
                "INSERT INTO units (topic_id, material_id, page, text, evidence, created_at) VALUES (?, ?, ?, 'x', 'text', ?)",
                (tid, mid, page, NOW),
            )
    return tid


def index(conn, lang: str) -> None:
    vc = vectors.connect_vectors(vectors.vectors_path(conn))
    vectors.index(conn, vc, lang, model="fake")
    vc.close()


@pytest.fixture
def world(conn, monkeypatch):
    """Um curso de norueguês com duas páginas sobre a passiva (2 e 3), uma sobre o imperativo (4) e
    as outras neutras, o índice com o modelo falso e dois temas: "Voz passiva" (exemplos nas páginas 2 e 3) e
    "Imperativo" (página 4)."""
    monkeypatch.setenv("ATLAS_EMBED_MODEL", "fake")
    config.get_settings.cache_clear()
    monkeypatch.setattr(vectors, "ollama_embedder", lambda model, **kw: fake_embed)
    monkeypatch.setattr(meaning, "TOP_PAGES", 2)
    mid = insert_course(conn, n_lessons=4, span=3)  # lição 1: páginas 1 a 3; lição 2: 4 a 6
    for p in range(1, 13):
        set_page(conn, mid, p, NEUTRAL)
    set_page(conn, mid, 2, PAGES[2])
    set_page(conn, mid, 4, PAGES[4])
    set_page(conn, mid, 3, "Passive forms\n" + "More about the passive: huset ble solgt, brevet skrives.\n" * 8)
    index(conn, "nor")
    passive = phenomenon(conn, "nor", "Voz passiva", ["s-passiv"], [(mid, 2), (mid, 3), (mid, 3)])
    imperative = phenomenon(conn, "nor", "Imperativo", ["imperative"], [(mid, 4)])
    return {"mid": mid, "passive": passive, "imperative": imperative}


def test_hits_are_useful_pages(conn, world):
    mid = world["mid"]
    assert set(meaning.hits(conn, "nor", ["o passivo"])) == {(mid, 2), (mid, 3)}
    assert (mid, 4) in meaning.hits(conn, "nor", ["imperativo"])
    assert meaning.hits(conn, "ara", ["o passivo"]) == {}  # língua sem índice


def test_topics_by_pages(conn, world, monkeypatch):
    # "o passivo" não tem palavra em comum com "Voz passiva", mas cai nas páginas dos exemplos dele
    assert not planner.matches("o passivo", "Voz passiva")
    (t,) = meaning.topics(conn, "nor", ["o passivo"])
    assert t["id"] == world["passive"] and t["pages"] == 2 and t["cosine"] > 0.9
    assert meaning.topics(conn, "nor", ["o passivo"], strict=True)[0]["id"] == world["passive"]
    assert [t["id"] for t in meaning.topics(conn, "nor", ["imperativo"])] == [world["imperative"]]
    # "verbo" cai na página 4 (o imperativo fala do verbo), mas as frases não se parecem
    assert (world["mid"], 4) in meaning.hits(conn, "nor", ["verbo"])
    assert meaning.topics(conn, "nor", ["verbo"]) == []

    found = meaning.understand(conn, "nor", "o passivo")
    assert found["apart"] == {world["imperative"]}  # nenhuma página em comum, frases distantes
    assert [t["id"] for t in found["topics"]] == [world["passive"]] and found["score"] > 0.9

    # uma página só: vale com as frases parecidas, mas não para ligar sem perguntar
    monkeypatch.setattr(meaning, "TOP_PAGES", 1)
    (t,) = meaning.topics(conn, "nor", ["o passivo"])
    assert t["pages"] == 1
    assert meaning.topics(conn, "nor", ["o passivo"], strict=True) == []


def test_nothing_without_index_or_model(conn, world, monkeypatch):
    monkeypatch.setenv("ATLAS_EMBED_MODEL", "")
    config.get_settings.cache_clear()
    assert meaning.understand(conn, "nor", "o passivo") is None
    assert meaning.topics(conn, "nor", ["o passivo"]) == []
    assert meaning.points(conn, "nor", ["o passivo"]) == []


def test_home_request_by_meaning(conn, world):
    opts = planner.plan(conn, lang="nor", request="o passivo", seed=1)["options"]
    # o tema achado pelo significado: praticar (3 exemplos), com o porquê
    (o,) = [o for o in opts if o["action"].get("topic_id") == world["passive"]]
    assert o["kind"] == "practice" and o["why"].startswith("Pelo significado: os livros tratam do seu pedido")
    assert opts[-1]["kind"] == "new_topic"  # o tema novo continua como opção

    # um tema sem opção (1 exemplo) aparece para abrir
    opts = planner.plan(conn, lang="nor", request="imperativo", seed=1)["options"]
    assert any(o["action"] == {"type": "open_topic", "topic_id": world["imperative"]} for o in opts)

    # uma palavra do título coincide ("voz"), mas o pedido cai em outras páginas: o tema sai
    assert planner.matches("voz do imperativo", "Voz passiva")
    opts = planner.plan(conn, lang="nor", request="voz do imperativo", seed=1)["options"]
    assert not any(o["action"].get("topic_id") == world["passive"] for o in opts)


def lesson_with_points(conn, mid: int) -> int:
    """A lição 1 do curso (páginas 1 a 3) com dois pontos de gramática na página 2."""
    pid = paths.create_path(conn, mid)
    lid = paths.lesson_topic(conn, pid, 1, create=True)
    with conn:
        for n, (heading, title) in enumerate([("Passive forms", "O passivo"), ("Word order", "Ordem das palavras")]):
            conn.execute(
                "INSERT INTO lesson_points (topic_id, n, kind, heading, title, summary, page, examples, created_at) "
                "VALUES (?, ?, 'grammar', ?, ?, '', 2, ?, ?)",
                (lid, n, heading, title, json.dumps([{"text": "brevet skrives", "page": 2}]), NOW),
            )
    return lid


def test_points_by_meaning(conn, world):
    lid = lesson_with_points(conn, world["mid"])
    # a página acha a lição; a semelhança escolhe o ponto
    (p,) = meaning.points(conn, "nor", ["passivo"])
    assert (p["lesson_id"], p["n"], p["title"]) == (lid, 0, "O passivo")
    # a página 4 fica na região da lição 1, mas nenhum ponto dela é parecido com o pedido
    assert meaning.points(conn, "nor", ["imperativo"]) == []


def test_point_linked_to_topic_by_meaning(conn, world):
    lid = lesson_with_points(conn, world["mid"])
    point = {"kind": "grammar", "heading": "Passive forms", "title": "O passivo"}
    assert lesson_points._matching_topic(conn, "nor", point) == world["passive"]
    # "Investigar este ponto" liga ao tema que já existe, sem montar outro
    r = lesson_points.investigate(conn, lid, 0)
    assert r["topic_id"] == world["passive"] and r["build"] is False
    # o outro ponto não trata de nada que exista: vira um tema novo
    r = lesson_points.investigate(conn, lid, 1)
    assert r["build"] is True and r["topic_id"] not in (world["passive"], world["imperative"])


def test_surprise_language_by_meaning(conn, world):
    mid = insert_course(conn, title="Arabic course", n_lessons=2, span=3)
    with conn:
        conn.execute("UPDATE materials SET lang = 'ara', key = 'ara/course' WHERE id = ?", (mid,))
    for p in range(1, 7):
        set_page(conn, mid, p, NEUTRAL)
    set_page(conn, mid, 2, "Plurals\n" + "The plural of kitab is kutub; plurals change the vowels.\n" * 8)
    index(conn, "ara")
    assert sorted(planner.ready_languages(conn)) == ["ara", "nor"]
    for seed in range(6):
        new = planner.plan(conn, request="plurais", seed=seed)["options"][-1]
        assert new["kind"] == "new_topic" and new["language"]["code"] == "ara"
        assert "Pelo significado" in new["why"]
