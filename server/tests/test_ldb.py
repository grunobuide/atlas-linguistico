"""Language-DB-V1 (Fase 16): as fontes abertas, montadas no banco à parte da biblioteca pessoal.

Tudo com dados sintéticos, sem rede: os construtores leem arquivos no formato de cada fonte, o
download é falso, e os temas usam o modelo falso de test_learn.
"""

from __future__ import annotations

import bz2
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from atlas.catalog.scan import scan_library
from atlas.content.search import get_page
from atlas.ldb import fetch, store, tatoeba, ud, wiki
from atlas.ldb.model import Doc, Item, Pager
from atlas.ldb.sources import SOURCES, RawFile, Source, pick
from atlas.learn import prompts, topics

from .test_learn import FakeModel, _unit

# ---------------------------------------------------------------- páginas e itens


def test_pager_spans_cover_each_item():
    doc = Doc(key="k", title="T", lang="nor", category="corpus", meta_lang=None)
    pager = Pager(doc, per_page=2)
    pager.add("Jeg heter Ola.", Item(ref="1", license="L"))
    pager.add("en: My name is Ola.")  # sem item: estende o anterior
    pager.add("Hun bor i Oslo.", Item(ref="2", license="L"))
    pager.add("Vi spiser nå.", Item(ref="3", license="L"))  # a página já tem 2 itens
    assert [len(p.items) for p in doc.pages] == [2, 1]
    p1 = doc.pages[0]
    assert [p1.text[i.start : i.end] for i in p1.items] == ["Jeg heter Ola.\nen: My name is Ola.", "Hun bor i Oslo."]
    p2 = doc.pages[1]
    assert p2.text[p2.items[0].start : p2.items[0].end] == "Vi spiser nå."


def test_pager_breaks_by_size_and_on_request():
    doc = Doc(key="k", title="T", lang="nor", category="gramatica", meta_lang="eng")
    pager = Pager(doc, max_chars=30)
    pager.add("a" * 20)
    pager.add("b" * 20)  # não cabe: página nova
    pager.add("c", break_before=True)
    pager.add("")  # vazio: nada
    assert [p.text for p in doc.pages] == ["a" * 20, "b" * 20, "c"]
    assert pager.page_number == 3


# ---------------------------------------------------------------- construtores


