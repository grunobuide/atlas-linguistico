"""Universal Dependencies (universaldependencies.org): frases analisadas, numa versão fixa (a tag).

A licença é de cada treebank: o norueguês bokmål (NDT) é CC BY-SA 4.0; o árabe entra pelo PUD
(CC BY-SA 3.0), que tem as mesmas 1000 frases em inglês, português e espanhol — as traduções vêm
dos PUD dessas línguas, pelo sent_id. O PADT (árabe) fica de fora: CC BY-NC-SA, não comercial.
Cada frase é um item, com a anotação (forma, lema, classe, traços); páginas de até ~2500 caracteres.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

from .model import Doc, Item, Pager

TAG = "r2.19"
RAW = "https://raw.githubusercontent.com/UniversalDependencies"
MAX_CHARS = 2500

TREEBANKS = {
    "nor": {
        "repo": "UD_Norwegian-Bokmaal",
        "files": ["no_bokmaal-ud-train.conllu", "no_bokmaal-ud-dev.conllu", "no_bokmaal-ud-test.conllu"],
        "license": "CC BY-SA 4.0",
        "title": "Universal Dependencies: Norwegian Bokmål (NDT)",
    },
    "ara": {
        "repo": "UD_Arabic-PUD",
        "files": ["ar_pud-ud-test.conllu"],
        "license": "CC BY-SA 3.0",
        "title": "Universal Dependencies: Arabic PUD (parallel sentences)",
        # as mesmas frases em outras línguas (pelo sent_id), como tradução
        "parallel": {
            "eng": ("UD_English-PUD", "en_pud-ud-test.conllu"),
            "por": ("UD_Portuguese-PUD", "pt_pud-ud-test.conllu"),
            "spa": ("UD_Spanish-PUD", "es_pud-ud-test.conllu"),
        },
    },
}
SHORT = {"eng": "en", "por": "pt", "spa": "es"}


def files() -> list[tuple[str, str]]:
    out = []
    for tb in TREEBANKS.values():
        for f in tb["files"]:
            out.append((f"ud/{tb['repo']}/{f}", f"{RAW}/{tb['repo']}/{TAG}/{f}"))
        for repo, f in tb.get("parallel", {}).values():
            out.append((f"ud/{repo}/{f}", f"{RAW}/{repo}/{TAG}/{f}"))
    return out


def sentences(path: Path) -> Iterator[dict]:
    """As frases de um arquivo CoNLL-U: {sent_id, text, translit?, tokens: [[forma, lema, classe, traços]]}."""
    sent: dict = {"tokens": []}
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\r\n")
            if not line:
                if sent.get("text"):
                    yield sent
                sent = {"tokens": []}
            elif line.startswith("#"):
                key, _, value = line[1:].partition("=")
                key = key.strip()
                if key in ("sent_id", "text", "translit"):
                    sent[key] = value.strip()
            else:
                cols = line.split("\t")
                # só as palavras sintáticas: sem as contrações (1-2) e os nós vazios (1.1)
                if len(cols) >= 6 and cols[0].isdigit():
                    sent["tokens"].append([cols[1], cols[2], cols[3], "" if cols[5] == "_" else cols[5]])
    if sent.get("text"):
        yield sent


def build(raw: Path) -> Iterator[Doc]:
    for lang, tb in TREEBANKS.items():
        parallel = {
            code: {s["sent_id"]: s["text"] for s in sentences(raw / "ud" / repo / f)}
            for code, (repo, f) in tb.get("parallel", {}).items()
        }
        doc = Doc(key=f"ldb/ud/{lang}", title=tb["title"], lang=lang, category="corpus", meta_lang=None)
        pager = Pager(doc, max_chars=MAX_CHARS)
        for f in tb["files"]:
            url = f"https://github.com/UniversalDependencies/{tb['repo']}/blob/{TAG}/{f}"
            for s in sentences(raw / "ud" / tb["repo"] / f):
                sid = s.get("sent_id") or ""
                translations = [{"lang": code, "text": by_id[sid]} for code, by_id in parallel.items() if sid in by_id]
                block = "\n".join([s["text"], *(f"  {SHORT[t['lang']]}: {t['text']}" for t in translations)])
                data = {"tokens": s["tokens"]} | ({"translations": translations} if translations else {})
                if s.get("translit"):
                    data["translit"] = s["translit"]
                pager.add(block, Item(ref=f"{tb['repo']}, {sid}", license=tb["license"], url=url, data=data))
        yield doc
