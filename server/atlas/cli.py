"""Linha de comando: `isogloss start | serve | scan | stats | extract | ocr | search | topic | audio | listen | lesson-audio | lesson-points | vectors | ldb`."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .config import get_settings
from .db import connect


def _progress():
    last = {"stage": None, "t": 0.0}

    def report(stage: str, done: int, total: int) -> None:
        now = time.monotonic()
        if stage != last["stage"] or done == total or now - last["t"] > 2:
            label = {
                "list": "listando", "probe": "sondando", "analyze": "analisando",
                "extract": "extraindo", "plan": "planejando", "ocr": "transcrevendo páginas",
                "units": "extraindo exemplos", "activity": "preparando atividade",
                "audio": "listando faixas", "model": "carregando o modelo de fala", "transcribe": "transcrevendo faixas",
                "search": "procurando os exemplos", "align": "procurando os textos na gravação",
                "points": "procurando os pontos da lição", "embed": "calculando os vetores",
                "corpus": "procurando os exemplos em frases (Language-DB-V1)",
            }.get(stage, stage)  # fmt: skip
            print(f"  {label}: {done}/{total}", flush=True)
            last.update(stage=stage, t=now)

    return report


def cmd_scan(args: argparse.Namespace) -> None:
    from .catalog.scan import scan_library

    s = get_settings()
    root = Path(args.root) if args.root else s.library_root
    conn = connect(s.db_path)
    t0 = time.monotonic()
    print(f"Varrendo {root} → {s.db_path}")
    result = scan_library(
        conn, root, analyze=not args.no_analyze, workers=args.workers, progress=_progress()
    )
    print(
        f"Pronto em {time.monotonic() - t0:.0f}s: {result['files']} arquivos "
        f"({result['probed']} sondados), {result['materials']} materiais, "
        f"{result['analyzed']} analisados."
    )
    cmd_stats(args, conn)


def cmd_stats(args: argparse.Namespace, conn=None) -> None:
    from .catalog import queries

    conn = conn or connect(get_settings().db_path)
    s = queries.summary(conn)
    t = s["totals"]
    print(
        f"\n{t['materials']} materiais ({t['duplicates']} duplicatas ocultas) · "
        f"{t['bytes_complete'] / 1e9:.1f} de {t['bytes_total'] / 1e9:.1f} GB baixados"
    )
    labels = s["labels"]["statuses"]
    for st, n in sorted(t["statuses"].items(), key=lambda kv: -kv[1]):
        print(f"  {labels.get(st, st):22} {n:6}")
    print("\nPor língua (total · baixados · extraídos · texto · OCR):")
    for lang in s["languages"]:
        st = lang["statuses"]
        mark = "*" if lang["pilot"] else " "
        print(
            f" {mark}{(lang['code'] or '???'):4} {lang['name'][:24]:24} {lang['total']:5} "
            f"{lang['downloaded']:5} {st.get('extracted', 0):5} {st.get('ready', 0):5} "
            f"{st.get('needs_ocr', 0):5}"
        )


def cmd_extract(args: argparse.Namespace) -> None:
    from .content.extract import extract_materials

    s = get_settings()
    conn = connect(s.db_path)
    langs = None if args.all or args.id else (args.lang or _default_langs(conn))
    scope = f"materiais {args.id}" if args.id else ("todas as línguas" if langs is None else ", ".join(langs))
    print(f"Extraindo texto ({scope})")
    t0 = time.monotonic()
    r = extract_materials(
        conn, s.library_root, material_ids=args.id, langs=langs, force=args.force,
        workers=args.workers, progress=_progress(),
    )  # fmt: skip
    print(
        f"Pronto em {time.monotonic() - t0:.0f}s: {r['materials']} materiais, "
        f"{r['pages']} páginas, {r['errors']} com erro."
    )


def cmd_audio(args: argparse.Namespace) -> None:
    from .content import audio

    s = get_settings()
    conn = connect(s.db_path)
    print(f"bsdtar: {audio.bsdtar() or 'não encontrado'} · ffmpeg: {audio.ffmpeg() or 'não encontrado'}")
    if args.id:
        for mid in args.id:
            audio.index_material(conn, s.library_root, mid, force=args.force)
            a = audio.material_audio(conn, s.library_root, mid)
            print(f"\n[{mid}] {len(a['tracks'])} faixas, {a['lessons']} lições no nome dos arquivos")
            for t in a["tracks"]:
                where = f"CD {t['disc']} · " if t["disc"] else ""
                lesson = f" · lição {t['lesson']}" if t["lesson"] is not None else ""
                print(f"  {t['id']:6} {where}{t['num'] or '':>3} {t['title']}{lesson}")
            for e in a["errors"]:
                print(f"  erro: {e}")
        return
    langs = None if args.all else (args.lang or _default_langs(conn))
    if args.force:
        conn.execute("DELETE FROM audio_sources")
        conn.commit()
    r = audio.index_all(conn, s.library_root, langs=langs, progress=_progress())
    print(f"{r['with_audio']} de {r['materials']} materiais com faixas · {r['tracks']} faixas")
    for row in conn.execute(
        "SELECT a.material_id, m.title, a.error FROM audio_sources a JOIN materials m ON m.id = a.material_id "
        "WHERE a.error IS NOT NULL ORDER BY a.material_id"
    ):
        print(f"  [{row['material_id']}] {row['title']}: {row['error']}")


def cmd_listen(args: argparse.Namespace) -> None:
    from .content import speech
    from .learn import listening
    from .learn.topics import list_units

    s = get_settings()
    conn = connect(s.db_path)
    st = listening.status(conn, s.library_root, args.topic)
    if not st["available"]:
        sys.exit(f"Reconhecimento de fala indisponível: {st['reason']}")
    print(
        f"{st['with_audio']} de {st['units']} exemplos vêm de livros com áudio · "
        f"{st['transcribed']}/{st['tracks']} faixas transcritas · modelo {speech.model_name()}"
    )
    r = listening.prepare(conn, s.library_root, args.topic, progress=_progress(), force=args.force)
    print(f"{r['transcribed']} faixas transcritas ({r['errors']} com erro) · trecho achado para "
          f"{r['with_clip']} de {r['units']} exemplos")  # fmt: skip
    units = list_units(conn, args.topic)
    clips = listening.best_clips(conn, [u["id"] for u in units])
    for u in units:
        c = clips.get(u["id"])
        where = f"{c['track']} {c['start']:.1f}s · ouvido “{c['heard']}” ({c['score']:.2f})" if c else "—"
        print(f"  {u['text']}: {where}")


def cmd_lesson_audio(args: argparse.Namespace) -> None:
    from .content import speech
    from .learn import lesson_audio, lessons

    s = get_settings()
    conn = connect(s.db_path)
    try:
        st = lesson_audio.status(conn, s.library_root, args.topic)
    except (LookupError, ValueError) as e:
        sys.exit(str(e))
    if not st["available"]:
        sys.exit(f"Reconhecimento de fala indisponível: {st['reason']}")
    print(f"{st['tracks']} faixas no curso · modelo {speech.model_name()}")
    try:
        r = lesson_audio.prepare(conn, s.library_root, args.topic, progress=_progress())
    except ValueError as e:
        sys.exit(str(e))
    print(f"{r['transcribed']} faixas transcritas agora · {r['found']} de {r['texts']} textos achados na gravação · "
          f"{r['with_audio']} de {r['lines']} linhas com trecho")  # fmt: skip
    texts = lessons.reading(conn, args.topic)["texts"]
    audio_ = lesson_audio.for_texts(conn, args.topic, texts)
    for ti, t in enumerate(texts):
        where = audio_["texts"].get(ti)
        print(f"\n  {t['title']}: " + (f"{where['track']} {where['start']:.0f}–{where['end']:.0f}s" if where else "não achado"))
        for li, ln in enumerate(t["lines"]):
            c = audio_["lines"].get(f"{ti}:{li}")
            print(f"    {li + 1:2d} {ln['text'][:56]:56s} " + (f"{c['start']:.1f}s “{c['heard'][:60]}”" if c else "—"))


def cmd_lesson_points(args: argparse.Namespace) -> None:
    from .ai.errors import ProviderError
    from .learn import lesson_points, lessons

    s = get_settings()
    conn = connect(s.db_path)
    t = conn.execute("SELECT kind FROM topics WHERE id = ?", (args.topic,)).fetchone()
    if not t or t["kind"] != "lesson" or not lessons.reading(conn, args.topic):
        sys.exit("Não é uma lição preparada")
    try:
        r = lesson_points.run_extract(conn, args.topic, s, progress=_progress())
    except (ProviderError, ValueError) as e:
        sys.exit(str(e))
    print(f"{r['proposed']} pontos propostos · {r['points']} conferidos nas páginas")
    for p in lesson_points.for_lesson(conn, args.topic):
        topic = f"  → tema {p['topic']['id']}" if p["topic"] else ""
        print(f"\n  [{p['kind_label']}] {p['title']} — “{p['heading']}”, p. {p['label']}{topic}")
        for ex in p["examples"]:
            print(f"      {ex['text']}  ‘{ex['translation']}’  (p. {ex['label']})")
    for d in (lesson_points.checked(conn, args.topic) or {}).get("dropped", []):
        print(f"\n  fora: “{d['heading']}” — {d['reason']}")


def _default_langs(conn) -> list[str]:
    """As línguas escolhidas no assistente; sem escolha, as piloto de languages.toml."""
    from .catalog.rules import load_languages
    from .catalog.study import study_langs

    return study_langs(conn) or [code for code, info in load_languages().items() if info.get("pilot")]


def _page_range(spec: str, count: int) -> list[int]:
    pages: list[int] = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        pages += range(max(1, lo), min(count, hi) + 1)
    return pages


def cmd_ocr(args: argparse.Namespace) -> None:
    from .content import ocr, search

    s = get_settings()
    conn = connect(s.db_path)
    m = conn.execute("SELECT title, pages FROM materials WHERE id = ?", (args.id,)).fetchone()
    path = search.primary_path(conn, s.library_root, args.id)
    if not m or not path:
        sys.exit(f"Material {args.id} não encontrado")
    pages = _page_range(args.pages, m["pages"] or 0)
    if not args.redo:
        done = {
            r[0] for r in conn.execute(
                "SELECT page FROM pages WHERE material_id = ? AND source IN ('text', 'ocr')", (args.id,)
            )
        }  # fmt: skip
        pages = [p for p in pages if p not in done]
    print(f"OCR de {len(pages)} páginas de “{m['title']}” com {s.ocr_model}")
    t0 = time.monotonic()
    for i, p in enumerate(pages, 1):
        r = ocr.ocr_page(conn, path, args.id, p, ollama_url=s.ollama_url, model=s.ocr_model)
        print(f"  p. {p}: {r['chars']} caracteres ({i}/{len(pages)}, {time.monotonic() - t0:.0f}s)", flush=True)


def cmd_search(args: argparse.Namespace) -> None:
    from .content.search import search_pages

    conn = connect(get_settings().db_path)
    r = search_pages(conn, args.query, lang=args.lang, limit=args.limit)
    if r.get("error"):
        sys.exit(r["error"])
    print(f"{r['total']} páginas")
    for it in r["items"]:
        snippet = "".join(f"[{s['text']}]" if s["hit"] else s["text"] for s in it["snippet"])
        print(f"\n#{it['material_id']} {it['title']} — p. {it['label'] or it['page']}\n  {snippet}")


def _print_topic(t: dict) -> None:
    print(f"\n#{t['id']} {t['title']} ({t['language']['name']}) — {t['status']}")
    if t.get("summary"):
        print(f"  {t['summary']}")
    print(f"  busca: {', '.join(t['queries'])}")
    if t.get("error"):
        print(f"  erro: {t['error']}")


def cmd_topic(args: argparse.Namespace) -> None:
    from .learn import topics

    s = get_settings()
    conn = connect(s.db_path)
    if args.action == "list":
        for t in topics.list_topics(conn):
            print(f"#{t['id']:<4} {t['lang']}  {t['title'][:50]:50} {t['units']:4} exemplos · {t['status']}")
        return
    if args.action == "show":
        t = topics.get_topic(conn, int(args.arg))
        if not t:
            sys.exit("Tema não encontrado")
        _print_topic(t)
        for u in t["units"]:
            if u["hidden"]:
                continue
            rel = f"  ← {u['related']['text']} ({u['related']['label']})" if u["related"] else ""
            src = u["source"]
            print(f"  {u['text']}  {u['translit'] or ''}  [{u['gloss'] or ''}] ‘{u['translation'] or ''}’{rel}")
            print(f"      {src['title'][:50]}, p. {src['label'] or src['page']} · {u['evidence']}")
        doubted = [u for u in t["units"] if u["hidden"] and u["doubt"]]
        if doubted:
            print(f"\n  postos de lado pela conferência ({len(doubted)}):")
            for u in doubted:
                print(f"  {u['text']}  {u['translit'] or ''} — {u['doubt']}")
        return
    if args.action == "check":
        from .learn import relevance

        topic_id = int(args.arg)
        r = relevance.run_check(conn, topic_id, s, progress=_progress())
        t = topics.get_topic(conn, topic_id)
        scope = t["scope"] or {}
        print(f"Forma do tema: {scope.get('form_label')} · base: {scope.get('base_label') or '—'}")
        for c in scope.get("contrasts") or []:
            print(f"  fora do tema: {c['label']} ({', '.join(c['terms'])})")
        print(
            f"{r['checked']} exemplos conferidos, {r['doubted']} postos de lado ({len(r['hidden'])} novos), "
            f"{r['restored']} devolvidos à lista{'; investigação refeita' if r['discovery'] else ''}."
        )
        for u in t["units"]:
            if u["hidden"] and u["doubt"]:
                print(f"  {u['text']}  {u['translit'] or ''} — {u['doubt']}")
        return
    if args.action == "new":
        if not args.lang:
            sys.exit("Informe --lang")
        topic_id = topics.create_topic(conn, args.lang, args.arg)
    else:  # more
        topic_id = int(args.arg)
    t0 = time.monotonic()
    r = topics.run_build(conn, topic_id, s, progress=_progress(), max_pages=args.pages)
    print(
        f"Pronto em {time.monotonic() - t0:.0f}s: {r['pages']} páginas ({r['ocr']} transcritas), "
        f"{r['units']} exemplos novos, {r['errors']} páginas com erro, "
        f"{r['doubted']} postos de lado pela conferência."
    )
    _print_topic(topics.get_topic(conn, topic_id))


def cmd_vectors(args: argparse.Namespace) -> None:
    from .content import vectors

    conn = connect(get_settings().db_path)
    vconn = vectors.connect_vectors()
    if args.action == "stats":
        for r in vectors.stats(vconn):
            print(f"  {r['model']:<20} {r['lang']}  {r['pages']:>6} páginas  {r['chunks']:>6} trechos")
        return
    if args.action == "index":
        for lang in args.args or ["nor", "ara"]:
            print(f"{lang} ({args.model}):")
            r = vectors.index(conn, vconn, lang, model=args.model, limit=args.limit, progress=_progress())
            print(f"  {r['indexed']} de {r['pages']} páginas, {r['chunks']} trechos, {r['seconds']} s")
        return
    if args.action == "search":
        if len(args.args) < 2:
            sys.exit("uso: isogloss vectors search LANG PERGUNTA [--mode exact|semantic|hybrid]")
        lang, query = args.args[0], " ".join(args.args[1:])
        if args.mode == "exact":
            hits = vectors.exact(conn, lang, query, limit=args.limit)
        elif args.mode == "hybrid":
            hits = vectors.hybrid(conn, vconn, lang, query, model=args.model, limit=args.limit)
        else:
            hits = vectors.semantic(vconn, lang, query, model=args.model, limit=args.limit)
        for h in hits:
            row = conn.execute(
                "SELECT m.title, p.text FROM pages p JOIN materials m ON m.id = p.material_id "
                "WHERE p.material_id = ? AND p.page = ?",
                (h["material_id"], h["page"]),
            ).fetchone()
            first = " ".join((row["text"] or "").split())[:100] if row else ""
            score = f"{h['score']:.3f}  " if "score" in h else ""
            print(f"  {score}#{h['material_id']} p. {h['page']}  {row['title'] if row else ''}\n      {first}")
        return
    if args.action == "eval":
        from .content import vector_eval

        report = vector_eval.run(conn, vconn, langs=args.args or ["nor", "ara"], models=args.models or [args.model])
        vector_eval.print_report(report)
        if args.out:
            import json

            Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"\nrelatório: {args.out}")


def cmd_ldb(args: argparse.Namespace) -> None:
    """Language-DB-V1: baixar as fontes abertas (com as somas fixadas), montar no banco, resumir."""
    from .ldb import fetch, store
    from .ldb.sources import pick

    try:
        sources = pick(args.sources)
    except KeyError as e:
        sys.exit(str(e.args[0]))
    if args.action == "fetch":
        try:
            r = fetch.fetch(sources, repin=args.repin, progress=_progress())
        except fetch.FetchError as e:
            sys.exit(str(e))
        print(f"  {len(r['downloaded'])} baixados, {len(r['kept'])} já conferidos, {len(r['pinned'])} somas fixadas")
        return
    conn = connect(get_settings().db_path)
    if args.action == "build":
        for src in sources:
            if problems := fetch.verify(src):
                sys.exit(f"{src.id}: " + "; ".join(problems))
            print(f"{src.name} ({src.version}):", flush=True)
            r = store.write(conn, src, src.build(fetch.raw_dir()), progress=lambda key, *_: print(f"  {key}", flush=True))
            gone = f"; {r['removed']} saíram" if r["removed"] else ""
            print(f"  {r['materials']} materiais, {r['pages']} páginas, {r['items']} itens{gone}")
        return
    from .api.ldb import describe

    for src in describe(conn)["sources"]:
        if args.sources and src["id"] not in args.sources:
            continue
        state = f"montado em {src['built_at']}" if src["built_at"] else "não montado"
        print(f"{src['name']} {src['version']} ({src['license']}): {state}")
        for m in src["materials"]:
            print(f"  #{m['id']} {m['lang']}  {m['pages']:>5} páginas {m['items']:>7} itens  {m['title']}")


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    uvicorn.run("atlas.api:app", host=args.host, port=args.port, reload=args.reload)


def _answers(url: str, timeout: float = 1.0) -> bool:
    """Um Isogloss já responde neste endereço?"""
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"{url}api/health", timeout=timeout) as r:
            return bool(json.loads(r.read()).get("ok"))
    except (OSError, ValueError):
        return False


def cmd_start(args: argparse.Namespace) -> None:
    """Sobe o Isogloss (a API e as telas no mesmo endereço) e abre o navegador quando ele responde.
    Na primeira vez, as telas abrem no assistente."""
    import threading
    import webbrowser

    import uvicorn

    from .config import PROJECT_DIR
    from .i18n import load_default, tr

    s = get_settings()
    if s.db_path.is_file():  # a língua da interface; numa instalação nova, o inglês
        conn = connect(s.db_path)
        try:
            load_default(conn)
        finally:
            conn.close()
    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{args.port}/"
    if _answers(url):
        print(tr("O Isogloss já está aberto em {url}", url=url))
        if not args.no_browser:
            webbrowser.open(url)
        return
    s.db_path.parent.mkdir(parents=True, exist_ok=True)
    db = s.db_path.relative_to(PROJECT_DIR) if s.db_path.is_relative_to(PROJECT_DIR) else s.db_path
    print(tr("Isogloss em {url}  (Ctrl+C para sair)", url=url), flush=True)
    print("  " + tr("banco: {path}", path=db), flush=True)

    def open_when_ready() -> None:
        for _ in range(120):
            if _answers(url, timeout=0.5):
                webbrowser.open(url)
                return
            time.sleep(0.5)

    if not args.no_browser:
        threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run("atlas.api:app", host=args.host, port=args.port, log_level="warning")


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="isogloss", description="Isogloss — servidor")
    sub = p.add_subparsers(required=True)

    sa = sub.add_parser("start", help="abre o Isogloss no navegador (a primeira vez começa pelo assistente)")
    sa.add_argument("--host", default="127.0.0.1")
    sa.add_argument("--port", type=int, default=8000)
    sa.add_argument("--no-browser", action="store_true", help="não abre o navegador")
    sa.set_defaults(func=cmd_start)

    sp = sub.add_parser("scan", help="varre a biblioteca e atualiza o catálogo")
    sp.add_argument("--root", help="raiz da biblioteca (padrão: ATLAS_LIBRARY_ROOT)")
    sp.add_argument("--no-analyze", action="store_true", help="não abre os PDFs")
    sp.add_argument("--workers", type=int, help="processos para análise de PDFs")
    sp.set_defaults(func=cmd_scan)

    st = sub.add_parser("stats", help="resumo do catálogo")
    st.set_defaults(func=cmd_stats)

    ex = sub.add_parser("extract", help="extrai o texto dos documentos (padrão: línguas piloto)")
    ex.add_argument("--lang", action="append", help="código ISO 639-3 (pode repetir)")
    ex.add_argument("--id", type=int, action="append", help="id do material (pode repetir)")
    ex.add_argument("--all", action="store_true", help="todas as línguas")
    ex.add_argument("--force", action="store_true", help="reextrai mesmo o que já foi extraído")
    ex.add_argument("--workers", type=int, help="processos de extração")
    ex.set_defaults(func=cmd_extract)

    oc = sub.add_parser("ocr", help="transcreve páginas com o modelo de visão local")
    oc.add_argument("id", type=int, help="id do material")
    oc.add_argument("--pages", required=True, help="ex.: 10-20,35")
    oc.add_argument("--redo", action="store_true", help="refaz páginas que já têm texto")
    oc.set_defaults(func=cmd_ocr)

    se = sub.add_parser("search", help="busca no texto extraído")
    se.add_argument("query")
    se.add_argument("--lang")
    se.add_argument("--limit", type=int, default=10)
    se.set_defaults(func=cmd_search)

    tp = sub.add_parser("topic", help="temas: do livro ao exercício")
    tp.add_argument("action", choices=["new", "more", "list", "show", "check"])
    tp.add_argument("arg", nargs="?", default="", help="pedido (new) ou id do tema (more/show/check)")
    tp.add_argument("--lang", help="língua do tema (ISO 639-3), para new")
    tp.add_argument("--pages", type=int, default=10, help="páginas a consultar")
    tp.set_defaults(func=cmd_topic)

    au = sub.add_parser("audio", help="lista as faixas de áudio dos cursos (padrão: línguas piloto)")
    au.add_argument("--lang", action="append", help="código ISO 639-3 (pode repetir)")
    au.add_argument("--id", type=int, action="append", help="id do material: mostra as faixas")
    au.add_argument("--all", action="store_true", help="todas as línguas")
    au.add_argument("--force", action="store_true", help="relista mesmo o que não mudou")
    au.set_defaults(func=cmd_audio)

    li = sub.add_parser("listen", help="transcreve as faixas de um tema e acha o trecho de cada exemplo")
    li.add_argument("topic", type=int, help="id do tema")
    li.add_argument("--force", action="store_true", help="transcreve de novo as faixas já transcritas")
    li.set_defaults(func=cmd_listen)

    la = sub.add_parser("lesson-audio", help="acha na gravação do curso o trecho de cada linha de uma lição")
    la.add_argument("topic", type=int, help="id do tema da lição")
    la.set_defaults(func=cmd_lesson_audio)

    lp = sub.add_parser("lesson-points", help="acha os pontos (gramática, usos, pronúncia) de uma lição preparada")
    lp.add_argument("topic", type=int, help="id do tema da lição")
    lp.set_defaults(func=cmd_lesson_points)

    ve = sub.add_parser("vectors", help="busca semântica (experimento): índice de vetores das páginas e medição")
    ve.add_argument("action", choices=["index", "search", "stats", "eval"])
    ve.add_argument("args", nargs="*", help="index: línguas; search: língua e pergunta; eval: línguas")
    ve.add_argument("--model", default="bge-m3", help="modelo de embeddings no Ollama")
    ve.add_argument("--models", action="append", help="eval: modelos a comparar (pode repetir)")
    ve.add_argument("--mode", choices=["exact", "semantic", "hybrid"], default="semantic", help="search")
    ve.add_argument("--limit", type=int, help="index: páginas no máximo; search: resultados (padrão 10)")
    ve.add_argument("--out", help="eval: grava o relatório em JSON")
    ve.set_defaults(func=cmd_vectors)

    lb = sub.add_parser("ldb", help="Language-DB-V1: a coleção pública de fontes abertas")
    lb.add_argument("action", choices=["fetch", "build", "status"])
    lb.add_argument("sources", nargs="*", help="wikipedia, tatoeba, ud (padrão: todas)")
    lb.add_argument("--repin", action="store_true", help="fetch: aceita e fixa a versão nova de um arquivo que mudou")
    lb.set_defaults(func=cmd_ldb)

    sv = sub.add_parser("serve", help="sobe a API")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--reload", action="store_true")
    sv.set_defaults(func=cmd_serve)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