def _bz2(path: Path, rows: list[list]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with bz2.open(path, "wt", encoding="utf-8", newline="") as f:
        for r in rows:
            f.write("\t".join(str(c) for c in r) + "\n")


def test_tatoeba_build(tmp_path, monkeypatch):
    monkeypatch.setattr(tatoeba, "LANGS", {"nor": "nob"})
    monkeypatch.setattr(tatoeba, "SUPPORT", {"eng": "en", "por": "pt"})
    base = tmp_path / "tatoeba"
    _bz2(base / "nob_sentences_detailed.tsv.bz2", [
        [12, "nob", "Hun  bor i Oslo.", "kari", "2020", "2020"],
        [10, "nob", "Jeg heter Ola.", "\\N", "2020", "2020"],
        [11, "nob", " ", "x", "", ""],  # sem texto: fora
    ])  # fmt: skip
    _bz2(base / "nob-eng_links.tsv.bz2", [[10, 502], [10, 501], [12, 999]])  # 999 não existe
    _bz2(base / "nob-por_links.tsv.bz2", [[12, 700]])
    _bz2(base / "eng_sentences.tsv.bz2", [[501, "eng", "My name is Ola."], [502, "eng", "I am called Ola."]])
    _bz2(base / "por_sentences.tsv.bz2", [[700, "por", "Ela mora em Oslo."]])

    [doc] = list(tatoeba.build(tmp_path))
    assert doc.key == "ldb/tatoeba/nor" and doc.category == "corpus" and doc.meta_lang is None
    page = doc.pages[0]
    assert page.text == "Jeg heter Ola.\n  en: My name is Ola.\nHun bor i Oslo.\n  pt: Ela mora em Oslo."
    first, second = page.items
    assert (first.ref, first.author, first.license) == ("10", None, "CC BY 2.0 FR")
    assert first.url == "https://tatoeba.org/sentences/show/10"
    assert first.data == {"translations": [{"lang": "eng", "id": 501, "text": "My name is Ola."}]}  # o nº mais baixo
    assert second.author == "kari" and page.text[second.start : second.end].startswith("Hun bor i Oslo.")


CONLLU = """# sent_id = s1
# text = Kitabun jadid.
# translit = kitābun jadīd
1-2\tKitabun\t_\t_\t_\t_\t_\t_\t_\t_
1\tKitab\tkitab\tNOUN\t_\tCase=Nom\t0\troot\t_\t_
2\tun\tun\tPART\t_\t_\t1\tdep\t_\t_
3\tjadid\tjadid\tADJ\t_\t_\t1\tamod\t_\t_

# sent_id = s2
# text = Bayt.
1\tBayt\tbayt\tNOUN\t_\t_\t0\troot\t_\t_
"""


def test_ud_sentences_and_parallel_translations(tmp_path, monkeypatch):
    monkeypatch.setattr(ud, "TREEBANKS", {"ara": {
        "repo": "UD_Arabic-PUD", "files": ["ar.conllu"], "license": "CC BY-SA 3.0", "title": "UD Arabic",
        "parallel": {"eng": ("UD_English-PUD", "en.conllu")},
    }})  # fmt: skip
    (tmp_path / "ud" / "UD_Arabic-PUD").mkdir(parents=True)
    (tmp_path / "ud" / "UD_Arabic-PUD" / "ar.conllu").write_text(CONLLU, encoding="utf-8")
    (tmp_path / "ud" / "UD_English-PUD").mkdir(parents=True)
    (tmp_path / "ud" / "UD_English-PUD" / "en.conllu").write_text(
        "# sent_id = s1\n# text = A new book.\n1\tA\ta\tDET\t_\t_\t0\troot\t_\t_\n", encoding="utf-8"
    )
    [doc] = list(ud.build(tmp_path))
    page = doc.pages[0]
    assert page.text == "Kitabun jadid.\n  en: A new book.\nBayt."
    s1, s2 = page.items
    assert s1.ref == "UD_Arabic-PUD, s1" and s1.license == "CC BY-SA 3.0"
    assert s1.url.endswith(f"/UD_Arabic-PUD/blob/{ud.TAG}/ar.conllu")
    # só as palavras sintáticas (a contração 1-2 fica de fora), com lema, classe e traços
    assert s1.data["tokens"] == [["Kitab", "kitab", "NOUN", "Case=Nom"], ["un", "un", "PART", ""], ["jadid", "jadid", "ADJ", ""]]
    assert s1.data["translit"] == "kitābun jadīd"
    assert s1.data["translations"] == [{"lang": "eng", "text": "A new book."}]
    assert "translations" not in s2.data


WIKI_HTML = """
<div class="mw-parser-output">
<div class="shortdescription">Grammar of a language</div>
<p>The <b>ergative</b> suffix -k marks the subject.<sup class="reference">[1]</sup></p>
<style>.x{}</style>
<h2 id="Nouns">Nouns</h2>
<p>Gizonak ogia jan du.</p>
<table><tr><th>Case</th><th>Suffix</th></tr><tr><td>ergative</td><td>-k</td></tr></table>
<h3>Plural</h3><ul><li>etxeak</li></ul>
<h2>See also</h2><p>Other things.</p>
</div>
"""


def test_wiki_article_text_sections_and_item(tmp_path, monkeypatch):
    monkeypatch.setattr(wiki, "ARTICLES", {"nor": [("Test grammar", 42)]})
    path = tmp_path / "wikipedia" / "nor" / "Test_grammar.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"parse": {"revid": 42, "text": WIKI_HTML}}), encoding="utf-8")
    [doc] = list(wiki.build(tmp_path))
    text = "\n".join(p.text for p in doc.pages)
    assert "The ergative suffix -k marks the subject." in text and "[1]" not in text
    assert "Grammar of a language" not in text and ".x{}" not in text
    assert "Case | Suffix" in text and "ergative | -k" in text  # a tabela, linha a linha
    assert "etxeak" in text and "Other things" not in text  # para em "See also"
    assert [(lvl, t) for lvl, t, _ in doc.sections] == [(1, "Nouns"), (2, "Plural")]
    [item] = doc.pages[0].items
    assert item.ref == "Test grammar, rev. 42" and item.license == "CC BY-SA 4.0"
    assert item.url == "https://en.wikipedia.org/w/index.php?title=Test_grammar&oldid=42"
    assert (doc.category, doc.meta_lang) == ("gramatica", "eng")

    path.write_text(json.dumps({"parse": {"revid": 43, "text": WIKI_HTML}}), encoding="utf-8")
    with pytest.raises(ValueError):  # não é a revisão fixada
        list(wiki.build(tmp_path))


def test_sources_are_known_and_pick():
    assert set(SOURCES) == {"wikipedia", "tatoeba", "ud"}
    assert [s.id for s in pick(["ud"])] == ["ud"]
    with pytest.raises(KeyError):
        pick(["padt"])
    # todo arquivo de toda fonte tem um caminho só
    paths = [f.path for s in SOURCES.values() for f in s.files]
    assert len(paths) == len(set(paths))


# ---------------------------------------------------------------- download conferido


@pytest.fixture
def raw(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_LDB_DIR", str(tmp_path / "ldb"))
    return tmp_path / "ldb" / "raw"


def _source(*files: RawFile) -> Source:
    return Source(id="fake", name="Fake", version="1", license="CC0", license_url="", attribution="",
                  homepage="", files=files, build=lambda raw: iter(()))  # fmt: skip


def test_fetch_pins_keeps_and_refuses_changes(raw, tmp_path):
    lock = tmp_path / "lock.json"
    served = {"https://x/a": b"one"}
    got: list[str] = []

    def download(url, dest):
        got.append(url)
        dest.write_bytes(served[url])

    src = _source(RawFile("fake/a.txt", "https://x/a"))
    r = fetch.fetch([src], download=download, lock_path=lock)
    assert r == {"kept": [], "downloaded": ["fake/a.txt"], "pinned": ["fake/a.txt"]}
    pin = json.loads(lock.read_text(encoding="utf-8"))["files"]["fake/a.txt"]
    assert pin["size"] == 3 and pin["url"] == "https://x/a"
    assert fetch.verify(src, fetch.load_lock(lock)) == []

    # de novo: o arquivo confere, nada é baixado
    assert fetch.fetch([src], download=download, lock_path=lock)["kept"] == ["fake/a.txt"] and len(got) == 1

    # o arquivo some e a fonte mudou: recusado, sem estragar o que estava fixado
    (raw / "fake" / "a.txt").unlink()
    served["https://x/a"] = b"two"
    with pytest.raises(fetch.FetchError):
        fetch.fetch([src], download=download, lock_path=lock)
    assert not (raw / "fake" / "a.txt").exists() and not (raw / "fake" / "a.txt.part").exists()
    assert fetch.verify(src, fetch.load_lock(lock))  # falta o arquivo

    # --repin: aceita a versão nova e fixa a soma dela
    r = fetch.fetch([src], download=download, lock_path=lock, repin=True)
    assert r["pinned"] == ["fake/a.txt"] and (raw / "fake" / "a.txt").read_bytes() == b"two"
    assert json.loads(lock.read_text(encoding="utf-8"))["files"]["fake/a.txt"]["sha256"] != pin["sha256"]

    # um arquivo mexido à mão não passa na conferência antes de montar
    (raw / "fake" / "a.txt").write_bytes(b"tampered")
    assert any("não confere" in p for p in fetch.verify(src, fetch.load_lock(lock)))


def test_lock_file_pins_every_source_file():
    """O lock.json versionado fixa a soma de cada arquivo de cada fonte (a montagem é reproduzível)."""
    if not fetch.LOCK.is_file():
        pytest.skip("lock.json ainda não foi gerado (isogloss ldb fetch)")
    pins = fetch.load_lock()["files"]
    for s in SOURCES.values():
        for f in s.files:
            assert f.path in pins and pins[f.path]["url"] == f.url and len(pins[f.path]["sha256"]) == 64


# ---------------------------------------------------------------- gravar no banco


def _tatoeba_doc() -> Doc:
    doc = Doc(key="ldb/tatoeba/nor", title="Tatoeba: Norwegian Bokmål sentences", lang="nor",
              category="corpus", meta_lang=None)  # fmt: skip
    pager = Pager(doc, per_page=20)
    for sid, text, tr in [
        (101, "Txakurrak katua ikusi du.", "The dog saw the cat."),
        (102, "Gizonak ogia jan du.", "The man ate the bread."),
        (103, "Haurra lo dago.", "The child is asleep."),
        (104, "Emakumea etorri da gaur goizean.", "The woman came this morning."),
        (105, "Ikasleak liburu berria irakurri du.", "The student read the new book."),
        (106, "Etxe zaharra mendi ondoan dago.", "The old house is next to the mountain."),
    ]:
        pager.add(f"{text}\n  en: {tr}", Item(ref=str(sid), license="CC BY 2.0 FR", author="ola",
                                              url=f"https://tatoeba.org/sentences/show/{sid}"))  # fmt: skip
    return doc


def _wiki_doc() -> Doc:
    doc = wiki.article("nor", "Ergative grammar", 7, """
        <p>The ergative suffix -k marks the subject of transitive verbs, as in Gizonak ogia jan du
        (the man ate the bread): the subject takes -k and the object ogia stays unmarked.</p>
        <h2>History</h2><p>Older texts are irrelevant here and say nothing of the ergative suffix.</p>
        <h2>Ergative case</h2><p>Some more words about the absolutive.</p>""")
    return doc


def test_write_is_idempotent_and_kept_apart_from_the_library(conn, library):
    src = SOURCES["tatoeba"]
    r = store.write(conn, src, [_tatoeba_doc()])
    assert r == {"materials": 1, "pages": 1, "items": 6, "relinked": 0, "removed": 0}
    m = conn.execute("SELECT * FROM materials WHERE key = 'ldb/tatoeba/nor'").fetchone()
    assert (m["origin"], m["collection"], m["rel_dir"], m["category"], m["status"]) == (
        "ldb", "Language-DB-V1", "Language-DB-V1/tatoeba", "corpus", "extracted")
    row = conn.execute("SELECT * FROM ldb_sources WHERE id = 'tatoeba'").fetchone()
    assert row["license"] == "CC BY 2.0 FR" and row["version"] == src.version

    store.write(conn, src, [_tatoeba_doc()])  # de novo: troca, não duplica
    assert conn.execute("SELECT COUNT(*) FROM materials WHERE origin = 'ldb'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM pages_fts WHERE pages_fts MATCH 'katua'").fetchone()[0] == 1

    # a varredura da biblioteca não apaga nem mexe nos materiais da coleção
    scan_library(conn, library, workers=1)
    m2 = conn.execute("SELECT * FROM materials WHERE key = 'ldb/tatoeba/nor'").fetchone()
    assert m2 is not None and m2["status"] == "extracted" and m2["duplicate_of"] is None

    # uma fonte que não traz mais um documento: o material sai
    r = store.write(conn, src, [])
    assert r["removed"] == 1 and not conn.execute("SELECT 1 FROM materials WHERE origin = 'ldb'").fetchone()


def test_item_for_finds_the_sentence_of_a_form(conn):
    store.write(conn, SOURCES["tatoeba"], [_tatoeba_doc()])
    mid = conn.execute("SELECT id FROM materials WHERE origin = 'ldb'").fetchone()[0]
    ref = lambda *forms: conn.execute(  # noqa: E731
        "SELECT ref FROM items WHERE id = ?", (store.item_for(conn, mid, 1, *forms),)
    ).fetchone()
    assert ref("Gizonak")[0] == "102"
    assert ref(None, "haurra")[0] == "103"  # pela segunda forma, sem caixa
    assert store.item_for(conn, mid, 1, "Etxeak") is None
    assert store.item_for(conn, None, None, "x") is None


def test_get_page_lists_the_items_with_their_text(conn):
    store.write(conn, SOURCES["tatoeba"], [_tatoeba_doc()])
    mid = conn.execute("SELECT id FROM materials WHERE origin = 'ldb'").fetchone()[0]
    page = get_page(conn, mid, 1)
    assert page["material"]["origin"] == "ldb"
    assert [i["ref"] for i in page["items"]][:3] == ["101", "102", "103"]
    assert page["items"][1]["text"] == "Gizonak ogia jan du.\n  en: The man ate the bread."
    assert page["items"][0]["source"] == "Tatoeba" and page["items"][0]["license"] == "CC BY 2.0 FR"


# ---------------------------------------------------------------- temas


class LdbModel(FakeModel):
    """Como o modelo falso de test_learn, mas os exemplos só valem onde estão na página."""

    def __call__(self, system, user, schema):
        if schema is prompts.EXTRACT_SCHEMA:
            self.calls.append(schema)
            return {"units": [
                _unit(w, label=lbl, translation=tr, features=[{"key": "caso", "value": c}])
                for w, lbl, tr, c in [
                    ("Gizonak", "ergativo", "o homem", "ERG"), ("ogia", "absolutivo", "o pão", "ABS"),
                    ("Txakurrak", "ergativo", "o cachorro", "ERG"), ("Haurra", "absolutivo", "a criança", "ABS"),
                ]
            ]}  # fmt: skip
        return super().__call__(system, user, schema)


def test_topic_from_ldb_explains_then_finds_whole_sentences(conn):
    store.write(conn, SOURCES["wikipedia"], [_wiki_doc()])
    store.write(conn, SOURCES["tatoeba"], [_tatoeba_doc()])
    tid = topics.create_topic(conn, "nor", "ergatividade")
    stages: list[str] = []
    r = topics.build_topic(conn, tid, llm=LdbModel(), model_label="fake", progress=lambda s, d, t: stages.append(s))
    assert r["corpus"] == 1 and "corpus" in stages  # a rodada de frases, depois das explicações

    t = topics.get_topic(conn, tid)
    by_text = {u["text"]: u for u in t["units"]}
    # da explicação: o artigo, citado com a revisão
    wiki_src = by_text["Gizonak"]["source"]
    assert wiki_src["origin"] == "ldb" and wiki_src["title"] == "Ergative grammar (Wikipedia)"
    assert wiki_src["item"] == {
        "source": "Wikipedia", "ref": "Ergative grammar, rev. 7", "license": "CC BY-SA 4.0",
        "author": "Wikipedia contributors", "url": "https://en.wikipedia.org/w/index.php?title=Ergative_grammar&oldid=7",
    }  # fmt: skip
    # das frases: cada exemplo com a frase em que está
    assert by_text["Txakurrak"]["source"]["item"]["ref"] == "101"
    assert by_text["Haurra"]["source"]["item"]["ref"] == "103"
    assert by_text["Haurra"]["source"]["item"]["url"] == "https://tatoeba.org/sentences/show/103"

    # montar a fonte de novo liga os exemplos aos itens novos
    store.write(conn, SOURCES["tatoeba"], [_tatoeba_doc()])
    again = {u["text"]: u for u in topics.get_topic(conn, tid)["units"]}
    assert again["Txakurrak"]["source"]["item"]["ref"] == "101"


def test_corpus_stays_out_of_explanations_and_meta_languages(conn):
    store.write(conn, SOURCES["tatoeba"], [_tatoeba_doc()])
    assert topics.search_hits(conn, "nor", "Gizonak") == []
    assert len(topics.search_hits(conn, "nor", "Gizonak", corpus=True)) == 1
    assert topics.meta_languages(conn, "nor") == []


# ---------------------------------------------------------------- API


def test_api_lists_sources_with_license_and_counts(api_env):
    from atlas.api import app
    from atlas.db import connect

    conn = connect(api_env.db_path)
    store.write(conn, SOURCES["tatoeba"], [_tatoeba_doc()])
    conn.close()
    with TestClient(app) as client:
        data = client.get("/api/ldb", headers={"X-Atlas-Lang": "en"}).json()
    assert data["collection"] == "Language-DB-V1"
    by_id = {s["id"]: s for s in data["sources"]}
    assert set(by_id) == {"wikipedia", "tatoeba", "ud"}
    tat = by_id["tatoeba"]
    assert tat["items"] == 6 and tat["built_at"] and tat["license"] == "CC BY 2.0 FR"
    assert tat["attribution"].startswith("Sentences from Tatoeba")  # na língua do pedido
    assert tat["materials"][0]["title"] == "Tatoeba: Norwegian Bokmål sentences"
    assert by_id["ud"]["built_at"] is None and by_id["ud"]["items"] == 0


def test_download_waits_when_the_server_is_busy(tmp_path, monkeypatch):
    import io
    import urllib.error

    calls, waits = [], []

    def urlopen(req, timeout):
        calls.append(req.full_url)
        if len(calls) < 3:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"Retry-After": "2"} if len(calls) == 1 else {}, None)
        return io.BytesIO(b"ok")

    monkeypatch.setattr(fetch.urllib.request, "urlopen", urlopen)
    fetch._download("https://x/u", tmp_path / "x", sleep=waits.append)
    assert (tmp_path / "x").read_bytes() == b"ok" and waits == [2.0, 10]  # o Retry-After, depois cada vez mais

    calls.clear()
    monkeypatch.setattr(fetch.urllib.request, "urlopen", lambda req, timeout: (_ for _ in ()).throw(
        urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)))
    with pytest.raises(fetch.FetchError, match="404"):
        fetch._download("https://x/u", tmp_path / "y", sleep=waits.append)


