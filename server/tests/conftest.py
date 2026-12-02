from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from atlas.db import connect

LOREM = (
    "Gizonak ogia jan du. Emakumea etorri da. Txakurrak katua ikusi du. Haurra lo dago. "
    "The ergative suffix -k marks the subject of transitive verbs. "
) * 4


def make_pdf(path: Path, pages: int = 8, text: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        if text:
            page.insert_textbox(pymupdf.Rect(50, 50, 550, 800), f"Page {i + 1}. {LOREM}")
        else:
            page.draw_rect(pymupdf.Rect(50, 50, 550, 800), fill=(0.8, 0.8, 0.8))
    if text:
        doc.set_toc([[1, "Lesson 1", 1], [1, "Lesson 2", 3]])
    doc.set_metadata({"title": "Test Book", "author": "A. Author"})
    doc.save(path)
    doc.close()


def make_bytes(path: Path, size: int = 200_000, zero: bool = False, seed: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if zero:
        path.write_bytes(b"\0" * size)
    else:
        rnd = __import__("random").Random(seed)
        path.write_bytes(bytes(rnd.getrandbits(8) for _ in range(size)))


@pytest.fixture
def library(tmp_path: Path) -> Path:
    """Mini-biblioteca com os casos que importam."""
    root = tmp_path / "Isogloss"
    ar = root / "Arabic Collection"
    make_pdf(ar / "Egyptian Dialect" / "Egyptian Arabic Course.pdf")
    make_bytes(ar / "Egyptian Dialect" / "Egyptian Arabic Course Audio.rar", seed=2)
    make_pdf(ar / "Grammar" / "A Reference Grammar.pdf", text=False)
    make_bytes(ar / "Dictionaries" / "Arabic Lexicon.pdf", zero=True)
    # duplicata exata em outra coleção
    nor = root / "Norwegian Collection"
    make_pdf(nor / "03 Norwegian Step by Step.pdf")
    make_bytes(nor / "03 Norwegian Step by Step CD 1.rar", seed=3)
    make_bytes(nor / "03 Norwegian Step by Step CD 2.rar", seed=4)
    (root / "Norwegian Collection (Copy)").mkdir(parents=True)
    (root / "Norwegian Collection (Copy)" / "Norwegian Step by Step.pdf").write_bytes(
        (nor / "03 Norwegian Step by Step.pdf").read_bytes()
    )
    # pasta de faixas de áudio + capa avulsa
    k = root / "Hörspiele" / "Folge 01"
    make_bytes(k / "01 Der kleine Drache.mp3", seed=5)
    make_bytes(k / "02 Die Katze im Wald.mp3", seed=6, zero=True)
    make_bytes(k / "cover-01.jpg", size=5000, seed=7)
    # livro em djvu e em pdf com o mesmo nome
    hbs = root / "Serbo-Croatian Collection"
    make_pdf(hbs / "01 Српски за почетнике 1 Serbian for Beginners.pdf")
    make_bytes(hbs / "01 Српски за почетнике 1 Serbian for Beginners.djvu", seed=8)
    # lixo que não entra no catálogo
    make_bytes(root / "Hörspiele" / "VTS_01_0.BUP", size=100)
    return root


@pytest.fixture(autouse=True)
def no_embeddings(monkeypatch):
    """Sem busca semântica nos testes: nenhum teste chama o Ollama de verdade.
    Os testes da busca semântica a ligam com um embedder falso. As regras do catálogo são as
    de tests/rules.toml, nunca as da máquina (data/rules.toml)."""
    from atlas import config

    monkeypatch.setenv("ATLAS_EMBED_MODEL", "")
    monkeypatch.setenv("ATLAS_RULES_FILE", str(Path(__file__).with_name("rules.toml")))
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


@pytest.fixture
def conn(tmp_path: Path):
    c = connect(tmp_path / "data" / "atlas.db")
    yield c
    c.close()


@pytest.fixture
def api_env(tmp_path: Path, library: Path, monkeypatch):
    """Configura a API para usar a mini-biblioteca e um banco temporário."""
    from atlas import config

    monkeypatch.setenv("ATLAS_LIBRARY_ROOT", str(library))
    monkeypatch.setenv("ATLAS_DB_PATH", str(tmp_path / "data" / "api.db"))
    monkeypatch.setenv("ATLAS_AI_PROVIDER", "mock")
    config.get_settings.cache_clear()
    yield config.get_settings()
    config.get_settings.cache_clear()


@pytest.fixture(autouse=True)
def test_host(monkeypatch):
    """O TestClient fala com "testserver": o servidor só atende localhost (api/__init__.py)."""
    monkeypatch.setenv("ATLAS_ALLOWED_HOSTS", "testserver")


@pytest.fixture(autouse=True)
def pt_messages():
    """As mensagens do servidor em português nos testes (as frases do código; i18n.py).
    O padrão de fora dos testes é o inglês, ou a língua guardada nas configurações."""
    from atlas import i18n

    before = i18n.default()
    i18n.set_default("pt")
    yield
    i18n.set_default(before)
