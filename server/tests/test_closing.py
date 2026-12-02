from __future__ import annotations

import asyncio
import json
import random

import pytest
from fastapi.testclient import TestClient

from atlas.ai.errors import ProviderError
from atlas.learn import closing, exercises, memory, profile, sessions, topics
from tests.test_learn import FakeModel, extracted  # noqa: F401  (fixture)
from tests.test_memory import topic  # noqa: F401  (fixture)


class FakeJson:
    """Modelo assíncrono de JSON: devolve `data` e guarda os prompts."""

    def __init__(self, data: dict | None = None, error: str | None = None):
        self.data, self.error, self.calls = data or {}, error, []

    async def __call__(self, system: str, user: str, schema: dict) -> dict:
        self.calls.append({"system": system, "user": user, "schema": schema})
        if self.error:
            raise ProviderError(self.error)
        return self.data


BALANCE = {
    "discoveries": ["O sufixo -k marca o sujeito de verbo transitivo.", "  "],
    "demonstrated": [
        {"text": "-k aparece com verbos transitivos", "step": 1, "quote": "“o verbo é  Transitivo”"},
        {"text": "item de etapa inexistente", "step": 9, "quote": "x"},
        {"text": "previu Txakurrak", "step": 2, "quote": "Txakurrak leva -k"},
        {"text": "ideia que veio do tutor", "step": 1, "quote": "teste nos dados novos"},
    ],
    "introduced": [
        {"text": "O absolutivo não tem marca.", "via": "síntese"},
        {"text": "Olhar o verbo ajuda.", "via": "PISTA"},
        {"text": "Concordância", "via": "outra coisa"},
    ],
    "difficulties": ["Confundiu -a (artigo) com marca de caso."],
}


def _close(conn, tid, sid, steps, llm=None):
    """Uma investigação com estas respostas (e pistas e retornos do tutor), encerrada com o
    balanço de `llm` (sem `llm`: registrada sem interpretação). None se foi descartada."""
    sessions.start(conn, tid, session_id=sid)
    for st in steps:
        for _ in range(st.get("hints", 0)):
            sessions.open_hint(conn, sid)
        sessions.record_answer(conn, sid, st["step"], st["answer"])
        sessions.set_tutor(conn, sid, st["step"], text=st.get("tutor"))
    if sessions.request_close(conn, sid) == "discarded":
        return None
    if llm:
        asyncio.run(closing.summarize(conn, sid, llm=llm, model_label="fake/json"))
    else:
        closing.finalize(conn, sid)
    return sessions.get_session(conn, sid)


