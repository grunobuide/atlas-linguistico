"""Gravar valores no arquivo de configuração desta máquina (server/.env), pelo assistente da
primeira vez: as chaves dos provedores de IA, que nunca vão para o banco nem voltam ao navegador.

O resto do arquivo (comentários, outras variáveis, a ordem) fica como está: a linha da variável é
trocada no lugar, ou entra no fim. O valor vale na hora para este processo (os.environ) e para
quem lê a configuração depois (get_settings é refeita).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .config import env_file, get_settings

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_SAFE = re.compile(r"^[A-Za-z0-9_./:@+\-]*$")


def _quote(value: str) -> str:
    if _SAFE.match(value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def update(values: dict[str, str], path: Path | None = None) -> Path:
    """Grava (ou troca) cada variável; um valor vazio apaga a variável do arquivo."""
    path = path or env_file()
    for key, value in values.items():
        if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", key) or "\n" in value or "\r" in value:
            raise ValueError(f"valor inválido para {key}")
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    pending = dict(values)
    out: list[str] = []
    for line in lines:
        m = _LINE.match(line)
        key = m.group(1) if m else None
        if key in values:
            if key in pending and pending[key]:
                out.append(f"{key}={_quote(pending[key])}")
            pending.pop(key, None)
            continue  # repetida ou apagada: sai
        out.append(line)
    added = [(k, v) for k, v in pending.items() if v]
    if added:
        if out and out[-1].strip():
            out.append("")
        out += [f"{k}={_quote(v)}" for k, v in added]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    for key, value in values.items():
        if value:
            os.environ[key] = value
        else:
            os.environ.pop(key, None)
    get_settings.cache_clear()
    return path
