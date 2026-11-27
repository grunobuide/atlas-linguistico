"""Configuração lida de variáveis de ambiente (e de server/.env, se existir)."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

SERVER_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = SERVER_DIR.parent


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _project_path(value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (PROJECT_DIR / p)


def env_file() -> Path:
    """O arquivo de configuração desta máquina (as chaves dos provedores de IA): server/.env, ou o
    indicado em ATLAS_ENV_FILE (relativo à pasta do projeto). O assistente da primeira vez grava
    as chaves nele (envfile.py)."""
    custom = _env("ATLAS_ENV_FILE")
    return _project_path(custom) if custom else SERVER_DIR / ".env"


load_dotenv(env_file())


DEFAULT_LIBRARY = "data/library"


def _library_root(db_path: Path) -> Path:
    """A pasta da biblioteca pessoal, na ordem: ATLAS_LIBRARY_ROOT; a escolhida no assistente da
    primeira vez (a configuração `library_root` no banco); a da última varredura (instalações de
    antes do assistente); data/library, que só existe se a pessoa puser os livros nela."""
    if value := _env("ATLAS_LIBRARY_ROOT"):
        return _project_path(value)
    if db_path.is_file():
        try:
            conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
            try:
                row = conn.execute("SELECT value FROM settings WHERE key = 'library_root'").fetchone()
                if row is None:
                    row = conn.execute("SELECT root FROM scans ORDER BY id DESC LIMIT 1").fetchone()
            finally:
                conn.close()
            if row and row[0]:
                return _project_path(row[0])
        except sqlite3.Error:
            pass  # banco novo, sem as tabelas
    return _project_path(DEFAULT_LIBRARY)


@dataclass(frozen=True)
class Settings:
    library_root: Path
    db_path: Path
    ai_provider: str
    anthropic_api_key: str
    anthropic_model: str
    anthropic_effort: str
    openai_base_url: str
    openai_model: str
    openai_api_key: str
    openai_reasoning_effort: str
    gemini_api_key: str
    gemini_model: str
    ollama_url: str
    ollama_model: str
    ollama_num_ctx: int
    ocr_model: str
    embed_model: str
    asr_model: str
    asr_device: str
    asr_compute: str
    web_dir: Path  # as telas que o servidor entrega em http://127.0.0.1:8000/
    rules_file: Path  # as regras do catálogo desta máquina (catalog/rules.example.toml)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    db_path = _project_path(_env("ATLAS_DB_PATH", "data/atlas.db"))
    return Settings(
        library_root=_library_root(db_path),
        db_path=db_path,
        ai_provider=_env("ATLAS_AI_PROVIDER", "mock"),
        anthropic_api_key=_env("ANTHROPIC_API_KEY"),
        anthropic_model=_env("ATLAS_ANTHROPIC_MODEL", "claude-opus-5-5"),
        anthropic_effort=_env("ATLAS_ANTHROPIC_EFFORT", "medium"),
        openai_base_url=_env("ATLAS_OPENAI_BASE_URL", "http://127.0.0.1:11434/v1"),
        openai_model=_env("ATLAS_OPENAI_MODEL", "qwen3.5:9b-q4_K_M"),
        openai_api_key=_env("ATLAS_OPENAI_API_KEY"),
        openai_reasoning_effort=_env("ATLAS_OPENAI_REASONING_EFFORT", "none"),
        gemini_api_key=_env("GEMINI_API_KEY"),
        gemini_model=_env("ATLAS_GEMINI_MODEL", "gemini-2.5-flash"),
        ollama_url=_env("ATLAS_OLLAMA_URL", "http://127.0.0.1:11434"),
        ollama_model=_env("ATLAS_OLLAMA_MODEL", "qwen3.5:9b-q4_K_M"),
        ollama_num_ctx=int(_env("ATLAS_OLLAMA_NUM_CTX", "16384") or 16384),
        ocr_model=_env("ATLAS_OCR_MODEL", "qwen2.5vl:7b"),
        embed_model=_env("ATLAS_EMBED_MODEL", "bge-m3"),  # busca semântica; vazio desliga
        asr_model=_env("ATLAS_ASR_MODEL", "large-v3-turbo"),
        asr_device=_env("ATLAS_ASR_DEVICE", "auto"),
        asr_compute=_env("ATLAS_ASR_COMPUTE", "auto"),
        web_dir=_project_path(_env("ATLAS_WEB_DIR", "atlas-linguistico-pessoal")),
        rules_file=_project_path(_env("ATLAS_RULES_FILE", "data/rules.toml")),
    )
