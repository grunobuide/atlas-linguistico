"""Sondagem barata de arquivos: download completo? qual a impressão digital?

Clientes de torrent pré-alocam o arquivo com zeros e vão preenchendo pedaços fora
de ordem. Lemos SAMPLES janelas espalhadas: todas com dados → complete; nenhuma → empty;
algumas → partial. As mesmas janelas + o tamanho formam a impressão digital, usada para
achar duplicatas (os packs de russo, por exemplo, se sobrepõem).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

SAMPLES = 16
WINDOW = 4096


@dataclass(frozen=True)
class ProbeResult:
    download: str  # complete | partial | empty
    fingerprint: str | None  # só para arquivos completos


def _offsets(size: int) -> list[int]:
    if size <= WINDOW * SAMPLES:
        return list(range(0, max(size, 1), WINDOW))
    last = size - WINDOW
    return [round(i * last / (SAMPLES - 1)) for i in range(SAMPLES)]


def probe_file(path: Path, size: int) -> ProbeResult:
    if size == 0:
        return ProbeResult("empty", None)
    h = hashlib.sha1(str(size).encode())
    filled = 0
    offsets = _offsets(size)
    with open(path, "rb") as f:
        for off in offsets:
            f.seek(off)
            chunk = f.read(WINDOW)
            h.update(chunk)
            if chunk.strip(b"\0"):  # há algum byte não nulo (em C, rápido)
                filled += 1
    if filled == len(offsets):
        return ProbeResult("complete", h.hexdigest())
    return ProbeResult("partial" if filled else "empty", None)
