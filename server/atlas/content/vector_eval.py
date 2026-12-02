"""Medição da busca semântica contra a busca exata (Fase 17).

Três conjuntos, todos montados do que o banco já sabe, sem modelo de linguagem:

- **conceitos**: um fenômeno pedido em português (como na Home), com o termo em inglês dos livros.
  As páginas certas são as das seções das gramáticas cujo título nomeia o fenômeno (até
  MAX_SPAN páginas por seção). Mede se a busca cai no capítulo certo.
- **pontos de lição**: o nome em português de cada ponto conferido; a página certa é a da seção da
  lição (e as 2 seguintes).
- **temas**: o pedido de cada tema montado; as páginas certas são as dos exemplos conferidos.

Para cada pergunta, cada busca devolve as 10 primeiras páginas úteis (as mesmas que a montagem de
um tema aceita: nem curtas, nem índice ou sumário). Medidas:
- P@10: fração das 10 que são páginas certas;
- acerto@10: alguma página certa entre as 10;
- MRR: 1 / posição da primeira página certa (até 100);
- termo@10 (só conceitos): fração das 10 cujo texto nomeia o fenômeno em inglês, pela mesma
  expressão dos títulos (favorece a busca exata em inglês, que procurou o termo).
"""

from __future__ import annotations

import re
import sqlite3
import time

from ..learn.topics import useful_page
from . import vectors

TOP = 10
DEPTH = 100
MAX_SPAN = 12

# (pergunta em português, termo dos livros em inglês, expressão dos títulos das seções)
CONCEPTS: dict[str, list[tuple[str, str, str]]] = {
    "nor": [
        ("artigo definido", "definite article", r"\b(in)?definite\b"),
        ("verbos modais", "modal verbs", r"modal"),
        ("ordem das palavras", "word order", r"word order|inversion"),
        ("pronomes possessivos", "possessive pronouns", r"possessive"),
        ("pretérito", "past tense", r"past tense|preterite|simple past"),
        ("imperativo", "imperative", r"imperative"),
        ("voz passiva", "passive voice", r"passive"),
        ("pronomes reflexivos", "reflexive pronouns", r"reflexive"),
        ("números ordinais", "ordinal numbers", r"ordinal"),
        ("comparação dos adjetivos", "comparison of adjectives", r"comparative|superlative|comparison"),
        ("orações subordinadas", "subordinate clauses", r"subordinate clause"),
        ("pronomes pessoais", "personal pronouns", r"personal pronoun"),
        ("negação", "negation", r"negation|negative"),
        ("pretérito perfeito composto", "present perfect", r"perfect tense|present perfect"),
        ("futuro", "future tense", r"\bfuture\b"),
    ],
    "ara": [
        ("plural fracto", "broken plural", r"broken plural"),
        ("dual", "dual", r"\bdual\b"),
        ("estado construto", "idafa construct", r"construct (state|phrase)|i[dḍ][aā]f"),
        ("artigo definido", "definite article", r"definite article"),
        ("verbos fracos", "weak verbs", r"weak (verb|radical|final|initial|medial)|defective verb|hollow verb|assimilated verb"),
        ("formas derivadas do verbo", "derived verb forms", r"derived (form|verb|stem)|\bforms? (ii|iii|iv|v|vi|vii|viii|ix|x)\b"),
        ("pronomes demonstrativos", "demonstrative pronouns", r"demonstrative"),
        ("orações relativas", "relative clauses", r"relative (pronoun|clause)"),
        ("voz passiva", "passive voice", r"passive"),
        ("modo subjuntivo", "subjunctive mood", r"subjunctive"),
        ("modo jussivo", "jussive mood", r"jussive"),
        ("números cardinais", "cardinal numbers", r"cardinal|numerals?\b"),
        ("letras solares e lunares", "sun and moon letters", r"sun letters|moon letters|sun and moon"),
        ("inna e suas irmãs", "inna and her sisters", r"\binna\b|sisters of"),
        ("adjetivo de relação", "nisba adjective", r"nisba|relative adjective"),
        ("imperativo", "imperative", r"imperative"),
        ("pronomes sufixos", "suffix pronouns", r"(suffix|attached|suffixed) pronoun|pronoun suffix|possessive suffix"),
        ("hamza", "hamza", r"hamza"),
        ("diptotos", "diptotes", r"diptote"),
    ],
}