def test_corpus_queries_keep_words_and_word_order():
    assert topics.corpus_queries(["kitaab", "kutub", "Kutub"]) == ["kitaab", "kutub"]
    assert topics.corpus_queries(["I går spiste hun suppen.", "den store"]) == [
        "I går", "går spiste", "spiste hun", "hun suppen", "den store"]  # fmt: skip


def test_wiki_leaves_out_sections_about_other_languages(monkeypatch):
    monkeypatch.setattr(wiki, "OTHER_LANGUAGES", {"Test grammar": {"Nouns"}})
    doc = wiki.article("nor", "Test grammar", 42, WIKI_HTML)
    text = "\n".join(p.text for p in doc.pages)
    assert "ergative suffix" in text and "Gizonak" not in text and "etxeak" not in text
    assert doc.sections == []


def test_relink_follows_an_example_when_pages_move(conn):
    store.write(conn, SOURCES["tatoeba"], [_tatoeba_doc()])
    mid = conn.execute("SELECT id FROM materials WHERE origin = 'ldb'").fetchone()[0]
    tid = topics.create_topic(conn, "nor", "ergatividade")
    conn.execute(
        "INSERT INTO units (topic_id, material_id, page, text, evidence, created_at) VALUES (?, ?, 1, 'Haurra', 'text', '')",
        (tid, mid),
    )
    conn.commit()
    # a mesma fonte, montada com uma frase nova antes, e páginas menores: a frase muda de página
    doc = _tatoeba_doc()
    pager = Pager(doc, max_chars=20)  # uma frase por página
    doc.pages.clear()
    for sid, text in [(100, "Ny setning først."), (101, "Txakurrak katua ikusi du."), (103, "Haurra lo dago.")]:
        pager.add(text, Item(ref=str(sid), license="CC BY 2.0 FR"))
    store.write(conn, SOURCES["tatoeba"], [doc])
    u = conn.execute("SELECT u.page, i.ref FROM units u JOIN items i ON i.id = u.item_id").fetchone()
    assert (u["page"], u["ref"]) == (3, "103")
