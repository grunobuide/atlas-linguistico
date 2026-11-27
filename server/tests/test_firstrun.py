"""Fase 19: instalação e primeiro uso (o assistente, o .env, as telas, o Language-DB-V1)."""

import hashlib
import json
import os

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

from atlas import envfile, firstrun
from atlas.config import PROJECT_DIR, get_settings
from atlas.db import connect, set_setting
from atlas.ldb import fetch, sources
from atlas.ldb.sources import RawFile, Source


@pytest.fixture
def env_path(tmp_path, monkeypatch):
    path = tmp_path / "server.env"
    monkeypatch.setenv("ATLAS_ENV_FILE", str(path))
    for key in ("GEMINI_API_KEY", "ATLAS_OPENAI_API_KEY", "ATLAS_OPENAI_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(key, "placeholder")  # o monkeypatch desfaz o que o envfile gravar
        monkeypatch.delenv(key)
    get_settings.cache_clear()
    yield path
    get_settings.cache_clear()


@pytest.fixture
def client(api_env, env_path):
    return TestClient(__import__("atlas.api", fromlist=["app"]).app)


def test_envfile_changes_one_line_and_keeps_the_rest(env_path):
    env_path.write_text("# minhas chaves\nGEMINI_API_KEY=old\n\nATLAS_OLLAMA_URL=http://127.0.0.1:11434\n", encoding="utf-8")
    envfile.update({"GEMINI_API_KEY": "new-key", "ATLAS_OPENAI_BASE_URL": "http://host:1/v1", "ATLAS_OPENAI_API_KEY": 'a b"c'})
    text = env_path.read_text(encoding="utf-8")
    assert text.startswith("# minhas chaves\nGEMINI_API_KEY=new-key\n\nATLAS_OLLAMA_URL=")
    values = dotenv_values(env_path)
    assert values["ATLAS_OPENAI_API_KEY"] == 'a b"c' and values["ATLAS_OPENAI_BASE_URL"] == "http://host:1/v1"
    assert get_settings().gemini_api_key == "new-key" and os.environ["GEMINI_API_KEY"] == "new-key"

    envfile.update({"GEMINI_API_KEY": ""})  # vazio apaga
    assert "GEMINI_API_KEY" not in env_path.read_text(encoding="utf-8") and not get_settings().gemini_api_key
    with pytest.raises(ValueError):
        envfile.update({"GEMINI_API_KEY": "one\nATLAS_LIBRARY_ROOT=/"})


def test_library_folder_comes_from_env_then_choice_then_last_scan(tmp_path, monkeypatch):
    db = tmp_path / "atlas.db"
    monkeypatch.setenv("ATLAS_DB_PATH", str(db))
    monkeypatch.delenv("ATLAS_LIBRARY_ROOT", raising=False)
    get_settings.cache_clear()
    assert get_settings().library_root == PROJECT_DIR / "data" / "library"  # banco novo

    conn = connect(db)
    conn.execute("INSERT INTO scans (root, started_at) VALUES (?, '2026-01-01')", (str(tmp_path / "old"),))
    conn.commit()
    get_settings.cache_clear()
    assert get_settings().library_root == tmp_path / "old"  # instalação de antes do assistente

    set_setting(conn, "library_root", str(tmp_path / "chosen"))
    get_settings.cache_clear()
    assert get_settings().library_root == tmp_path / "chosen"

    set_setting(conn, "library_root", "")  # sem biblioteca pessoal: nem a da varredura antiga
    get_settings.cache_clear()
    assert get_settings().library_root == PROJECT_DIR / "data" / "library"

    monkeypatch.setenv("ATLAS_LIBRARY_ROOT", str(tmp_path / "env"))
    get_settings.cache_clear()
    assert get_settings().library_root == tmp_path / "env"
    conn.close()
    get_settings.cache_clear()


def test_only_local_hosts_are_answered(client):
    assert client.get("/api/health", headers={"Host": "localhost:8000"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "[::1]:8000"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "attacker.example:8000"}).status_code == 400


def test_the_server_serves_the_screens(client):
    page = client.get("/")
    assert page.status_code == 200 and 'id="app-root"' in page.text and page.headers["cache-control"] == "no-cache"
    js = client.get("/src/main.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert client.get("/package.json").status_code == 404
    assert client.get("/src/../package.json").status_code == 404


def test_setup_steps(client, api_env, env_path, tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_OLLAMA_URL", "http://127.0.0.1:9")  # ninguém responde
    get_settings.cache_clear()
    s = client.get("/api/setup").json()
    assert s["done"] is False and s["study_langs"] == []
    assert [lg["code"] for lg in s["languages"][:2]] == ["ara", "nor"] and s["languages"][0]["ldb"]
    assert s["ldb"]["built"] is False and s["ldb"]["size"] > 1_000_000 and s["ldb"]["languages"] == ["ara", "nor"]
    assert s["keys"] == {"anthropic": False, "gemini": False, "openai_compat": False}

    # as línguas para estudar
    assert client.put("/api/setup/languages", json={"langs": ["nor", "xxx"]}).status_code == 400
    assert client.put("/api/setup/languages", json={"langs": ["nor", "nor"]}).json()["study_langs"] == ["nor"]
    assert [lg["language"]["code"] for lg in client.get("/api/languages").json()] == ["nor"]

    # a chave vai para o .env e não volta
    r = client.put("/api/setup/key", json={"provider": "gemini", "key": "secret-123"})
    assert r.json()["keys"]["gemini"] is True and "secret-123" not in r.text
    assert dotenv_values(env_path)["GEMINI_API_KEY"] == "secret-123"
    assert "secret-123" not in client.get("/api/setup").text
    assert client.put("/api/setup/key", json={"provider": "openai_compat", "key": "", "base_url": "ftp://x"}).status_code == 400
    assert client.put("/api/setup/key", json={"provider": "mock", "key": "x"}).status_code == 400

    # o Ollama não responde: o assistente diz, sem erro
    o = client.get("/api/setup/ollama").json()
    assert o["running"] is False and o["models"] == []

    # o teste do tutor no mock
    assert client.post("/api/setup/test").json()["ok"] is True

    # a biblioteca pessoal: uma olhada, e a escolha (a variável de ambiente, se houver, vence)
    books = tmp_path / "books"
    (books / "sub").mkdir(parents=True)
    (books / "sub" / "a.pdf").write_bytes(b"%PDF")
    (books / "notes.txt").write_text("x")
    look = client.post("/api/setup/library/look", json={"path": str(books)}).json()
    assert look["exists"] and look["files"] == 2 and look["books"] == 1
    assert client.post("/api/setup/library/look", json={"path": "relative/dir"}).json()["exists"] is False
    monkeypatch.delenv("ATLAS_LIBRARY_ROOT")
    get_settings.cache_clear()
    assert client.put("/api/setup/library", json={"path": str(tmp_path / "missing")}).status_code == 400
    lib = client.put("/api/setup/library", json={"path": str(books)}).json()
    assert lib["path"] == str(books) and lib["exists"] and lib["chosen"]

    # pronto
    assert client.post("/api/setup/done").json() == {"done": True}
    assert client.get("/api/setup").json()["done"] is True


def test_an_install_from_before_the_assistant_counts_as_done(api_env):
    from atlas.catalog.scan import scan_library

    conn = connect(api_env.db_path)
    scan_library(conn, api_env.library_root, workers=1, analyze=False)
    assert firstrun.done(conn) is True
    conn.close()


def test_ldb_build_accepts_a_file_that_changed_at_the_source(api_env, tmp_path, monkeypatch):
    """O Tatoeba refaz os exports toda semana: a instalação aceita a versão nova, guarda a soma
    dela no lock desta máquina e deixa o lock.json do repositório como está."""
    monkeypatch.setenv("ATLAS_LDB_DIR", str(tmp_path / "ldb"))
    repo_lock = tmp_path / "repo-lock.json"
    pinned = {"url": "https://x/a", "sha256": hashlib.sha256(b"one").hexdigest(), "size": 3}
    repo_lock.write_text(json.dumps({"files": {"fake/a.txt": pinned}}), encoding="utf-8")
    monkeypatch.setattr(fetch, "LOCK", repo_lock)
    src = Source(id="fake", name="Fake", version="1", license="CC0", license_url="", attribution="",
                 homepage="", files=(RawFile("fake/a.txt", "https://x/a"),), build=lambda raw: iter(()))  # fmt: skip
    monkeypatch.setattr(sources, "pick", lambda ids: [src])

    conn = connect(api_env.db_path)
    stages = []
    r = firstrun.build_ldb(conn, lambda stage, done, total: stages.append(stage),
                           download=lambda url, dest: dest.write_bytes(b"two"))  # fmt: skip
    assert r["downloaded"] == 1 and r["newer"] == ["fake/a.txt"] and r["sources"] == {"fake": {"materials": 0, "items": 0}}
    assert stages[0] == "download" and stages[-1] == "build"
    assert json.loads(repo_lock.read_text(encoding="utf-8"))["files"]["fake/a.txt"] == pinned
    local = json.loads((tmp_path / "ldb" / "lock.json").read_text(encoding="utf-8"))
    assert local["files"]["fake/a.txt"]["sha256"] == hashlib.sha256(b"two").hexdigest()
    assert conn.execute("SELECT id FROM ldb_sources").fetchone()["id"] == "fake"
    conn.close()