def test_session_lifecycle(topic):
    conn, tid, u = topic
    # sem resposta, encerrar descarta a sessão
    assert _close(conn, tid, "d0", []) is None
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0

    # um exemplo ocultado antes de começar não aparece na investigação
    with conn:
        conn.execute("UPDATE units SET hidden = 1 WHERE id = ?", (u["Haurra"]["id"],))
    s = sessions.start(conn, tid, session_id="a1")
    assert s["status"] == "active" and s["step_index"] == 0 and s["step_count"] == 3 and s["next"] is None
    assert [x["text"] for st in s["activity"] for x in st["units"]].count("Haurra") == 0
    # começar de novo devolve a mesma sessão; ela aparece como em andamento
    assert sessions.start(conn, tid)["id"] == "a1" and sessions.active_brief(conn, tid)["id"] == "a1"
    assert sessions.list_active(conn)[0]["topic"]["id"] == tid

    # pistas: só as que existem; respostas: em ordem, não vazias, e não na síntese
    for _ in range(3):
        sessions.open_hint(conn, "a1")
    assert sessions.get_session(conn, "a1")["hints"] == 1
    for step, answer in ((1, "fora de ordem"), (0, "   ")):
        with pytest.raises(ValueError):
            sessions.record_answer(conn, "a1", step, answer)
    req = sessions.record_answer(conn, "a1", 0, "O -k   marca o agente.")
    assert req.step_index == 0 and req.step_count == 3 and req.topic_id == tid and req.user_answer == "O -k marca o agente."
    assert any("— absolutivo: Emakumea" in d.text for d in req.data)
    assert sessions.record_answer(conn, "a1", 0, "de novo") is None  # clique duplo: nada muda
    s = sessions.get_session(conn, "a1")
    a = s["answers"][0]
    assert s["step_index"] == 1 and s["hints"] == 0 and a["hints"] == 1 and a["pending"]
    # a hipótese entra na memória quando é escrita
    assert memory.topic_memory(conn, tid)["sessions"][0]["active"]

    # sem retorno do tutor por muito tempo, a resposta fica sem retorno (e guardada)
    with conn:
        old = json.loads(conn.execute("SELECT answers FROM sessions WHERE id = 'a1'").fetchone()[0])
        old[0]["at"] = "2026-01-01T00:00:00+00:00"
        conn.execute("UPDATE sessions SET answers = ? WHERE id = 'a1'", (json.dumps(old),))
    a = sessions.get_session(conn, "a1")["answers"][0]
    assert "pending" not in a and a["failed"] == sessions.NO_REPLY  # em português nos testes
    sessions.set_tutor(conn, "a1", 0, text="Teste nos dados novos.", sources=[{"title": "L", "page": 1}])
    a = sessions.get_session(conn, "a1")["answers"][0]
    assert a["tutor"] == "Teste nos dados novos." and a["failed"] is None and a["sources"][0]["page"] == 1

    with pytest.raises(ValueError):
        sessions.record_answer(conn, "a1", 2, "síntese não se responde")
    assert sessions.record_answer(conn, "a1", 1, "previsão") is not None

    # no perfil, a investigação em andamento vem antes de tudo
    lang = conn.execute("SELECT lang FROM topics WHERE id = ?", (tid,)).fetchone()[0]
    r = profile.profile(conn, lang)["resume"][0]
    assert (r["kind"], r["session_id"], r["step"], r["steps"]) == ("continue", "a1", 3, 3)

    # encerrada: não aceita mais respostas; refazer o balanço não faz nada
    assert sessions.request_close(conn, "a1") == "closing"
    assert sessions.get_session(conn, "a1")["activity"] is None
    with pytest.raises(sessions.NotActive):
        sessions.open_hint(conn, "a1")
    llm = FakeJson(BALANCE)
    asyncio.run(closing.summarize(conn, "a1", llm=llm, model_label="fake/json"))
    asyncio.run(closing.summarize(conn, "a1", llm=llm, model_label="fake/json"))
    assert len(llm.calls) == 1 and sessions.request_close(conn, "a1") == "closed"
    s = sessions.get_session(conn, "a1")
    assert s["status"] == "closed" and s["ended_at"] and s["next"]["kind"] == "practice"
    assert sessions.active_id(conn, tid) is None and memory.topic_memory(conn, tid)["sessions"][0]["closed"]
    with pytest.raises(LookupError):
        sessions.record_answer(conn, "nada", 0, "x")


