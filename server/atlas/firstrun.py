"""O assistente da primeira vez (Fase 19): o que já está pronto e o que falta.

Os passos: a língua da interface (api/settings.py), as línguas para estudar, o tutor (o provedor
de IA e a chave, ou o Ollama local), a pasta da biblioteca pessoal (opcional) e o Language-DB-V1,
baixado das fontes abertas e montado no banco (a tarefa "ldb", em tasks.py).

- As chaves vão para server/.env (envfile.py), nunca para o banco, e não voltam ao navegador: ele
  só fica sabendo se há uma chave.
- As línguas para estudar (`study_langs`) passam na frente na Biblioteca, decidem as línguas da
  configuração de sessão e aparecem em "Suas línguas" na Home.
- Uma instalação de antes do assistente (com livros, temas ou sessões) conta como configurada.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
import unicodedata
from pathlib import Path

import httpx

from . import envfile, jobs
from .ai import providers
from .ai.errors import ProviderError
from .catalog.rules import lang_name, load_languages
from .catalog.study import set_study_langs, study_langs  # noqa: F401 (usadas pela API)
from .config import Settings, get_settings
from .db import get_setting, set_setting
from .i18n import tr
from .ldb import fetch, sources, store

DONE = "setup.done"
LIBRARY = "library_root"

# a variável de server/.env com a chave de cada provedor
KEY_VARS = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "openai_compat": "ATLAS_OPENAI_API_KEY"}
BOOK_EXT = {".pdf", ".epub", ".djvu", ".mobi", ".azw3"}


# ---------------------------------------------------------------- pronto?


def done(conn: sqlite3.Connection) -> bool:
    value = get_setting(conn, DONE)
    if value is None:
        # antes do assistente: quem já tem livros, temas ou sessões não precisa dele
        used = any(
            conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in ("materials", "topics", "sessions")
        )
        set_setting(conn, DONE, "1" if used else "0")
        return used
    return value == "1"


def finish(conn: sqlite3.Connection) -> None:
    set_setting(conn, DONE, "1")


# ---------------------------------------------------------------- línguas para estudar


def catalog_languages() -> list[dict]:
    """Todas as línguas que o Isogloss conhece, as da coleção aberta primeiro."""
    ldb = sources.languages()
    out = [
        {"code": code, "name": lang_name(info, code), "endonym": info.get("endonym"), "dir": info.get("dir", "ltr"),
         "ldb": code in ldb}
        for code, info in load_languages().items()
    ]  # fmt: skip
    return sorted(out, key=lambda x: (not x["ldb"], _plain(x["name"])))


def _plain(name: str) -> str:
    """Para ordenar pelo nome: "Árabe" junto do "A", não depois do "Z"."""
    return "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c)).casefold()


# ---------------------------------------------------------------- tutor


def keys(s: Settings) -> dict[str, bool]:
    """Há chave para cada provedor? (o valor nunca sai do servidor)"""
    return {
        "anthropic": bool(s.anthropic_api_key),
        "gemini": bool(s.gemini_api_key),
        "openai_compat": bool(s.openai_api_key),
    }


def save_key(provider: str, key: str, base_url: str | None = None) -> None:
    if provider not in KEY_VARS:
        raise ValueError(tr("Provedor desconhecido: {provider}", provider=provider))
    values = {KEY_VARS[provider]: key.strip()}
    if provider == "openai_compat" and base_url is not None:
        base = base_url.strip()
        if base and not base.startswith(("http://", "https://")):
            raise ValueError(tr("O endereço precisa começar com http:// ou https://"))
        values["ATLAS_OPENAI_BASE_URL"] = base
    envfile.update(values)


def ollama(s: Settings) -> dict:
    """O Ollama responde neste computador? Com que modelos?"""
    out = {"url": s.ollama_url, "running": False, "models": [], "recommended": s.ollama_model}
    try:
        r = httpx.get(f"{s.ollama_url.rstrip('/')}/api/tags", timeout=2)
        r.raise_for_status()
        out["models"] = sorted(m["name"] for m in r.json().get("models", []) if m.get("name"))
        out["running"] = True
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass
    out["has_recommended"] = s.ollama_model in out["models"]
    out["has_embed"] = any(m.split(":")[0] == s.embed_model.split(":")[0] for m in out["models"]) if s.embed_model else False
    out["embed_model"] = s.embed_model
    return out


async def test_tutor(conn: sqlite3.Connection, s: Settings) -> dict:
    """Uma pergunta curta ao provedor escolhido: responde? em quanto tempo?"""
    cfg = providers.describe(conn, s)
    if cfg["provider"] == "mock":
        return {"ok": True, "reply": "", "seconds": 0, "provider": "mock", "model": "mock"}
    t0 = time.monotonic()
    try:
        reply = await providers.complete(
            cfg["provider"], cfg["model"], s,
            system="You are checking that a connection works.",
            user="Reply with the single word: OK",
        )  # fmt: skip
    except ProviderError as e:
        return {"ok": False, "error": str(e), "provider": cfg["provider"], "model": cfg["model"]}
    except Exception as e:  # o SDK ou a rede: a mensagem vai para a tela
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "provider": cfg["provider"], "model": cfg["model"]}
    return {
        "ok": bool(reply.strip()), "reply": reply.strip()[:200], "seconds": round(time.monotonic() - t0, 1),
        "provider": cfg["provider"], "model": cfg["model"],
        **({} if reply.strip() else {"error": tr("O modelo respondeu em branco.")}),
    }  # fmt: skip


# ---------------------------------------------------------------- biblioteca pessoal


def look(path: Path, *, max_entries: int = 50_000, max_seconds: float = 3.0) -> dict:
    """Uma olhada rápida na pasta: quantos arquivos e quantos livros (até um limite)."""
    out = {"path": str(path), "exists": path.is_dir(), "files": 0, "books": 0, "partial": False}
    if not out["exists"]:
        return out
    t0 = time.monotonic()
    for _dirpath, _dirs, names in os.walk(path):
        for name in names:
            out["files"] += 1
            if os.path.splitext(name)[1].lower() in BOOK_EXT:
                out["books"] += 1
        if out["files"] >= max_entries or time.monotonic() - t0 > max_seconds:
            out["partial"] = True
            break
    return out


def library(conn: sqlite3.Connection, s: Settings) -> dict:
    personal = conn.execute("SELECT COUNT(*) FROM materials WHERE origin = 'library'").fetchone()[0]
    return {
        "path": str(s.library_root),
        "exists": s.library_root.is_dir(),
        "chosen": bool(get_setting(conn, LIBRARY)) or bool(os.environ.get("ATLAS_LIBRARY_ROOT", "").strip()),
        "from_env": bool(os.environ.get("ATLAS_LIBRARY_ROOT", "").strip()),
        "materials": personal,
        "scan": jobs.latest(conn, "scan"),
    }


def set_library(conn: sqlite3.Connection, path: str) -> Path | None:
    """Guarda a pasta escolhida ('' = sem biblioteca pessoal)."""
    path = path.strip().strip('"')
    if not path:
        set_setting(conn, LIBRARY, "")
        get_settings.cache_clear()
        return None
    p = Path(path).expanduser()
    if not p.is_absolute() or not p.is_dir():
        raise ValueError(tr("Pasta não encontrada: {path}", path=path))
    set_setting(conn, LIBRARY, str(p))
    get_settings.cache_clear()
    return p


def catalog_library(conn: sqlite3.Connection) -> dict:
    """Varre a biblioteca e, em seguida, extrai o texto das línguas escolhidas."""
    scan = jobs.enqueue(conn, "scan", {"analyze": True})
    langs = study_langs(conn)
    extract = jobs.enqueue(conn, "extract", {"langs": langs, "material_ids": None, "force": False}) if langs else None
    return {"scan": scan, "extract": extract}


# ---------------------------------------------------------------- Language-DB-V1


def local_lock() -> Path:
    """As somas desta instalação: começam pelas fixadas no repositório (ldb/lock.json). Um arquivo
    que mudou na fonte (o Tatoeba refaz os exports toda semana) entra com a soma nova aqui, sem
    tocar no lock.json versionado, que segue sendo a referência de quem monta a coleção."""
    path = fetch.ldb_dir() / "lock.json"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fetch.LOCK, path)
    return path


def ldb(conn: sqlite3.Connection) -> dict:
    from .api.ldb import describe

    d = describe(conn)
    return {
        "built": any(src["built_at"] for src in d["sources"]),
        "sources": d["sources"],
        "size": sources.download_size(fetch.load_lock(fetch.LOCK)),
        "languages": sorted(sources.languages()),
        "job": jobs.latest(conn, "ldb"),
    }


def build_ldb(conn: sqlite3.Connection, progress: jobs.Progress, *, download=None) -> dict:
    """Baixa o que falta (conferido pelas somas) e monta as fontes no banco."""
    srcs = sources.pick(None)
    lock_path = local_lock()
    got = fetch.fetch(
        srcs, repin=True, progress=lambda path, i, n: progress("download", i, n), lock_path=lock_path,
        **({"download": download} if download else {}),
    )  # fmt: skip
    lock, pinned = fetch.load_lock(lock_path), fetch.load_lock(fetch.LOCK)
    newer = sorted(p for p, v in lock["files"].items() if p in pinned["files"] and v["sha256"] != pinned["files"][p]["sha256"])
    built = {}
    for i, src in enumerate(srcs):
        if problems := fetch.verify(src, lock):
            raise fetch.FetchError(f"{src.id}: " + "; ".join(problems))
        progress("build", i, len(srcs))
        r = store.write(conn, src, src.build(fetch.raw_dir()))
        built[src.id] = {"materials": r["materials"], "items": r["items"]}
    progress("build", len(srcs), len(srcs))
    return {"downloaded": len(got["downloaded"]), "kept": len(got["kept"]), "newer": newer, "sources": built}


# ---------------------------------------------------------------- tudo junto


def state(conn: sqlite3.Connection, s: Settings) -> dict:
    from .api.settings import describe as languages_ui

    return {
        "done": done(conn),
        "ui": languages_ui(conn),
        "study_langs": study_langs(conn),
        "languages": catalog_languages(),
        "ai": providers.describe(conn, s),
        "keys": keys(s),
        "library": library(conn, s),
        "ldb": ldb(conn),
    }
