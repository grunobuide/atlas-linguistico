"""Análise de documentos completos com PyMuPDF: páginas, sumário e camada de texto.

Serve para PDF e EPUB. Roda em processos separados (o MuPDF não é seguro entre threads).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from ..i18n import tr

TEXT_MIN = 200  # mediana de caracteres/página para considerar "tem texto"
SCAN_MAX = 25  # abaixo disso, a página é imagem


@dataclass(frozen=True)
class DocAnalysis:
    pages: int | None = None
    text_layer: str | None = None  # text | mixed | scan
    toc_entries: int | None = None
    title: str | None = None
    author: str | None = None
    error: str | None = None


def _sample_pages(n: int, k: int = 6) -> list[int]:
    if n <= k:
        return list(range(n))
    # pula capa/rosto e o fim, que costumam ser imagem ou estar vazios
    start, end = min(3, n // 4), max(n - 2, 1)
    return sorted({start + round(i * (end - 1 - start) / (k - 1)) for i in range(k)})


def analyze_document(path: str) -> DocAnalysis:
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    try:
        with pymupdf.open(path) as doc:
            n = doc.page_count
            if n == 0:
                return DocAnalysis(pages=0, error=tr("documento sem páginas"))
            counts = [len(doc[i].get_text().strip()) for i in _sample_pages(n)]
            med = statistics.median(counts)
            with_text = sum(c >= TEXT_MIN for c in counts)
            if med >= TEXT_MIN:
                layer = "text"
            elif med < SCAN_MAX and with_text == 0:
                layer = "scan"
            else:
                layer = "mixed"
            meta = doc.metadata or {}
            return DocAnalysis(
                pages=n,
                text_layer=layer,
                toc_entries=len(doc.get_toc(simple=True)),
                title=(meta.get("title") or "").strip() or None,
                author=(meta.get("author") or "").strip() or None,
            )
    except Exception as e:  # PDFs corrompidos são comuns; registramos e seguimos
        return DocAnalysis(error=f"{type(e).__name__}: {e}"[:300])
