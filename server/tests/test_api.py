from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from atlas.ai import anthropic_provider
from atlas.ai.errors import ProviderError
from atlas.api import app
from atlas.catalog.scan import scan_library
from atlas.db import connect

TUTOR_BODY = {
    "language": "Basco (Euskara)",
    "topic": "Alinhamento ergativo-absolutivo",
    "stepIndex": 0,
    "userAnswer": "O sufixo -k marca o sujeito transitivo.",
    "data": [{"text": "Gizonak ogia jan du.", "gloss": "homem-ERG pão-ABS comer AUX", "translation": "O homem comeu o pão."}],
}


@pytest.fixture
def client(api_env):
    conn = connect(api_env.db_path)
    scan_library(conn, api_env.library_root, workers=1)
    conn.close()
    return TestClient(app)


def test_health_and_catalog(client):
    h = client.get("/api/health").json()
    assert h["ok"] and h["library_reachable"] and h["materials"] > 0

    summary = client.get("/api/catalog/summary").json()
    assert summary["languages"][0]["code"] == "ara"
    assert summary["labels"]["statuses"]["needs_ocr"] == "Precisa de OCR"

    page = client.get("/api/catalog/materials", params={"lang": "ara", "limit": 2}).json()
    assert page["total"] == 3 and len(page["items"]) == 2

    mid = page["items"][0]["id"]
    detail = client.get(f"/api/catalog/materials/{mid}").json()
    assert detail["files"][0]["role"] == "primary"
    assert client.get("/api/catalog/materials/99999").status_code == 404


def test_ai_config_roundtrip(client):
    cfg = client.get("/api/ai/config").json()
    assert cfg["provider"] == "mock"
    assert {p["id"] for p in cfg["providers"]} == {"mock", "anthropic", "ollama", "openai_compat", "gemini"}

    cfg = client.put("/api/ai/config", json={"provider": "openai_compat", "model": "llama3.2"}).json()
    assert cfg["provider"] == "openai_compat" and cfg["model"] == "llama3.2"
    assert client.put("/api/ai/config", json={"provider": "nope"}).status_code == 400


def _tutor(api_env):
    """O retorno do tutor a uma resposta (na sessão, via /api/sessions/{id}/answers)."""
    import asyncio

    from atlas.ai import providers
    from atlas.ai.prompts import TutorRequest

    conn = connect(api_env.db_path)
    try:
        return asyncio.run(providers.tutor_intervention(conn, api_env, TutorRequest(**TUTOR_BODY)))
    finally:
        conn.close()


def test_tutor_mock(client, api_env):
    r = _tutor(api_env)
    assert r["provider"] == "mock" and "Hipótese registrada" in r["text"]


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.kwargs = None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def _fake_client(monkeypatch, response) -> FakeMessages:
    messages = FakeMessages(response)
    fake = SimpleNamespace(beta=SimpleNamespace(messages=messages))
    monkeypatch.setattr(anthropic_provider, "_get_client", lambda key: fake)
    return messages


def test_tutor_anthropic(client, api_env, monkeypatch):
    messages = _fake_client(
        monkeypatch,
        SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text="Boa pista.")],
        ),
    )
    client.put("/api/ai/config", json={"provider": "anthropic"})
    assert _tutor(api_env)["text"] == "Boa pista."
    kw = messages.kwargs
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default"
    assert "Gizonak ogia jan du." in kw["messages"][0]["content"]
    assert "Basco (Euskara)" in kw["system"]


def test_tutor_anthropic_refusal_is_provider_error(client, api_env, monkeypatch):
    _fake_client(monkeypatch, SimpleNamespace(stop_reason="refusal", content=[]))
    client.put("/api/ai/config", json={"provider": "anthropic"})
    with pytest.raises(ProviderError, match="recusou"):
        _tutor(api_env)


def test_anthropic_structured_output(monkeypatch):
    import asyncio

    messages = _fake_client(
        monkeypatch,
        SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text='{"a": 1}')]),
    )
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"],
              "additionalProperties": False}  # fmt: skip
    text = asyncio.run(
        anthropic_provider.generate(system="s", user="u", model="m", effort="low", api_key="", schema=schema)
    )
    assert text == '{"a": 1}'
    assert messages.kwargs["output_config"] == {
        "effort": "low", "format": {"type": "json_schema", "schema": schema}
    }  # fmt: skip


def test_provider_error_is_user_facing():
    assert str(ProviderError("x")) == "x"
