from __future__ import annotations

import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from atlas.ai.errors import ProviderError
from atlas.catalog.scan import scan_library
from atlas.content.extract import extract_materials
from atlas.learn import exercises, prompts, topics

AR_PAGE = """21.2 The list below contains some of the most common patterns.
singular broken plural singular broken plural
(a) بَابٌba¯bun أَبْوَابٌabwa¯bun (b) مَلِكٌmalikun مُـلُـوكٌmulu¯kun
door king
""" + "Unrelated filler text about sound plurals and agreement. " * 12 + """
(h) طَرِيقٌt˙arı-qun طُرُقٌt˙uruqun
road"""


def _unit(text, translit="", label="plural fracto", related=None, **kw):
    return {
        "text": text, "translit": translit, "label": label,
        "related": related or {"label": "", "text": "", "translit": ""},
        "gloss": kw.get("gloss", ""), "translation": kw.get("translation", ""),
        "note": kw.get("note", ""), "features": kw.get("features", []),
    }  # fmt: skip


# ---------------------------------------------------------------- verificação na página


def test_ground_keeps_only_forms_found_on_the_page():
    raw = [
        _unit("أَبْوَابٌ", "abwābun", related={"label": "singular", "text": "بَابٌ", "translit": "bābun"},
              gloss="porta.PL", translation="portas"),  # fmt: skip
        _unit("كُتُبٌ", "kutubun"),  # não está na página: inventado
        _unit("mulūkun (مُلُوكٌ)", ""),  # o modelo pôs a transliteração em text
    ]
    kept = topics.ground_units(raw, AR_PAGE, "Arab", set(), "Plural fracto")
    assert [u["text"] for u in kept] == ["أَبْوَابٌ", "مُلُوكٌ"]
    assert kept[0]["evidence"] == "text" and kept[0]["related"]["text"] == "بَابٌ"
    assert kept[1]["text"] == "مُلُوكٌ"  # o latim foi tirado da forma árabe


def test_ground_drops_related_forms_far_from_the_example():
    raw = [_unit("طُرُقٌ", "ṭuruqun", related={"label": "singular", "text": "بَابٌ", "translit": "bābun"})]
    kept = topics.ground_units(raw, AR_PAGE, "Arab", set(), "Plural fracto")
    assert kept[0]["related"] is None  # بَابٌ está na página, mas longe de طُرُقٌ


def test_ground_drops_a_root_given_as_the_related_form():
    """Numa tabela com a coluna da raiz, o modelo deu "d-n-w" como singular: uma raiz não é uma forma."""
    page = "elative | d-n-w | nearer, nearest | ʼadnā | (6) invariable | ʼadānin | (4) broken plural defective in -in"
    raw = [_unit("ʼadānin", "ʼadānin", related={"label": "singular", "text": "d-n-w", "translit": "d-n-w"}),
           _unit("ʼadānin", "ʼadānin", related={"label": "singular", "text": "ʼadnā", "translit": "ʼadnā"})]  # fmt: skip
    kept = topics.ground_units(raw, page, "Arab", set(), "Plural fracto")
    assert kept[0]["text"] == "ʼadānin" and kept[0]["related"] is None
    assert kept[1]["related"]["text"] == "ʼadnā"
    assert all(topics._ROOT.fullmatch(r) for r in ("d-n-w", "ʼ-r-ḍ", "ك-ت-ب", "ṭ-l-b"))
    assert not any(topics._ROOT.fullmatch(w) for w in ("al-kitāb", "e-post", "ʼadnā"))


def test_ground_undoes_inverted_pairs():
    raw = [
        _unit("بَابٌ", "ba¯bun", label="singular", gloss="porta.PL", translation="portas",
              related={"label": "plural fracto", "text": "أَبْوَابٌ", "translit": "abwa¯bun"}),  # fmt: skip
        _unit("أَبْوَابٌ", "abwābun", related={"label": "singular", "text": "بَابٌ", "translit": "bābun"}),
    ]
    kept = topics.ground_units(raw, AR_PAGE, "Arab", set(), "Plural fracto")
    # a versão direta vem primeiro; a invertida foi desfeita
    assert [(u["text"], u["related"]["text"]) for u in kept] == [("أَبْوَابٌ", "بَابٌ"), ("أَبْوَابٌ", "بَابٌ")]
    assert kept[1]["label"] == "plural fracto" and kept[1]["related"]["label"] == "singular"


