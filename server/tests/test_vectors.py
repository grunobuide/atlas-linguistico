"""Busca semântica (content/vectors.py) e a medição dela (content/vector_eval.py), com um
embedder falso: o Ollama não entra nos testes."""

from __future__ import annotations

import re
import time

import httpx
import numpy as np
import pytest

from atlas import config, jobs
from atlas.content import vector_eval, vectors
from atlas.content.text import search_form
from atlas.learn import sources
from atlas.learn.topics import create_topic, select_pages
from tests.test_paths import insert_course

# um "modelo" de palavras: cada dimensão é um conceito, e as palavras em português e em inglês
# do mesmo conceito caem na mesma dimensão (como num modelo multilíngue)
CONCEPTS = [
    ("passive", "passiva", "passivo"),
    ("imperative", "imperativo"),
    ("plural", "plurais"),
    ("verb", "verbo", "verbos"),
]


def fake_embed(texts: list[str]) -> np.ndarray:
    out = np.zeros((len(texts), len(CONCEPTS) + 1), dtype=np.float32)
    for i, t in enumerate(texts):
        words = re.findall(r"\w+", t.lower())
        for d, forms in enumerate(CONCEPTS):
            out[i, d] = sum(w in forms for w in words)
        out[i, -1] = 0.1  # nenhum vetor nulo
    return vectors.normalize(out)


FILLER = "Leksjon. Skriv setninger om familien og om byen. " * 4
PAGES = {
    1: FILLER,
    2: "The passive voice\n" + "Norwegian forms the passive with -s: brevet skrives.\n" * 8,
    3: FILLER + "\nThe verb comes second.",
    4: "The imperative\n" + "The imperative is the stem of the verb: Skriv! Les!\n" * 8,
    5: "Kort side.",  # curta demais: fica fora do índice
    6: FILLER,
}


def course(conn) -> int:
    mid = insert_course(conn, n_lessons=2, span=3)
    with conn:
        for p, text in PAGES.items():
            conn.execute(
                "UPDATE pages SET text = ?, search = ? WHERE material_id = ? AND page = ?",
                (text, search_form(text), mid, p),
            )
    return mid


@pytest.fixture
def vconn(tmp_path):
    c = vectors.connect_vectors(tmp_path / "vectors.sqlite")
    yield c
    c.close()


def test_chunks_of():
    assert vectors.chunks_of("a\n\nb") == []  # trechos curtos demais saem
    text = "\n".join(f"linha número {i} com algumas palavras" for i in range(100))
    parts = vectors.chunks_of(text, size=200)
    assert all(len(p) <= 200 for p in parts) and len(parts) > 10
    assert "\n".join(parts).split("\n") == text.split("\n")  # nenhuma linha perdida ou partida
    long = vectors.chunks_of("x" * 450, size=200)
    assert [len(p) for p in long] == [200, 200, 50]


def test_index_and_search(conn, vconn):
    mid = course(conn)
    r = vectors.index(conn, vconn, "nor", model="fake", embed=fake_embed)
    assert r["pages"] == 5 and r["indexed"] == 5 and r["chunks"] >= 5  # a página 5 é curta
    assert vectors.index(conn, vconn, "nor", model="fake", embed=fake_embed)["indexed"] == 0  # nada mudou
    assert vectors.stats(vconn) == [{"model": "fake", "lang": "nor", "pages": 5, "chunks": r["chunks"]}]

    # a pergunta em português acha a página em inglês, pelo conceito
    hits = vectors.semantic(vconn, "nor", "voz passiva", model="fake", embed=fake_embed, limit=3)
    assert (hits[0]["material_id"], hits[0]["page"]) == (mid, 2)
    assert len({(h["material_id"], h["page"]) for h in hits}) == 3  # uma vez cada página
    assert vectors.exact(conn, "nor", "voz passiva") == []  # a busca exata não acha

    # uma página que muda é refeita; as outras ficam
    with conn:
        text = "The imperative again\n" + "Imperative forms: Skriv! Les! Kom! " * 5
        conn.execute("UPDATE pages SET text = ?, search = ? WHERE material_id = ? AND page = 2", (text, search_form(text), mid))
    assert vectors.index(conn, vconn, "nor", model="fake", embed=fake_embed)["indexed"] == 1
    hits = vectors.semantic(vconn, "nor", "imperativo", model="fake", embed=fake_embed, limit=2)
    assert {h["page"] for h in hits} == {2, 4}
    assert vectors.semantic(vconn, "nor", "imperativo", model="outro", embed=fake_embed) == []  # outro modelo, sem índice

    # a híbrida junta as duas: a página com o termo exato e o conceito vem primeiro
    hits = vectors.hybrid(conn, vconn, "nor", "imperative", model="fake", embed=fake_embed, limit=3)
    assert hits[0]["page"] in (2, 4) and {h["page"] for h in hits[:2]} == {2, 4}