def test_close_session_balance(topic):
    conn, tid, _ = topic
    llm = FakeJson(BALANCE)
    steps = [
        {"step": 0, "answer": "O -k aparece quando o verbo é transitivo.", "hints": 1, "tutor": "Teste nos dados novos."},
        {"step": 1, "answer": "Txakurrak leva -k.", "hints": 0},
    ]
    s = _close(conn, tid, "d1", steps, llm)
    assert s["topic"]["id"] == tid and s["model"] == "fake/json" and s["error"] is None
    assert [st["index"] for st in s["steps"]] == [0, 1]
    assert s["steps"][0]["hints"] == ["Olhe o verbo."] and s["steps"][0]["forms"]
    sm = s["summary"]
    assert [d["text"] for d in sm["discoveries"]] == [BALANCE["discoveries"][0]]
    # etapa 1 (índice 0) teve pista; a etapa 9 não existe; o trecho citado tem de estar na resposta
    assert sm["demonstrated"] == [
        {"text": "-k aparece com verbos transitivos", "step": 0, "quote": "o verbo é Transitivo", "aided": True},
        {"text": "previu Txakurrak", "step": 1, "quote": "Txakurrak leva -k", "aided": False},
    ]
    # sem trecho da resposta, a ideia foi só apresentada; o estudante viu a síntese; via
    # desconhecida → tutor
    assert [(i["text"][:5], i["via"]) for i in sm["introduced"]] == [
        ("ideia", "tutor"), ("O abs", "síntese"), ("Olhar", "pista"), ("Conco", "tutor")
    ]
    assert s["next"]["kind"] == "practice" and s["next"]["state"] == "aided"

    user = llm.calls[0]["user"]
    assert "Etapa 1 (Observação)" in user and "Pistas abertas antes da resposta: Olhe o verbo." in user
    assert "O estudante viu a síntese." in user

    # as hipóteses entram na memória uma vez só, e a sessão aparece encerrada no mapa
    asyncio.run(closing.summarize(conn, "d1", llm=llm, model_label="fake/json"))
    assert len(llm.calls) == 1
    n = conn.execute("SELECT COUNT(*) FROM attempts WHERE session = 'd1' AND exercise = 'discovery'").fetchone()[0]
    assert n == 2
    m = memory.topic_memory(conn, tid)
    assert m["state"] == "aided" and m["sessions"][0]["closed"] and len(m["sessions"][0]["hypotheses"]) == 2


def test_close_without_synthesis_and_failures(topic):
    conn, tid, _ = topic
    # só a observação: a síntese não foi vista, então nada "via síntese"
    s = _close(conn, tid, "d2", [{"step": 0, "answer": "O -k aparece quando o verbo é transitivo"}], FakeJson(BALANCE))
    assert [i["via"] for i in s["summary"]["introduced"]] == ["tutor", "pista", "tutor"]
    assert [d["step"] for d in s["summary"]["demonstrated"]] == [0]

    # modelo falhou: a sessão fica registrada, sem balanço
    s = _close(conn, tid, "d3", [{"step": 0, "answer": "hipótese"}], FakeJson(error="tempo esgotado"))
    assert s["summary"] is None and s["error"] == "tempo esgotado" and s["model"] is None
    # sem modelo (mock)
    s = _close(conn, tid, "d4", [{"step": 0, "answer": "hipótese"}])
    assert s["summary"] is None and s["error"] is None


def test_a_hint_does_not_give_the_prediction_away(topic):
    conn, tid, u = topic
    act = conn.execute("SELECT id, content FROM activities WHERE topic_id = ?", (tid,)).fetchone()
    content = json.loads(act["content"])
    content["steps"][0]["hints"] = ["Olhe o verbo.", "Com verbo transitivo, emakumea vira “gizonak”."]
    content["steps"][1]["hints"] = ["A forma de base é katua.", "O livro traz: Txakurrak."]
    # com previsão (pares absolutivo → ergativo), sai a pista que traz uma forma a prever, em
    # qualquer etapa; a que cita a forma de base fica
    content["steps"][1]["unit_ids"] = [u["Gizonak"]["id"], u["Txakurrak"]["id"]]
    with conn:
        conn.execute("UPDATE activities SET content = ? WHERE id = ?", (json.dumps(content), act["id"]))
    s = sessions.start(conn, tid, session_id="h1")
    assert [st["hints"] for st in s["activity"][:2]] == [["Olhe o verbo."], ["A forma de base é katua."]]
    # a pista que sai não conta: uma só para abrir
    for _ in range(2):
        sessions.open_hint(conn, "h1")
    assert sessions.get_session(conn, "h1")["hints"] == 1


def test_a_piece_of_the_sentence_is_not_its_pair():
    assert topics.counterpart("kutub", "kitāb") and topics.counterpart("bābu l-bayti", "bāb")
    assert topics.counterpart("I dag spiser jeg fisk", "Jeg spiser fisk i dag")
    assert not topics.counterpart("I dag spiser jeg fisk", "I dag")
    assert not topics.counterpart("Wo sind meine Schuhe", "Wo")
    assert not topics.counterpart("anrufen", "Ruf mich morgen an")