def test_ground_latin_script_and_translit_evidence():
    page = "Hun har skrevet et brev. Han skriver. Vi skrev i går."
    raw = [
        _unit("skrev", label="preteritum", related={"label": "infinitiv", "text": "skriver", "translit": ""}),
        _unit("skreiv", label="preteritum"),
    ]
    kept = topics.ground_units(raw, page, "Latn", set(), "Preteritum")
    assert [u["text"] for u in kept] == ["skrev"] and kept[0]["related"]["text"] == "skriver"
    # árabe só em transliteração na página: fica, marcado como evidência de transliteração
    kept = topics.ground_units([_unit("رِجَال", "rijaal")], "plural rijaal of rajul", "Arab", set())
    assert kept[0]["evidence"] == "translit" and kept[0]["text"] == "رِجَال"


def test_looks_like_index():
    assert topics._looks_like_index("broken plural 45, 67, 89\nplural, sound 12, 13\n" * 6)
    assert not topics._looks_like_index(AR_PAGE)


# ---------------------------------------------------------------- correção


def test_form_matches_script_and_transliteration():
    unit = {"text": "كُتُبٌ", "translit": "kutubun"}
    for answer in ("كتب", "كُتُب", "kutub", "kutubun", "KUTUB"):
        assert exercises.form_matches(answer, unit, "ara"), answer
    assert not exercises.form_matches("kitab", unit, "ara")
    assert exercises.form_matches("skrev", {"text": "skrev", "translit": None}, "nor")
    assert not exercises.form_matches("", unit, "ara")


# ---------------------------------------------------------------- construção completa


class FakeModel:
    """Responde como um modelo: plano, exemplos (um inventado) e atividade de descoberta."""

    label = "fake/test"

    def __init__(self, fail_pages: bool = False):
        self.calls: list[dict] = []
        self.fail_pages = fail_pages

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        self.calls.append(schema)
        if schema is prompts.PLAN_SCHEMA:
            return {
                "title": "Caso ergativo",
                "summary": "Marcação do sujeito de verbos transitivos.",
                "queries": ["ergative suffix", "x", "ergative suffix"],
                "features": [{"key": "Caso!", "label": "caso", "hint": "ERG ou ABS"}],
            }
        if schema is prompts.EXTRACT_SCHEMA:
            if self.fail_pages:
                raise ProviderError("modelo fora do ar")
            return {
                "units": [
                    _unit("Gizonak", label="ergativo", gloss="homem-ERG", translation="o homem",
                          related={"label": "absolutivo", "text": "Emakumea", "translit": ""},
                          features=[{"key": "caso", "value": "ERG"}]),
                    _unit("Txakurrak", label="ergativo", gloss="cachorro-ERG", translation="o cachorro",
                          related={"label": "absolutivo", "text": "katua", "translit": ""},
                          features=[{"key": "caso", "value": "ERG"}]),
                    _unit("Haurra", label="absolutivo", gloss="criança-ABS", translation="a criança",
                          features=[{"key": "caso", "value": "ABS"}]),
                    _unit("ogia", label="absolutivo", gloss="pão-ABS", translation="o pão",
                          features=[{"key": "caso", "value": "ABS"}]),
                    _unit("Etxeak", label="ergativo", translation="a casa"),  # não está no livro
                ]
            }  # fmt: skip
        if schema is prompts.DISCOVERY_SCHEMA:
            ids = [int(i) for i in re.findall(r'"id": (\d+)', user)]
            return {
                "concept": "ergatividade",
                "observe": {"instruction": "O que marca -k?", "unit_ids": ids[:3] + [999], "hints": ["Olhe o verbo."]},
                "test": {"instruction": "E aqui?", "unit_ids": ids[2:4], "hints": []},
                "synthesis": {"text": "-k marca o agente transitivo.", "unit_ids": ids[:1]},
            }
        raise AssertionError("esquema inesperado")


@pytest.fixture
def extracted(conn, library):
    scan_library(conn, library, workers=1)
    extract_materials(conn, library, langs=["nor"], workers=1)
    return conn