def _useful(conn: sqlite3.Connection, lang: str) -> dict[tuple[int, int], str]:
    """O texto das páginas úteis da língua, por (material_id, page)."""
    return {
        (r[0], r[1]): r[2]
        for r in conn.execute(
            """SELECT p.material_id, p.page, p.text FROM pages p JOIN materials m ON m.id = p.material_id
               WHERE m.lang = ? AND m.duplicate_of IS NULL AND p.source != 'none' AND p.text IS NOT NULL""",
            (lang,),
        )
        if useful_page(r[2])
    }


def section_pages(conn: sqlite3.Connection, lang: str, pattern: str) -> set[tuple[int, int]]:
    rx = re.compile(pattern, re.I)
    gold: set[tuple[int, int]] = set()
    for mid, title, start, end in conn.execute(
        """SELECT s.material_id, s.title, s.page_start, s.page_end FROM sections s
           JOIN materials m ON m.id = s.material_id
           WHERE m.lang = ? AND m.duplicate_of IS NULL AND s.page_start IS NOT NULL""",
        (lang,),
    ):
        if rx.search(title or ""):
            last = min(end or start, start + MAX_SPAN - 1)
            gold.update((mid, p) for p in range(start, max(start, last) + 1))
    return gold


def _top(ranking: list[dict], useful: dict) -> list[tuple[int, int]]:
    return [k for k in ((r["material_id"], r["page"]) for r in ranking) if k in useful]


def _measure(ranked: list[tuple[int, int]], gold: set) -> dict:
    top = ranked[:TOP]
    first = next((i for i, k in enumerate(ranked) if k in gold), None)
    return {
        "p10": sum(k in gold for k in top) / TOP,
        "hit10": float(first is not None and first < TOP),
        "mrr": 1 / (first + 1) if first is not None else 0.0,
        "found": len(top),
    }


def _searches(conn, vconn, lang: str, model: str, query: str, timing: dict) -> dict[str, list]:
    out = {}
    t = time.perf_counter()
    out["exata"] = vectors.exact(conn, lang, query, limit=DEPTH)
    timing.setdefault("exata", []).append(time.perf_counter() - t)
    t = time.perf_counter()
    out["semântica"] = vectors.semantic(vconn, lang, query, model=model, limit=DEPTH)
    timing.setdefault("semântica", []).append(time.perf_counter() - t)
    out["híbrida"] = vectors.hybrid(conn, vconn, lang, query, model=model, limit=DEPTH)
    return out