def test_eval_gold_and_measures(conn):
    mid = course(conn)
    with conn:
        conn.execute(
            "INSERT INTO sections (material_id, ord, level, title, page_start, page_end) VALUES (?, 10, 2, 'The passive voice', 2, 2)",
            (mid,),
        )
    assert vector_eval.section_pages(conn, "nor", r"passive") == {(mid, 2)}
    gold = {(mid, 2), (mid, 9)}
    m = vector_eval._measure([(mid, 1), (mid, 2), (mid, 3)], gold)
    assert m == {"p10": 0.1, "hit10": 1.0, "mrr": 0.5, "found": 3}
    assert vector_eval._measure([], gold)["mrr"] == 0.0
    rows = [
        {"set": "conceitos", "lang": "nor", "model": "x", "qlang": "pt", "method": "exata", "p10": 0.0, "hit10": 0.0, "mrr": 0.0, "found": 0},
        {"set": "conceitos", "lang": "nor", "model": "x", "qlang": "pt", "method": "exata", "p10": 0.4, "hit10": 1.0, "mrr": 1.0, "found": 10},
    ]
    (s,) = vector_eval.summarize(rows)
    assert s["n"] == 2 and s["p10"] == 0.2 and s["mrr"] == 0.5 and s["empty"] == 1


@pytest.fixture
def semantic_on(conn, monkeypatch):
    """A busca semântica ligada, com o modelo falso e o índice ao lado do banco de teste."""
    monkeypatch.setenv("ATLAS_EMBED_MODEL", "fake")
    config.get_settings.cache_clear()
    monkeypatch.setattr(vectors, "ollama_embedder", lambda model, **kw: fake_embed)
    monkeypatch.setattr(vectors, "installed", lambda model: True)
    mid = course(conn)
    vc = vectors.connect_vectors(vectors.vectors_path(conn))
    vectors.index(conn, vc, "nor", model="fake")
    vc.close()
    return mid


def test_topic_pages_hybrid(conn, semantic_on, monkeypatch):
    mid = semantic_on
    tid = create_topic(conn, "nor", "voz passiva")
    # o termo do modelo acha o imperativo pelas duas buscas; o pedido em português acha a passiva
    picked = {(p.material_id, p.page): p.via for p in select_pages(conn, tid, "nor", ["imperative"], 10)}
    assert picked == {(mid, 4): "both", (mid, 2): "semantic"}

    # sem o modelo de embeddings, fica a busca exata
    monkeypatch.setenv("ATLAS_EMBED_MODEL", "")
    config.get_settings.cache_clear()
    picked = {(p.material_id, p.page): p.via for p in select_pages(conn, tid, "nor", ["imperative"], 10)}
    assert picked == {(mid, 4): "exact"}


def test_find_never_fails(conn, semantic_on, monkeypatch):
    assert vectors.available(conn, "nor") and not vectors.available(conn, "ara")
    assert vectors.find(conn, "ara", "voz passiva") == []  # língua sem índice

    def down(texts):
        raise httpx.ConnectError("Ollama fora do ar")

    monkeypatch.setattr(vectors, "ollama_embedder", lambda model, **kw: down)
    assert vectors.find(conn, "nor", "voz passiva") == []


def test_ask_the_books_semantic(conn, semantic_on):
    mid = semantic_on
    tid = create_topic(conn, "nor", "imperativo")
    with conn:
        conn.execute("INSERT INTO topic_pages (topic_id, material_id, page, units) VALUES (?, ?, 4, 3)", (tid, mid))
        conn.execute("INSERT INTO topic_pages (topic_id, material_id, page, units) VALUES (?, ?, 1, 0)", (tid, mid))
        for text in ("Spis!", "Les!", "Skriv!"):  # os exemplos à vista da página 4
            conn.execute("INSERT INTO units (topic_id, material_id, page, text, evidence, created_at) "
                         "VALUES (?, ?, 4, ?, 'text', '2026-01-01')", (tid, mid, text))  # fmt: skip
    question = "como se forma a voz passiva?"
    pages = [p["page"] for p in sources.passages(conn, tid, question=question, semantic=True)]
    assert sorted(pages) == [2, 4]  # a página que responde entra, ao lado da que deu exemplos ao tema
    assert [p["page"] for p in sources.passages(conn, tid, question=question)] == [4]  # sem a semântica


def test_index_job_on_demand(conn, semantic_on, monkeypatch):
    from atlas import tasks

    mid = semantic_on
    assert vectors.missing(conn, "nor") == 0 and tasks.ensure_vectors(conn, "nor") is None  # índice em dia
    text = "The imperative again\n" + "Imperative forms: Skriv! Les! Kom!\n" * 10
    with conn:
        conn.execute("UPDATE pages SET text = ?, search = ? WHERE material_id = ? AND page = 5", (text, search_form(text), mid))
    assert vectors.missing(conn, "nor") == 1  # a página 5 ficou longa o bastante
    monkeypatch.setattr(vectors, "installed", lambda model: False)
    assert tasks.ensure_vectors(conn, "nor") is None  # sem o modelo no Ollama, nada entra na fila
    monkeypatch.setattr(vectors, "installed", lambda model: True)
    job = tasks.ensure_vectors(conn, "nor")
    assert job["kind"] == "vectors" and tasks.ensure_vectors(conn, "nor")["id"] == job["id"]  # uma vez só
    t0 = time.monotonic()
    while (j := jobs.get(conn, job["id"]))["running"] and time.monotonic() - t0 < 20:
        time.sleep(0.05)
    assert j["status"] == "done" and j["result"]["indexed"] == 1 and j["result"]["lang"] == "nor"
    assert vectors.missing(conn, "nor") == 0
    hits = vectors.find(conn, "nor", "imperativo", limit=3)
    assert {h["page"] for h in hits[:2]} == {4, 5}