def test_build_topic_end_to_end(extracted):
    conn = extracted
    model = FakeModel()
    tid = topics.create_topic(conn, "nor", "  ergatividade  ")
    stages = []
    r = topics.build_topic(conn, tid, llm=model, model_label=model.label, progress=lambda s, d, t: stages.append(s))
    assert r == {"pages": 8, "units": 4, "ocr": 0, "errors": 0, "doubted": 0, "via": {"exact": 8}}  # um livro só: todas as páginas achadas
    assert stages[0] == "plan" and "units" in stages and stages[-1] == "activity"

    t = topics.get_topic(conn, tid)
    assert t["status"] == "ready" and t["title"] == "Caso ergativo" and t["model"] == "fake/test"
    assert t["queries"] == ["ergative suffix"]  # curtos e repetidos saem
    assert t["features"] == [{"key": "caso", "label": "caso", "hint": "ERG ou ABS"}]
    texts = [u["text"] for u in t["units"]]
    assert texts == ["Gizonak", "Txakurrak", "Haurra", "ogia"]  # sem o inventado, sem repetição entre páginas
    u = t["units"][0]
    assert u["related"]["text"] == "Emakumea" and u["features"] == {"caso": "ERG"}
    assert u["source"]["title"] == "Norwegian Step by Step" and u["source"]["page"] in (1, 2, 3, 4, 5, 6, 7, 8)
    assert len(t["sources"]) == 1 and t["sources"][0]["pages"] == 8

    steps = t["discovery"]["steps"]
    assert [s["kind"] for s in steps] == ["observe", "test", "synthesis"]
    assert 999 not in steps[0]["unit_ids"] and not set(steps[0]["unit_ids"]) & set(steps[1]["unit_ids"])

    # buscar mais: não repete páginas nem refaz o plano
    plans = model.calls.count(prompts.PLAN_SCHEMA)
    r2 = topics.build_topic(conn, tid, llm=model, model_label=model.label)
    assert r2["units"] == 0 and model.calls.count(prompts.PLAN_SCHEMA) == plans
    assert topics.list_topics(conn)[0]["units"] == 4


def test_build_topic_errors_are_recorded(extracted):
    conn = extracted
    tid = topics.create_topic(conn, "nor", "ergatividade")
    with pytest.raises(topics.TopicError):
        topics.build_topic(conn, tid, llm=FakeModel(fail_pages=True), model_label="fake")
    t = topics.get_topic(conn, tid)
    assert t["status"] == "error" and "falhou" in t["error"]

    tid2 = topics.create_topic(conn, "nor", "tema sem páginas")

    def no_hits(system, user, schema):
        return {"title": "Nada", "summary": "", "queries": ["zzzqqq"], "features": []}

    with pytest.raises(topics.TopicError, match="Nenhuma página"):
        topics.build_topic(conn, tid2, llm=no_hits, model_label="fake")
    with pytest.raises(ValueError):
        topics.create_topic(conn, "xxx", "algo")


def test_practice_and_attempts(extracted):
    conn = extracted
    tid = topics.create_topic(conn, "nor", "ergatividade")
    topics.build_topic(conn, tid, llm=FakeModel(), model_label="fake")
    items = exercises.build_practice(conn, tid, n=20, seed=1)
    kinds = {ex["kind"] for ex in items}
    assert kinds == {"transform", "feature", "meaning"}
    assert all(a["unit_id"] != b["unit_id"] for a, b in zip(items, items[1:]))
    for ex in items:
        assert ex["source"]["page"] and ex["dir"] == "ltr"
        if ex["options"]:
            assert len(set(ex["options"])) == len(ex["options"]) >= 2

    gizonak = next(ex for ex in items if ex["kind"] == "transform" and ex["shown"]["text"] == "Emakumea")
    r1 = exercises.check_answer(conn, tid, unit_id=gizonak["unit_id"], exercise="transform", key=None, answer="gizona", try_n=1)
    assert r1["correct"] is False and not r1["reveal"] and "ERG" in r1["hint"] and "expected" not in r1
    r2 = exercises.check_answer(conn, tid, unit_id=gizonak["unit_id"], exercise="transform", key=None, answer="gizonak", try_n=2)
    assert r2["correct"] and r2["expected"]["text"] == "Gizonak"

    meaning = next(ex for ex in items if ex["kind"] == "meaning")
    r3 = exercises.check_answer(conn, tid, unit_id=meaning["unit_id"], exercise="meaning", key=None, answer="errado", try_n=1)
    assert r3["reveal"] and not r3["correct"]

    # o exemplo errado por último volta primeiro na próxima prática
    again = exercises.build_practice(conn, tid, n=3, seed=2)
    assert meaning["unit_id"] in {ex["unit_id"] for ex in again[:3]}
    assert conn.execute("SELECT COUNT(*) FROM attempts WHERE topic_id = ?", (tid,)).fetchone()[0] == 3
    with pytest.raises(ValueError):
        exercises.check_answer(conn, tid, unit_id=gizonak["unit_id"], exercise="xyz", key=None, answer="a")