def run(conn: sqlite3.Connection, vconn: sqlite3.Connection, *, langs: list[str], models: list[str]) -> dict:
    report: dict = {"rows": [], "timing": {}}
    for lang in langs:
        useful = _useful(conn, lang)
        for model in models:
            if not vectors.load(vconn, lang, model)[0].size:
                print(f"  {lang}: sem índice de {model} (isogloss vectors index {lang} --model {model})")
                continue
            timing: dict = {}

            # conceitos: a pergunta em português e o termo em inglês
            for pt, en, pattern in CONCEPTS.get(lang, []):
                gold = section_pages(conn, lang, pattern) & set(useful)
                if not gold:
                    continue
                rx = re.compile(pattern, re.I)
                for qlang, query in (("pt", pt), ("en", en)):
                    for method, ranking in _searches(conn, vconn, lang, model, query, timing).items():
                        ranked = _top(ranking, useful)
                        m = _measure(ranked, gold)
                        top = ranked[:TOP]
                        m["term10"] = sum(bool(rx.search(useful[k])) for k in top) / TOP
                        report["rows"].append(
                            {"set": "conceitos", "lang": lang, "model": model, "qlang": qlang, "query": query,
                             "method": method, "gold": len(gold), **m}  # fmt: skip
                        )

            # pontos de lição: o nome em português (e, como referência, o título do livro)
            for title, heading, mid, page in conn.execute(
                """SELECT p.title, p.heading, pa.material_id, p.page FROM lesson_points p
                   JOIN topics t ON t.id = p.topic_id JOIN paths pa ON pa.id = t.path_id
                   WHERE t.lang = ?""",
                (lang,),
            ):
                gold = {(mid, p) for p in (page, page + 1, page + 2)} & set(useful)
                if not gold:
                    continue
                for qlang, query in (("pt", title), ("en", heading)):
                    for method, ranking in _searches(conn, vconn, lang, model, query, timing).items():
                        report["rows"].append(
                            {"set": "pontos", "lang": lang, "model": model, "qlang": qlang, "query": query,
                             "method": method, "gold": len(gold), **_measure(_top(ranking, useful), gold)}  # fmt: skip
                        )

            # temas: o pedido do tema; as páginas dos exemplos conferidos
            for tid, request in conn.execute(
                "SELECT id, COALESCE(request, title) FROM topics WHERE lang = ? AND kind != 'lesson'", (lang,)
            ):
                gold = {
                    (r[0], r[1])
                    for r in conn.execute(
                        "SELECT DISTINCT material_id, page FROM units WHERE topic_id = ? AND hidden = 0 AND page IS NOT NULL",
                        (tid,),
                    )
                } & set(useful)
                if not gold:
                    continue
                for method, ranking in _searches(conn, vconn, lang, model, request, timing).items():
                    report["rows"].append(
                        {"set": "temas", "lang": lang, "model": model, "qlang": "pt", "query": request,
                         "method": method, "gold": len(gold), **_measure(_top(ranking, useful), gold)}  # fmt: skip
                    )
            report["timing"][f"{lang}/{model}"] = {
                k: round(1000 * sum(v) / len(v), 1) for k, v in timing.items() if v
            }
    report["summary"] = summarize(report["rows"])
    return report


def summarize(rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["set"], r["lang"], r["model"], r["qlang"], r["method"]), []).append(r)
    out = []
    for (s, lang, model, qlang, method), rs in groups.items():
        row = {"set": s, "lang": lang, "model": model, "qlang": qlang, "method": method, "n": len(rs)}
        for key in ("p10", "hit10", "mrr", "term10"):
            vals = [r[key] for r in rs if key in r]
            if vals:
                row[key] = round(sum(vals) / len(vals), 3)
        row["empty"] = sum(r["found"] == 0 for r in rs)
        out.append(row)
    return out


def print_report(report: dict) -> None:
    head = f"{'conjunto':<10} {'língua':<6} {'modelo':<17} {'perg.':<5} {'busca':<10} {'n':>3} {'P@10':>6} {'ac@10':>6} {'MRR':>6} {'termo':>6} {'vazias':>6}"
    print(head)
    print("-" * len(head))
    for r in report["summary"]:
        term = f"{r['term10']:.2f}" if "term10" in r else ""
        print(
            f"{r['set']:<10} {r['lang']:<6} {r['model'][:17]:<17} {r['qlang']:<5} {r['method']:<10} {r['n']:>3} "
            f"{r['p10']:>6.2f} {r['hit10']:>6.2f} {r['mrr']:>6.2f} {term:>6} {r['empty']:>6}"
        )
    print("\ntempo médio por pergunta (ms):")
    for k, v in report["timing"].items():
        print(f"  {k}: " + ", ".join(f"{m} {ms}" for m, ms in v.items()))
