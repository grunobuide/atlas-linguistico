"""Pertinência dos exemplos: o alcance do tema, as três conferências (seção da página, rótulo e forma
de base), a conferência na montagem e num tema montado antes dela, e a API."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from atlas.content.text import search_form, translit_fold
from atlas.db import connect
from atlas.learn import prompts, relevance, topics
from tests.test_learn import FakeModel, _unit, extracted  # noqa: F401  (fixture)
from tests.test_topic_paths import _wait_job

SCOPE = {
    "form_label": "plural fracto",
    "base_label": "singular",
    "contrasts": [{"label": "plural regular", "terms": ["sound plural", "suffixed plural"]}],
}


# ---------------------------------------------------------------- alcance


def test_clean_scope_keeps_only_neighbors_that_separate_something():
    raw = {
        "form_label": "  plural   fracto ",
        "base_label": "singular",
        "contrasts": [
            {"label": "Plural fracto", "terms": ["broken plural"]},  # o próprio tema
            {"label": "caso genitivo", "terms": ["genitive"]},  # outra categoria: pode ser um plural fracto
            {"label": "plural regular", "terms": ["sound plural", "plural", "broken plural", "x", "sound plural"]},
            {"label": "plural dual", "terms": ["plural"]},  # só termos gerais: não separa nada
            "lixo",
        ],
    }
    scope = relevance.clean_scope(raw, "Plural fracto", ["broken plural", "plural patterns"])
    assert scope == {
        "form_label": "plural fracto",
        "base_label": "singular",
        "contrasts": [{"label": "plural regular", "terms": ["sound plural"]}],
    }
    # sem alcance no que o modelo devolveu: a forma é o título, nada fica de fora
    assert relevance.clean_scope({}, "Caso ergativo", []) == {"form_label": "Caso ergativo", "base_label": "", "contrasts": []}


def test_a_neighbor_term_leaves_the_search():
    """O modelo pôs "broken plural" na busca de um tema de plural regular e entre os vizinhos: o
    termo é do vizinho. Um termo já conferido nos livros (de um passo de percurso) fica na busca."""
    raw = {"form_label": "plural regular e dual", "base_label": "singular",
           "contrasts": [{"label": "plural fracto", "terms": ["broken plural", "irregular plural", "plural"]}]}  # fmt: skip
    title = "Plural regular e dual"
    queries, scope = relevance.split_queries(raw, title, ["sound plural", "broken plural", "dual number"], [])
    assert queries == ["sound plural", "dual number"]
    assert scope["contrasts"] == [{"label": "plural fracto", "terms": ["broken plural", "irregular plural"]}]
    queries, scope = relevance.split_queries(raw, title, ["sound plural"], ["broken plural"])
    assert queries == ["sound plural", "broken plural"] and scope["contrasts"][0]["terms"] == ["irregular plural"]
    queries, scope = relevance.split_queries(raw, title, ["broken plural"], [])  # a busca não fica vazia
    assert queries == ["broken plural"] and scope["contrasts"][0]["terms"] == ["irregular plural"]


# ---------------------------------------------------------------- as conferências


def _spots(page: str, form: str) -> dict[str, list[int]]:
    _, spots = topics._spots(form, "", search_form(page).casefold(), translit_fold(page), False)
    return spots


def test_section_is_the_nearest_term_before_the_form():
    terms = relevance.anchors(SCOPE, ["broken plural", "plural"])
    assert ("plural", "topic", "plural fracto") not in terms  # geral demais: está em "sound plural"
    page = (
        "The broken plural changes the vowels inside the word: kutub, rijal. " + "Filler. " * 30
        + "The sound plural adds a suffix to the singular: muallimuna, sayyarat. " + "Filler. " * 30
        + "Broken plurals or sound plurals referring to things take the feminine: rasail."
    )  # fmt: skip
    pt = relevance.PageTerms(page, None, terms)
    assert pt.section(_spots(page, "kutub")) is None
    assert pt.section(_spots(page, "sayyarat")) == ("plural regular", "sound plural")
    assert pt.section(_spots(page, "rasail")) is None  # a passagem trata dos dois
    # uma palavra no meio do termo: "sound masculine plural" é "sound plural"; "sound and broken" não
    mid = "The sound masculine plural: muallimuna. (Broken plurals are explained in chapter 21.)"
    assert relevance.PageTerms(mid, None, terms).section(_spots(mid, "muallimuna")) == ("plural regular", "sound plural")
    assert not relevance.term_hits("sound and broken plural", [("sound plural", "contrast", "x")])
    # a forma aparece também na seção do tema: fica
    twice = page + " Compare the broken plural sayyarat."
    assert relevance.PageTerms(twice, None, terms).section(_spots(twice, "sayyarat")) is None
    assert "sound plural" in relevance.section_doubt(("plural regular", "sound plural"))

    # página sem nenhum termo: continua a seção da anterior; com termos, a anterior não conta
    prev = "Filler. " * 20 + "The sound plural adds a suffix:"
    cont = "sayyarat, saaat, taawilat."
    assert relevance.PageTerms(cont, prev, terms).section(_spots(cont, "saaat")) == ("plural regular", "sound plural")
    later = "rijal is irregular. Later the broken plural returns."
    assert relevance.PageTerms(later, prev, terms).section(_spots(later, "rijal")) is None


TABLE = (
    "Examples of inflection in nouns\n"
    "maktab | (1a) triptote | desk, office | k-t-b | makātib | (3) broken plural diptote\n"
    "maktabah | (1b) triptote in -ah | library | k-t-b | maktabāt | (8) sound feminine plural\n"
    "šaǧarah | (1b) triptote in -ah | tree | š-ǧ-r | ʼašǧār | (1a) broken plural triptote\n"
    + "Filler about nouns. " * 12
    + "The sound plural adds endings. Even rijāl (broken plural) is common."
)


def test_the_mark_right_after_the_form():
    """Numa tabela, a classe vem logo depois da forma ("maktabāt | (8) sound feminine plural"), e o
    termo mais próximo antes dela é o da linha anterior: a seção sozinha deixaria passar o plural
    regular. A marca do tema, logo depois da forma, vale mais que a seção."""
    terms = relevance.anchors(SCOPE, ["broken plural"])
    pt = relevance.PageTerms(TABLE, None, terms)

    def mark(form):
        return pt.mark(_spots(TABLE, form), relevance.form_keys(form, "", False))

    assert pt.section(_spots(TABLE, "maktabāt")) is None
    assert mark("maktabāt") == ("contrast", "plural regular", "sound feminine plural")
    assert "“sound feminine plural”" in relevance.mark_doubt(mark("maktabāt"))
    assert mark("makātib")[0] == mark("ʼašǧār")[0] == "topic" and relevance.mark_doubt(mark("makātib")) is None
    assert mark("maktab") is None  # ao lado do singular, a classe dele, sem termo
    assert mark("abāt") is None  # dentro de outra palavra
    # entre parênteses: "rijāl (broken plural)", numa passagem sobre o "sound plural"
    assert pt.section(_spots(TABLE, "rijāl")) == ("plural regular", "sound plural")
    assert mark("rijāl")[0] == "topic"


def test_label_names_the_base_or_a_neighbor():
    assert "forma de base" in relevance.label_doubt("singular feminino", SCOPE)
    assert relevance.label_doubt("singular feminino", SCOPE, paired=True) is None  # o par é o contraste
    assert "outro fenômeno" in relevance.label_doubt("plural regular (feminine)", SCOPE)
    assert relevance.label_doubt("plural fracto (feminine)", SCOPE) is None
    assert relevance.label_doubt("plural", SCOPE) is None
    assert relevance.label_doubt("", SCOPE) is None
    # num tema de aspecto, "imperfeito" no rótulo não faz do exemplo a forma de base
    aspect = {"form_label": "Verbo em aspecto perfeito", "base_label": "Infinitivo do verbo no aspecto imperfeito", "contrasts": []}
    assert relevance.label_doubt("pretérito imperfeito", aspect) is None


def test_base_of_another_example():
    units = [
        {"id": 1, "text": "عُمَّالٌ", "translit": "", "related": {"label": "Singular", "text": "عَامِلٌ", "translit": ""}},
        {"id": 2, "text": "عَامِلٌ", "translit": "", "related": None},
        {"id": 3, "text": "كتب", "translit": "", "related": None},
    ]
    assert relevance.base_doubts(units) == {2: "o livro dá essa forma como singular de عُمَّالٌ"}


# ---------------------------------------------------------------- na montagem e depois

PAGE = (
    "Ergative case. The ergative suffix -k marks the subject of transitive verbs: Gizonak ogia jan du. "
    "Txakurrak katua ikusi du. Emakumeak ogia jan du. Mutilak katua ikusi du. "
    + "Filler about verbs and nouns. " * 12
    + "Absolutive case. The absolutive has no suffix: Haurra lo dago. Emakumea etorri da."
)


class ScopedModel(FakeModel):
    """O modelo dos temas com alcance: o ergativo, sem o caso absolutivo; e exemplos de fora."""

    def __init__(self, conn=None, settings=None):
        super().__init__()

    def __call__(self, system: str, user: str, schema: dict) -> dict:
        if schema is prompts.PLAN_SCHEMA:
            self.calls.append(schema)
            return {
                "title": "Caso ergativo", "summary": "O sujeito de verbos transitivos.",
                "queries": ["ergative suffix"], "features": [],
                "form_label": "caso ergativo", "base_label": "",
                "contrasts": [{"label": "caso absolutivo", "terms": ["absolutive case", "absolutive"]}],
            }  # fmt: skip
        if schema is prompts.SCOPE_SCHEMA:
            self.calls.append(schema)
            return {"form_label": "caso ergativo", "base_label": "",
                    "contrasts": [{"label": "caso absolutivo", "terms": ["absolutive case"]}]}  # fmt: skip
        if schema is prompts.EXTRACT_SCHEMA:
            self.calls.append(schema)
            erg = {"label": "absolutivo", "text": "Emakumea", "translit": ""}
            return {
                "units": [
                    _unit("Gizonak", label="ergativo", translation="o homem", related=erg),
                    _unit("Haurra", label="ergativo", translation="a criança"),  # na seção do absolutivo
                    _unit("Txakurrak", label="ergativo", translation="o cachorro"),
                    _unit("ogia", label="absolutivo", translation="o pão"),  # o rótulo diz que é o vizinho
                    _unit("Emakumeak", label="ergativo", translation="a mulher"),
                    _unit("Mutilak", label="ergativo", translation="o menino"),
                    _unit("Emakumea", label="ergativo", translation="a mulher"),  # a base de Gizonak
                ]
            }  # fmt: skip
        return super().__call__(system, user, schema)

    def close(self):
        pass


def _rewrite_pages(conn) -> None:
    with conn:
        for r in conn.execute("SELECT id, page FROM pages").fetchall():
            text = f"Page {r['page']}. {PAGE}"
            conn.execute("UPDATE pages SET text = ?, search = ? WHERE id = ?", (text, search_form(text), r["id"]))


def test_build_puts_aside_off_topic_examples(extracted):
    conn = extracted
    _rewrite_pages(conn)
    tid = topics.create_topic(conn, "nor", "ergatividade")
    stages = []
    r = topics.build_topic(conn, tid, llm=ScopedModel(), model_label="fake", progress=lambda s, d, n: stages.append(s))
    assert r["units"] == 7 and r["doubted"] == 3 and "check" in stages
    t = topics.get_topic(conn, tid)
    assert t["scope"]["contrasts"][0]["label"] == "caso absolutivo"
    doubts = {u["text"]: u["doubt"] for u in t["units"] if u["hidden"]}
    assert set(doubts) == {"Haurra", "ogia", "Emakumea"}
    assert "“absolutive”" in doubts["Haurra"]  # "The absolutive has no suffix: Haurra"
    assert "rótulo" in doubts["ogia"] and "absolutivo" in doubts["ogia"]
    assert doubts["Emakumea"] == "o livro dá essa forma como absolutivo de Gizonak"
    visible = [u["id"] for u in t["units"] if not u["hidden"]]
    assert len(visible) == 4 and set(i for st in t["discovery"]["steps"] for i in st["unit_ids"]) <= set(visible)

    # o estudante devolve um: ele fica confirmado, e as conferências seguintes não mexem nele
    haurra = next(u["id"] for u in t["units"] if u["text"] == "Haurra")
    assert topics.set_unit_hidden(conn, tid, haurra, False)
    assert relevance.check_units(conn, tid)["doubted"] == 2
    topics.build_topic(conn, tid, llm=ScopedModel(), model_label="fake")  # buscar mais: confere de novo
    u = next(u for u in topics.get_topic(conn, tid)["units"] if u["id"] == haurra)
    assert not u["hidden"] and u["confirmed"] and u["doubt"] is None

    # removido à mão: a conferência não o devolve nem o rotula
    mutilak = next(x["id"] for x in t["units"] if x["text"] == "Mutilak")
    topics.set_unit_hidden(conn, tid, mutilak, True)
    relevance.check_units(conn, tid)
    u = next(u for u in topics.get_topic(conn, tid)["units"] if u["id"] == mutilak)
    assert u["hidden"] and u["doubt"] is None


def test_check_of_a_topic_built_before(extracted):
    """Um tema montado antes da conferência: o modelo dá o alcance, o código confere, e a
    investigação que usava um exemplo posto de lado é refeita."""
    conn = extracted
    _rewrite_pages(conn)
    tid = topics.create_topic(conn, "nor", "ergatividade")
    model = ScopedModel()
    topics.build_topic(conn, tid, llm=model, model_label="fake")
    with conn:  # como antes desta fase: sem alcance, tudo à vista, a investigação com todos
        conn.execute("UPDATE topics SET scope = NULL WHERE id = ?", (tid,))
        conn.execute("UPDATE units SET hidden = 0, doubt = NULL WHERE topic_id = ?", (tid,))
    topics.build_discovery(conn, tid, model)
    in_disc = {i for st in topics.get_topic(conn, tid)["discovery"]["steps"] for i in st["unit_ids"]}

    r = relevance.run_check(conn, tid, None, llm=model)
    assert model.calls.count(prompts.SCOPE_SCHEMA) == 1
    assert r["doubted"] == 3 and r["discovery"] and set(r["hidden"]) & in_disc
    t = topics.get_topic(conn, tid)
    hidden = {u["id"] for u in t["units"] if u["hidden"]}
    assert not {i for st in t["discovery"]["steps"] for i in st["unit_ids"]} & hidden

    # de novo: o alcance já existe (sem modelo) e nada muda
    r = relevance.run_check(conn, tid, None, llm=model)
    assert model.calls.count(prompts.SCOPE_SCHEMA) == 1 and r["hidden"] == [] and r["doubted"] == 3


def test_check_reads_the_mark_in_a_table(extracted):
    """A conferência de um tema com a página em tabela: sai o plural regular marcado na linha, e
    fica o plural fracto marcado entre parênteses, mesmo depois de um termo do vizinho."""
    conn = extracted
    page = conn.execute("SELECT id, material_id, page FROM pages ORDER BY id LIMIT 1").fetchone()
    with conn:
        conn.execute("UPDATE pages SET text = ?, search = ? WHERE id = ?", (TABLE, search_form(TABLE), page["id"]))
    tid = topics.create_topic(conn, "nor", "plural fracto")
    with conn:
        conn.execute("UPDATE topics SET queries = ?, scope = ? WHERE id = ?",
                     (json.dumps(["broken plural"]), json.dumps(SCOPE), tid))  # fmt: skip
        for text in ("makātib", "maktabāt", "ʼašǧār", "rijāl"):
            conn.execute(
                "INSERT INTO units (topic_id, material_id, page, text, translit, label, evidence, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'plural fracto', 'text', '2026-01-01')",
                (tid, page["material_id"], page["page"], text, text),
            )
    r = relevance.check_units(conn, tid)
    assert r["checked"] == 4 and r["doubted"] == 1
    doubts = {u["text"]: u["doubt"] for u in topics.get_topic(conn, tid)["units"] if u["hidden"]}
    assert set(doubts) == {"maktabāt"} and "sound feminine plural" in doubts["maktabāt"]


FILLER = " Filler about the grammar of the language." * 8
EN_VERBS = "The sound plural is not a verb form. Form XI of the verb, اِفْعَالَّ ifʿālla, gives احمارّ 'turn red'." + FILLER
AR_PLURALS = "من أوزان جمع التكسير للقلة وزن أفعال، مثل أقلام وأبواب." + " نص عن قواعد اللغة." * 20


def _book(conn, title: str, meta_lang: str | None, text: str | list[str], category: str = "gramatica",
          lang: str = "ara") -> int:  # fmt: skip
    pages = [text] if isinstance(text, str) else text
    with conn:
        mid = conn.execute(
            "INSERT INTO materials (key, title, collection, rel_dir, lang, meta_lang, category, kind, format, "
            "file_count, size, download, status, seen_scan, updated_at, pages, text_pages) "
            "VALUES (?, ?, 'x', 'x', ?, ?, ?, 'document', 'pdf', 1, 1, 'complete', 'ready', 1, "
            "'2026-01-01', ?, ?)",
            (f"{lang}/{title}", title, lang, meta_lang, category, len(pages), len(pages)),
        ).lastrowid
        for n, page in enumerate(pages, 1):
            conn.execute("INSERT INTO pages (material_id, page, text, search, source) VALUES (?, ?, ?, ?, 'text')",
                         (mid, n, page, search_form(page)))  # fmt: skip
    return mid


def _examples(conn, tid: int, scope: dict, queries: list[str], examples: list[tuple[int, int, str]]) -> None:
    """(material, página, forma) de cada exemplo do tema."""
    with conn:
        conn.execute("UPDATE topics SET queries = ?, scope = ? WHERE id = ?",
                     (json.dumps(queries), json.dumps(scope), tid))  # fmt: skip
        for mid, page, text in examples:
            conn.execute(
                "INSERT INTO units (topic_id, material_id, page, text, label, evidence, created_at) "
                "VALUES (?, ?, ?, ?, 'oração', 'text', '2026-01-01')",
                (tid, mid, page, text),
            )


def test_a_one_word_term_in_the_script_of_the_language_is_a_form(conn):
    """Sem as vogais, "أفعال" (o padrão afʿāl de um plural) é também o اِفْعَالَّ de uma tabela de
    verbos. Num livro que explica em inglês, o termo é uma forma: não busca páginas nem diz de que
    seção é o exemplo. Num livro escrito em árabe, continua sendo o nome do padrão."""
    assert relevance.form_term("أفعال", "Arab")
    assert not relevance.form_term("جمع التكسير", "Arab") and not relevance.form_term("broken plural", "Arab")
    assert not relevance.form_term("inversjon", "Latn")  # na escrita latina, a escrita não separa as línguas

    english = _book(conn, "Arabic verbs", "eng", EN_VERBS)
    arabic = _book(conn, "النحو", "ara", AR_PLURALS)
    tid = topics.create_topic(conn, "ara", "plural fracto")
    assert {p.material_id for p in topics.select_pages(conn, tid, "ara", ["أفعال"], 10)} == {arabic}
    assert {p.material_id for p in topics.select_pages(conn, tid, "ara", ["sound plural"], 10)} == {english}

    # na página em inglês, o termo mais próximo antes do verbo é "sound plural", não "أفعال"
    with conn:
        conn.execute("UPDATE topics SET queries = ?, scope = ? WHERE id = ?",
                     (json.dumps(["أفعال"]), json.dumps(SCOPE), tid))  # fmt: skip
        conn.execute(
            "INSERT INTO units (topic_id, material_id, page, text, label, evidence, created_at) "
            "VALUES (?, ?, 1, 'احمارّ', 'plural fracto', 'text', '2026-01-01')",
            (tid, english),
        )
    assert relevance.check_units(conn, tid)["doubted"] == 1
    assert "sound plural" in topics.get_topic(conn, tid)["units"][0]["doubt"]


def test_a_page_that_names_nothing(conn):
    """A busca pelo significado achou, para "irregular plural", uma tabela de verbos que não fala de
    plural: o exemplo dela sai. Numa página de frases do corpus, os exemplos vêm da busca das
    próprias formas, e a página não precisa nomear o tema."""
    verbs = _book(conn, "Arabic verbs", "eng", "Form III of doubled verbs: فالَّ fālla, passive فُولَّ fūlla." + FILLER)
    plurals = _book(conn, "Arabic nouns", "eng", "The broken plural changes the stem: كتب kutub." + FILLER)
    sentences = _book(conn, "Tatoeba", None, "هذه كتب جديدة." + " جملة أخرى." * 40, category="corpus")
    tid = topics.create_topic(conn, "ara", "plural fracto")
    with conn:
        conn.execute("UPDATE topics SET queries = ?, scope = ? WHERE id = ?",
                     (json.dumps(["broken plural"]), json.dumps(SCOPE), tid))  # fmt: skip
        for mid, text in ((verbs, "فُولَّ"), (plurals, "كتب"), (sentences, "كتب")):
            conn.execute(
                "INSERT INTO units (topic_id, material_id, page, text, label, evidence, created_at) "
                "VALUES (?, ?, 1, ?, 'plural fracto', 'text', '2026-01-01')",
                (tid, mid, text),
            )
    assert relevance.check_units(conn, tid)["doubted"] == 1
    doubts = {u["source"]["material_id"]: u["doubt"] for u in topics.get_topic(conn, tid)["units"]}
    assert doubts[plurals] is None and doubts[sentences] is None
    assert doubts[verbs] == "a página não nomeia o tema nem um fenômeno vizinho"


V2 = {
    "form_label": "oração com o verbo em segunda posição",
    "base_label": "",
    "contrasts": [{"label": "verbo no fim da subordinada", "terms": ["final verb position"]}],
}


def test_a_form_from_an_earlier_section(conn):
    """Os compostos do fim de uma seção ("Smør brød", separado por engano) vêm no alto de uma página
    que só bem depois passa à ordem das palavras: saem. Ficam a frase logo antes do termo (a mesma
    passagem), a do alto de uma página cuja anterior termina no tema (a seção continua) e a que
    abre uma seção nova numa página que nomeia o tema, depois de uma anterior que termina num
    vizinho (a página nomeia algo: o fim da anterior não diz de que seção ela é)."""
    far = FILLER * 2
    assert len(far) > relevance.AHEAD
    norwegian = _book(conn, "Norwegian", "eng", [
        "Compound words are written together." + FILLER,
        "Smør brød ('Smear bread') instead of Smørbrød ('Sandwich')." + far + "\nWord order\nThe V2 rule: Jeg spiser fisk i dag.",
        "Hun sang høyt." + far + " Again the V2 rule.",
    ], lang="nor")  # fmt: skip
    clauses = _book(conn, "Clauses", "eng", [
        "Subordinate clauses keep the final verb position." + FILLER,
        "Main clauses\nI dag spiser jeg fisk.\nThe finite verb comes second: the V2 rule." + FILLER,
    ], lang="nor")  # fmt: skip
    tid = topics.create_topic(conn, "nor", "verbo em segunda posição")
    _examples(conn, tid, V2, ["V2 rule"], [
        (norwegian, 2, "Smør brød"), (norwegian, 2, "Jeg spiser fisk i dag"), (norwegian, 3, "Hun sang høyt"),
        (clauses, 2, "I dag spiser jeg fisk"),
    ])  # fmt: skip
    assert relevance.check_units(conn, tid)["doubted"] == 1
    doubts = {u["text"]: u["doubt"] for u in topics.get_topic(conn, tid)["units"]}
    assert doubts.pop("Smør brød") == (
        "na página, a forma vem numa seção anterior, longe de “v2 rule”, o primeiro termo que a página nomeia"
    )
    assert set(doubts.values()) == {None}


def test_a_lone_word_in_a_topic_of_sentences(conn):
    """Num tema de frases, a palavra que o modelo tirou de uma frase do corpus ("spiser") sai; a
    conferência seguinte a deixa de lado (a palavra conta na proporção). Num tema de palavras, como
    o do plural, a palavra só é o exemplo de sempre."""
    corpus = _book(conn, "Tatoeba", None, "Jeg spiser fisk i dag. I dag spiser jeg fisk. Hun sang høyt.",
                   category="corpus", lang="nor")  # fmt: skip
    tid = topics.create_topic(conn, "nor", "verbo em segunda posição")
    _examples(conn, tid, V2, ["V2 rule"], [
        (corpus, 1, "Jeg spiser fisk i dag"), (corpus, 1, "I dag spiser jeg fisk"), (corpus, 1, "Hun sang høyt"),
        (corpus, 1, "spiser"),
    ])  # fmt: skip
    for _ in range(2):
        relevance.check_units(conn, tid)
        doubts = {u["text"]: u["doubt"] for u in topics.get_topic(conn, tid)["units"]}
        assert doubts.pop("spiser") == "o tema é de frases, e o exemplo é uma palavra só"
        assert set(doubts.values()) == {None}

    plurals = _book(conn, "Arabic corpus", None, "هذه كتب وأقلام جديدة.", category="corpus")
    words = topics.create_topic(conn, "ara", "plural fracto")
    _examples(conn, words, SCOPE, ["broken plural"], [(plurals, 1, "كتب"), (plurals, 1, "أقلام"), (plurals, 1, "كتب جديدة")])
    assert relevance.check_units(conn, words)["doubted"] == 0


def test_api_check(api_env, monkeypatch):
    from atlas.ai import providers
    from atlas.api import app
    from atlas.catalog.scan import scan_library
    from atlas.content.extract import extract_materials

    conn = connect(api_env.db_path)
    scan_library(conn, api_env.library_root, workers=1)
    extract_materials(conn, api_env.library_root, langs=["nor"], workers=1)
    _rewrite_pages(conn)
    tid = topics.create_topic(conn, "nor", "ergatividade")
    topics.build_topic(conn, tid, llm=ScopedModel(), model_label="fake")
    with conn:
        conn.execute("UPDATE topics SET scope = NULL WHERE id = ?", (tid,))
        conn.execute("UPDATE units SET hidden = 0, doubt = NULL WHERE topic_id = ?", (tid,))
    client = TestClient(app)

    t = client.get(f"/api/topics/{tid}").json()
    assert t["scope"] is None and t["check"] == {"running": False}
    r = client.post(f"/api/topics/{tid}/check")
    assert r.status_code == 400 and "mock" in r.json()["detail"]  # o alcance vem do modelo
    assert client.post("/api/topics/999/check").status_code == 404

    monkeypatch.setattr(providers, "JsonModel", ScopedModel)
    assert client.post(f"/api/topics/{tid}/check").status_code == 202
    job = _wait_job(conn, "check", tid)
    assert job["error"] is None and job["result"]["doubted"] == 3
    t = client.get(f"/api/topics/{tid}").json()
    assert t["scope"]["form_label"] == "caso ergativo" and t["check"]["status"] == "done"
    doubted = [u for u in t["units"] if u["doubt"]]
    assert len(doubted) == 3 and all(u["hidden"] for u in doubted)
    r = client.patch(f"/api/topics/{tid}/units/{doubted[0]['id']}", json={"hidden": False})
    assert r.status_code == 200
    u = next(u for u in client.get(f"/api/topics/{tid}").json()["units"] if u["id"] == doubted[0]["id"])
    assert u["confirmed"] and not u["hidden"] and u["doubt"] is None
    assert json.loads(conn.execute("SELECT scope FROM topics WHERE id = ?", (tid,)).fetchone()[0])["contrasts"]
    conn.close()