def test_topic_needs_language_with_text(conn):
    with pytest.raises(ValueError, match="prepare a língua"):
        topics.create_topic(conn, "ara", "plural fracto")


def test_transform_without_translit_asks_for_script(conn):
    with conn:
        tid = conn.execute(
            "INSERT INTO topics (lang, request, title, status, created_at, updated_at) "
            "VALUES ('ara', 'plural fracto', 'Plural fracto', 'ready', '', '')"
        ).lastrowid
        uid = conn.execute(
            "INSERT INTO units (topic_id, material_id, page, text, translit, label, related, gloss, "
            "translation, note, features, evidence, hidden, created_at) "
            "VALUES (?, NULL, 1, 'أرقام', '', 'plural', ?, '', 'números', '', '{}', 'text', 0, '')",
            (tid, json.dumps({"label": "singular", "text": "رقم", "translit": ""})),
        ).lastrowid
    [ex] = [e for e in exercises.build_practice(conn, tid, n=5, seed=0) if e["kind"] == "transform"]
    assert ex["accepts"] == "script" and ex["dir"] == "rtl"

    r = exercises.check_answer(conn, tid, unit_id=uid, exercise="transform", key=None, answer="arqam", try_n=1)
    assert r["retry"] and not r["reveal"] and "árabe" in r["hint"]
    assert conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0  # não conta
    r = exercises.check_answer(conn, tid, unit_id=uid, exercise="transform", key=None, answer="أرقامٌ", try_n=1)
    assert r["correct"] and r["reveal"]


# ---------------------------------------------------------------- API


def _wait(client, url: str, timeout: float = 30) -> dict:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        state = client.get(url).json()
        if not state["running"]:
            return state
        time.sleep(0.1)
    raise AssertionError(f"{url} não terminou")


def test_api_topic_flow(api_env, monkeypatch):
    from atlas.ai import providers
    from atlas.api import app

    client = TestClient(app)
    client.post("/api/catalog/scan")
    _wait(client, "/api/catalog/scan")
    client.post("/api/content/extract", json={"langs": ["nor"]})
    _wait(client, "/api/content/extract")

    # o modo mock não extrai exemplos
    r = client.post("/api/topics", json={"lang": "nor", "request": "ergatividade"})
    assert r.status_code == 400 and "mock" in r.json()["detail"]

    class Fake(FakeModel):
        def __init__(self, conn, s):
            super().__init__()

        def close(self):
            pass

    monkeypatch.setattr(providers, "JsonModel", Fake)
    assert client.post("/api/topics", json={"lang": "nor", "request": "x"}).status_code == 400
    r = client.post("/api/topics", json={"lang": "nor", "request": "ergatividade"})
    assert r.status_code == 202
    tid = r.json()["topic"]["id"]
    job = _wait(client, "/api/topics/job")
    assert job["error"] is None and job["topic_id"] == tid and job["result"]["units"] == 4

    topic = client.get(f"/api/topics/{tid}").json()
    assert topic["status"] == "ready" and len(topic["units"]) == 4 and topic["discovery"]
    assert client.get("/api/topics").json()[0]["id"] == tid

    unit_id = topic["units"][3]["id"]
    assert client.patch(f"/api/topics/{tid}/units/{unit_id}", json={"hidden": True}).json()["hidden"]
    practice = client.get(f"/api/topics/{tid}/practice", params={"n": 30, "seed": 3}).json()
    assert practice["topic"]["title"] == "Caso ergativo"
    assert unit_id not in {ex["unit_id"] for ex in practice["exercises"]}

    ex = practice["exercises"][0]
    body = {"exercise": ex["kind"], "unit_id": ex["unit_id"], "key": ex["key"], "answer": "?", "try_n": 2}
    assert "correct" in client.post(f"/api/topics/{tid}/attempts", json=body).json()
    assert client.post(f"/api/topics/{tid}/attempts", json={"exercise": "discovery", "answer": "hipótese"}).json() == {"recorded": True}
    assert client.post(f"/api/topics/{tid}/attempts", json={"exercise": "transform"}).status_code == 400
    topic = client.get(f"/api/topics/{tid}").json()
    assert topic["attempts"] == 2 and topic["memory"]["state"] == "aided"

    # memória, revisão e perguntas aos livros
    mem = client.get("/api/memory", params={"lang": "nor"}).json()
    assert mem["languages"][0]["topics"][0]["topic_id"] == tid
    review = client.get("/api/review").json()
    assert set(review) == {"items", "due", "next_due"} and review["next_due"]
    assert client.post(f"/api/topics/{tid}/ask", json={"question": "?"}).status_code == 400
    ask = client.post(f"/api/topics/{tid}/ask", json={"question": "Por que Gizonak tem -k?"}).json()
    assert "mock" in ask["text"] and ask["sources"][0]["title"] == "Norwegian Step by Step"
    sid = client.post(f"/api/topics/{tid}/sessions").json()["id"]
    s = client.post(f"/api/sessions/{sid}/answers", json={"step": 0, "answer": "-k é ergativo"}).json()
    assert "Hipótese registrada" in s["answers"][0]["tutor"] and s["answers"][0]["sources"]

    assert client.post(f"/api/topics/{tid}/build", json={"max_pages": 2}).status_code == 202
    _wait(client, "/api/topics/job")
    assert client.delete(f"/api/topics/{tid}").status_code == 204
    assert client.get(f"/api/topics/{tid}").status_code == 404