def test_a_fragment_pair_is_not_predicted_nor_practised(topic):
    conn, tid, u = topic
    gid, tid_k = u["Gizonak"]["id"], u["Txakurrak"]["id"]
    # o modelo deu, como forma relacionada da frase, o sujeito dela
    with conn:
        conn.execute("UPDATE units SET text = ?, related = ? WHERE id = ?",
                     ("Gizonak ogia jan du", json.dumps({"label": "sujeito", "text": "Gizonak", "translit": ""}), gid))
    units = {x["id"]: x for x in topics.list_units(conn, tid)}
    assert units[gid]["related"] is None and units[tid_k]["related"]["text"] == "katua"  # o par de palavras fica
    # a prática não pede a frase a partir do sujeito
    transform = exercises._topic_items(conn, tid, random.Random(0))["transform"]
    assert gid not in {x["unit_id"] for x in transform} and tid_k in {x["unit_id"] for x in transform}
    # e, na investigação, a etapa com a frase vira verificação: nada é conferido como previsão
    act = conn.execute("SELECT id, content FROM activities WHERE topic_id = ?", (tid,)).fetchone()
    content = json.loads(act["content"])
    content["steps"][1]["unit_ids"] = [gid, tid_k]
    with conn:
        conn.execute("UPDATE activities SET content = ? WHERE id = ?", (json.dumps(content), act["id"]))
    s = _close(conn, tid, "f1", [{"step": 0, "answer": "x"}, {"step": 1, "answer": "gizonak ogia jan du, txakurrak"}])
    assert s["steps"][1]["checked"] is None


def test_predictions_checked_against_book(topic):
    conn, tid, u = topic
    # etapa de teste com pares (absolutivo → ergativo): o estudante prevê as formas do livro
    act = conn.execute("SELECT id, content FROM activities WHERE topic_id = ?", (tid,)).fetchone()
    content = json.loads(act["content"])
    content["steps"][1]["unit_ids"] = [u["Gizonak"]["id"], u["Txakurrak"]["id"]]
    with conn:
        conn.execute("UPDATE activities SET content = ? WHERE id = ?", (json.dumps(content), act["id"]))

    llm = FakeJson(BALANCE)
    s = _close(conn, tid, "d6", [{"step": 0, "answer": "O -k aparece quando o verbo é transitivo."},
                                 {"step": 1, "answer": "gizonak, katuak", "hints": 0}], llm)  # fmt: skip
    st = s["steps"][1]
    assert [(c["text"], c["found"]) for c in st["checked"]] == [("Gizonak", True), ("Txakurrak", False)]
    assert s["steps"][0]["checked"] is None
    sm = s["summary"]
    # a previsão certa vira evidência conferida; a errada, dificuldade; o modelo não julga previsões
    assert sm["demonstrated"][0] == {
        "text": "Você previu Gizonak a partir de Emakumea, como no livro.", "step": 1, "aided": False, "checked": True
    }
    assert [d["step"] for d in sm["demonstrated"]] == [1, 0]
    assert sm["difficulties"][0] == {"text": "Para katua, o livro traz Txakurrak; a sua previsão foi outra.", "checked": True}
    # a dificuldade do modelo que repete uma previsão conferida sai
    llm2 = FakeJson(BALANCE | {"difficulties": ["Você previu katuak, não Txakurrak.", "Outra coisa."]})
    s = _close(conn, tid, "d7", [{"step": 0, "answer": "x"}, {"step": 1, "answer": "katuak"}], llm2)
    assert [d["text"] for d in s["summary"]["difficulties"]][2:] == ["Outra coisa."]  # 2 previsões erradas
    # e a que contradiz uma previsão que o livro confirma também sai
    llm3 = FakeJson(BALANCE | {"difficulties": ["Previu gizonak, mas o certo seria outra forma.", "Outra coisa."]})
    s = _close(conn, tid, "d8", [{"step": 0, "answer": "x"}, {"step": 1, "answer": "gizonak"}], llm3)
    assert [d["text"] for d in s["summary"]["difficulties"]] == [
        "Para katua, o livro traz Txakurrak; a sua previsão foi outra.", "Outra coisa."
    ]
    assert "Previsões conferidas com o livro: Gizonak: certa (a forma está na resposta); Txakurrak: errada" in llm.calls[0]["user"]


