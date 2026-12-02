"""Baixar e conferir os arquivos das fontes (`isogloss ldb fetch`).

Cada arquivo baixado tem a soma SHA-256 fixada em lock.json (versionado com o código). Um arquivo
que já está em data/ldb/raw com a soma fixada não é baixado de novo; um que mudou na fonte (o
Tatoeba refaz os exports toda semana; a renderização de um artigo pode mudar) é recusado até ser
conferido e fixado de novo (`--repin`). Os arquivos baixados ficam fora do repositório.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from ..config import _env, _project_path
from .sources import RawFile, Source

LOCK = Path(__file__).with_name("lock.json")
USER_AGENT = "Isogloss/1.0 (Language-DB-V1 builder; local)"
CHUNK = 1 << 16

Progress = Callable[[str, int, int], None]


class FetchError(Exception):
    pass


def ldb_dir() -> Path:
    return _project_path(_env("ATLAS_LDB_DIR", "data/ldb"))


def raw_dir() -> Path:
    return ldb_dir() / "raw"


def load_lock(path: Path = LOCK) -> dict:
    if not path.is_file():
        return {"files": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_lock(lock: dict, path: Path = LOCK) -> None:
    lock["files"] = dict(sorted(lock["files"].items()))
    path.write_text(json.dumps(lock, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path, *, attempts: int = 5, sleep: Callable[[float], None] = time.sleep) -> None:
    """Baixa o endereço para `dest`. Um servidor ocupado (429, 503: a API da Wikipédia limita os
    pedidos seguidos) é esperado, pelo Retry-After ou cada vez mais, antes de tentar de novo."""
    for attempt in range(attempts):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=120) as r, dest.open("wb") as out:
                while chunk := r.read(CHUNK):
                    out.write(chunk)
            return
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or attempt == attempts - 1:
                raise FetchError(f"{url}: HTTP {e.code} {e.reason}") from e
            wait = e.headers.get("Retry-After", "")
            sleep(min(float(wait), 120) if wait.isdigit() else 5 * 2**attempt)
        except urllib.error.URLError as e:
            raise FetchError(f"{url}: {e.reason}") from e


def verify(source: Source, lock: dict | None = None) -> list[str]:
    """O que falta ou não confere nos arquivos baixados da fonte (vazio: pronto para montar)."""
    lock = lock if lock is not None else load_lock()
    problems = []
    for f in source.files:
        pin = lock["files"].get(f.path)
        path = raw_dir() / f.path
        if not path.is_file():
            problems.append(f"falta {f.path} (rode isogloss ldb fetch {source.id})")
        elif not pin or pin["url"] != f.url:
            problems.append(f"{f.path} sem soma fixada (rode isogloss ldb fetch {source.id})")
        elif sha256_file(path) != pin["sha256"]:
            problems.append(f"{f.path} não confere com a soma fixada")
    return problems


def fetch(
    sources: list[Source], *, repin: bool = False, progress: Progress | None = None,
    download: Callable[[str, Path], None] = _download, lock_path: Path = LOCK,
) -> dict:  # fmt: skip
    """Baixa o que falta das fontes e confere com lock.json; fixa as somas dos arquivos novos."""
    progress = progress or (lambda *_: None)
    lock = load_lock(lock_path)
    files: list[RawFile] = [f for s in sources for f in s.files]
    out: dict[str, list[str]] = {"kept": [], "downloaded": [], "pinned": []}
    try:
        for i, f in enumerate(files):
            progress(f.path, i, len(files))
            dest = raw_dir() / f.path
            pin = lock["files"].get(f.path)
            pinned = pin and pin["url"] == f.url
            if dest.is_file() and pinned and sha256_file(dest) == pin["sha256"]:
                out["kept"].append(f.path)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".part")
            try:
                download(f.url, part)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            digest, size = sha256_file(part), part.stat().st_size
            if pinned and digest != pin["sha256"] and not repin:
                part.unlink()
                raise FetchError(
                    f"{f.path} mudou na fonte: a soma não é a fixada em lock.json. Confira a fonte e "
                    "rode de novo com --repin para fixar a versão nova."
                )
            part.replace(dest)
            out["downloaded"].append(f.path)
            if not pinned or digest != pin["sha256"]:
                lock["files"][f.path] = {"url": f.url, "sha256": digest, "size": size}
                out["pinned"].append(f.path)
        progress("done", len(files), len(files))
    finally:
        if out["pinned"]:
            save_lock(lock, lock_path)
    return out