def test_parse_json_tolerates_fences():
    from atlas.ai.providers import parse_json

    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Claro! {"b": [1, 2]} Pronto.') == {"b": [1, 2]}
    with pytest.raises(ProviderError):
        parse_json("sem json")
    with pytest.raises(ProviderError):
        parse_json(json.dumps([1, 2]))


def test_metalanguage_filter(monkeypatch):
    from collections import Counter

    from atlas.learn import metalang

    # referência: texto latino de livros de árabe (inglês); própria: livros de alemão (inglês + alemão)
    ref = (Counter({"likes": 60, "are": 4600, "going": 530, "hat": 140, "written": 900}), 10_000)
    own = (Counter({"likes": 110, "are": 4800, "going": 480, "hat": 3300, "schon": 1000, "written": 1200}), 10_000)
    assert metalang.is_metalanguage(["likes"], ref, own)
    assert metalang.is_metalanguage(["are", "going"], ref, own)
    assert not metalang.is_metalanguage(["hat"], ref, own)  # verbo alemão, raro nos livros de árabe
    assert not metalang.is_metalanguage(["er", "hat", "schon"], ref, own)
    assert not metalang.is_metalanguage(["likes"], (ref[0], 50), own)  # referência pequena demais: não filtra

    monkeypatch.setattr(metalang, "_reference_langs", lambda conn, lang: ("ara",))
    monkeypatch.setattr(metalang, "_doc_freq", lambda conn, codes: ref if codes == ("ara",) else own)
    units = [{"text": "likes", "evidence": "text"}, {"text": "Er hat schon", "evidence": "text"}]
    kept, dropped = metalang.filter_units(None, "deu", units)
    assert [u["text"] for u in kept] == ["Er hat schon"] and [u["text"] for u in dropped] == ["likes"]
    # em língua de outra escrita, só a transliteração achada na página passa pelo filtro
    kept, dropped = metalang.filter_units(None, "rus", [{"text": "likes", "translit": "likes", "evidence": "translit"}])
    assert dropped and not kept


def test_select_pages_fills_from_a_single_book(extracted):
    """Língua nova com um livro só: o limite por livro não pode deixar o tema sem páginas."""
    conn = extracted
    tid = topics.create_topic(conn, "nor", "ergatividade")
    pages = topics.select_pages(conn, tid, "nor", ["ergative"], 6)
    assert len(pages) == 6 and len({p.material_id for p in pages}) == 1


def test_cyrillic_answers_in_latin_letters():
    from atlas.content.text import romanizations

    assert romanizations("я пью", "Cyrl") == ["ya pyu", "ja pju"]
    assert "prichesyvatsya" in romanizations("причёсываться", "Cyrl")
    assert romanizations("كتاب", "Arab") == []
    unit = {"text": "взять", "translit": None}
    for answer in ("взять", "vzyat", "vzjat", "VZYAT"):
        assert exercises.form_matches(answer, unit, "rus"), answer
    assert not exercises.form_matches("brat", unit, "rus")
    assert not exercises._script_only(unit, "Cyrl")  # aceita letras latinas
    assert exercises._script_only(unit, "Arab")