def test_a_prediction_may_be_another_form_the_book_gives(topic):
    """baḥr tem dois plurais no livro, biḥār e buḥūr: prever o que a etapa não mostra também é
    prever o que o livro diz. Um exemplo removido do tema não conta."""
    conn, tid, u = topic
    act = conn.execute("SELECT id, content FROM activities WHERE topic_id = ?", (tid,)).fetchone()
    content = json.loads(act["content"])
    content["steps"][1]["unit_ids"] = [u["Gizonak"]["id"], u["Txakurrak"]["id"]]
    other = {"label": "absolutivo", "text": "katua", "translit": ""}
    with conn:
        conn.execute("UPDATE activities SET content = ? WHERE id = ?", (json.dumps(content), act["id"]))
        conn.execute("UPDATE units SET related = ? WHERE id = ?", (json.dumps(other), u["Haurra"]["id"]))

    s = _close(conn, tid, "d9", [{"step": 0, "answer": "x"}, {"step": 1, "answer": "gizonak, haurra"}], FakeJson(BALANCE))
    assert [(c["text"], c["found"]) for c in s["steps"][1]["checked"]] == [("Gizonak", True), ("Haurra", True)]
    assert {"text": "Você previu Haurra a partir de katua, como no livro.", "step": 1, "aided": False, "checked": True} in s["summary"]["demonstrated"]
    assert not [d for d in s["summary"]["difficulties"] if d.get("checked")]

    topics.set_unit_hidden(conn, tid, u["Haurra"]["id"], True)
    s = _close(conn, tid, "d10", [{"step": 0, "answer": "x"}, {"step": 1, "answer": "gizonak, haurra"}], FakeJson(BALANCE))
    assert [(c["text"], c["found"]) for c in s["steps"][1]["checked"]] == [("Gizonak", True), ("Txakurrak", False)]


def test_corrections_return_to_tutor(topic):
    conn, tid, _ = topic
    _close(conn, tid, "d1", [{"step": 0, "answer": "hipótese"}], FakeJson(BALANCE))
    with pytest.raises(ValueError):
        closing.correct(conn, "d1", "difficulties", 5, "x")
    with pytest.raises(ValueError):
        closing.correct(conn, "d1", "outra", 0, "x")
    assert closing.correct(conn, "nada", "difficulties", 0, "x") is None

    s = closing.correct(conn, "d1", "difficulties", 0, "  Não confundi: o -a é artigo,   eu sei. ")
    assert s["summary"]["difficulties"][0]["correction"] == "Não confundi: o -a é artigo, eu sei."
    cs = closing.corrections(conn, tid)
    assert cs == [{"claim": BALANCE["difficulties"][0], "correction": "Não confundi: o -a é artigo, eu sei."}]

    # o próximo balanço recebe a correção
    llm = FakeJson(BALANCE)
    _close(conn, tid, "d5", [{"step": 0, "answer": "outra hipótese"}], llm)
    assert "o estudante corrigiu: \"Não confundi" in llm.calls[0]["user"]

    # e o retorno do tutor durante a investigação também
    from atlas.ai.prompts import TutorRequest, build_user_prompt

    req = TutorRequest(language="Basco", topic="Caso", userAnswer="x", topicId=tid)
    assert "Não confundi" in build_user_prompt(req, [], cs)

    assert "correction" not in closing.correct(conn, "d1", "difficulties", 0, "  ")["summary"]["difficulties"][0]
    assert closing.brief(conn, ["d1", "d5"])["d5"]["difficulties"] == 1


def test_language_profile(topic):
    conn, tid, u = topic
    lang = conn.execute("SELECT lang FROM topics WHERE id = ?", (tid,)).fetchone()[0]
    p = profile.profile(conn, lang)
    assert p["language"]["code"] == lang and p["goals"] == ""
    assert p["topics"][0]["state"] == "presented" and p["sessions"] == []
    assert p["resume"] == [{"topic_id": tid, "title": "Caso ergativo", "kind": "investigate", "missing": 3, "order": 1}]
    assert p["materials"]["total"] >= 1 and p["materials"]["used"][0]["units"] == 4

    exercises.check_answer(conn, tid, unit_id=u["Gizonak"]["id"], exercise="transform", key=None, answer="gizonak", session="p1")
    exercises.check_answer(conn, tid, unit_id=u["ogia"]["id"], exercise="meaning", key=None, answer="errado", session="p1")
    exercises.check_answer(conn, tid, unit_id=u["Haurra"]["id"], exercise="transform", key=None, answer="x", session="p1")  # 1º erro: sem nota
    _close(conn, tid, "d1", [{"step": 0, "answer": "hipótese"}, {"step": 1, "answer": "previsão"}])

    p = profile.profile(conn, lang)
    sk = {s["key"]: s for s in p["skills"]}
    assert (sk["forms"]["answers"], sk["forms"]["first"], sk["forms"]["units"]) == (1, 1, 1)
    assert (sk["meaning"]["answers"], sk["meaning"]["wrong"]) == (1, 1)
    assert (sk["analysis"]["hypotheses"], sk["analysis"]["sessions"], sk["analysis"]["answers"]) == (2, 1, 0)
    assert sk["listening"]["answers"] == 0 and sk["listening"]["last_at"] is None
    assert {s["mode"] for s in p["sessions"]} == {"practice", "discovery"}
    assert next(s for s in p["sessions"] if s["mode"] == "discovery")["closed"]
    # o erro de significado só volta à revisão em 10 minutos: por ora, praticar
    assert p["resume"][0]["kind"] == "practice" and p["resume"][0]["missing"] == 2
    assert profile.set_goals(conn, lang, "  Ler   jornais\n\n e entender rádio ") == "Ler jornais\n\ne entender rádio"
    assert profile.profile(conn, lang)["goals"].startswith("Ler jornais")
    assert [x["language"]["code"] for x in profile.languages(conn)] == [lang]
    assert closing.goals(conn, lang).endswith("rádio")


def test_api_sessions_and_language(api_env, monkeypatch):
    from atlas.ai import providers
    from atlas.api import app
    from tests.test_learn import _wait

    client = TestClient(app)
    client.post("/api/catalog/scan")
    _wait(client, "/api/catalog/scan")
    client.post("/api/content/extract", json={"langs": ["nor"]})
    _wait(client, "/api/content/extract")

    class Fake(FakeModel):
        def __init__(self, conn, s):
            super().__init__()

        def close(self):
            pass

    monkeypatch.setattr(providers, "JsonModel", Fake)
    tid = client.post("/api/topics", json={"lang": "nor", "request": "ergatividade"}).json()["topic"]["id"]
    _wait(client, "/api/topics/job")

    # a investigação nasce no servidor e guarda cada passo (modo mock)
    s = client.post(f"/api/topics/{tid}/sessions")
    assert s.status_code == 201
    sid = s.json()["id"]
    assert s.json()["activity"][0]["units"] and client.post(f"/api/topics/{tid}/sessions").json()["id"] == sid
    assert client.get(f"/api/topics/{tid}").json()["session"]["id"] == sid
    assert client.post(f"/api/sessions/{sid}/hints").json()["hints"] == 1
    assert client.post(f"/api/sessions/{sid}/answers", json={"step": 1, "answer": "x"}).status_code == 400
    s = client.post(f"/api/sessions/{sid}/answers", json={"step": 0, "answer": "hipótese"}).json()
    a = s["answers"][0]
    assert s["step_index"] == 1 and a["hints"] == 1 and "Hipótese registrada" in a["tutor"] and "pending" not in a
    assert a["sources"][0]["title"] == "Norwegian Step by Step"
    assert client.get("/api/sessions").json()[0]["id"] == sid

    # sem modelo, encerrar registra a sessão sem balanço
    s = client.post(f"/api/sessions/{sid}/close").json()
    assert s["status"] == "closed" and s["summary"] is None and s["steps"][0]["hints"] == ["Olhe o verbo."]
    assert client.post(f"/api/sessions/{sid}/answers", json={"step": 1, "answer": "x"}).status_code == 409
    assert client.post(f"/api/sessions/{sid}/hints").status_code == 409
    empty = client.post(f"/api/topics/{tid}/sessions").json()["id"]
    assert client.post(f"/api/sessions/{empty}/close").json() == {"id": empty, "status": "discarded"}
    assert client.post("/api/topics/999/sessions").status_code == 404
    assert client.get("/api/sessions/nada").status_code == 404
    assert client.post("/api/sessions/nada/close").status_code == 404
    patch = {"group": "difficulties", "index": 0, "correction": "x"}
    assert client.patch(f"/api/sessions/{sid}", json=patch).status_code == 400  # sem balanço
    assert client.patch("/api/sessions/nada", json=patch).status_code == 404

    # com modelo: o tutor responde pelo provedor e o balanço é uma tarefa na fila
    async def fake_complete(provider, model, s, *, system, user, schema=None, support=None):
        assert support == "pt"  # a língua de apoio vai junto: o prompt a pede onde diz «apoio»
        if schema is None:
            return "Olhe de novo o verbo."
        return '{"discoveries": ["a"], "demonstrated": [], "introduced": [], "difficulties": ["b"]}'

    monkeypatch.setattr(providers, "complete", fake_complete)
    monkeypatch.setattr(providers, "describe", lambda conn, s: {"provider": "ollama", "model": "m"})
    sid = client.post(f"/api/topics/{tid}/sessions").json()["id"]
    a = client.post(f"/api/sessions/{sid}/answers", json={"step": 0, "answer": "hipótese"}).json()["answers"][0]
    assert a["tutor"] == "Olhe de novo o verbo."
    s = client.post(f"/api/sessions/{sid}/close").json()
    assert s["status"] in ("closing", "closed") and s["job"]["kind"] == "closing"
    assert _wait(client, f"/api/jobs/{s['job']['id']}")["status"] == "done"
    s = client.get(f"/api/sessions/{sid}").json()
    assert s["status"] == "closed" and s["model"] == "ollama/m" and s["summary"]["difficulties"] == [{"text": "b"}]
    s = client.patch(f"/api/sessions/{sid}", json=patch).json()
    assert s["summary"]["difficulties"][0]["correction"] == "x"

    # recomeçar: a investigação em andamento vai para o balanço e outra começa
    old = client.post(f"/api/topics/{tid}/sessions").json()["id"]
    client.post(f"/api/sessions/{old}/answers", json={"step": 0, "answer": "outra hipótese"})
    new = client.post(f"/api/topics/{tid}/sessions", json={"restart": True}).json()["id"]
    assert new != old and client.get(f"/api/sessions/{old}").json()["status"] in ("closing", "closed")
    if job := client.get(f"/api/sessions/{old}").json()["job"]:
        _wait(client, f"/api/jobs/{job['id']}")

    p = client.get("/api/languages/nor").json()
    assert p["topics"][0]["id"] == tid and len(p["sessions"]) == 3
    assert p["resume"][0] == {"topic_id": tid, "title": "Caso ergativo", "kind": "continue", "session_id": new,
                              "mode": "discovery", "step": 1, "steps": 3, "order": -1}  # fmt: skip
    assert client.put("/api/languages/nor", json={"goals": "conversar"}).json() == {"goals": "conversar"}
    assert client.get("/api/languages").json()[0]["language"]["code"] == "nor"
