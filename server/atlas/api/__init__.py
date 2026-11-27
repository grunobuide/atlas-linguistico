"""API HTTP do Atlas (FastAPI), dividida por domínio. Rodar com: uv run atlas serve

- library: catálogo, tarefas em segundo plano, páginas, OCR e áudio;
- topics: temas e lições, prática, revisão, memória e perfil das línguas;
- sessions: investigações e leituras guardadas a cada passo, e o balanço;
- paths: percursos de aprendizagem progressiva (as lições de um livro de curso);
- plan: configuração de sessão (o que fazer agora, pela língua, modo, duração e tema);
- speech: fala do estudante (leitura em voz alta e respostas ditas, pelo reconhecedor local);
- ai: escolha do provedor de IA;
- settings: línguas da interface e de apoio (a do cabeçalho X-Atlas-Lang vale para cada pedido);
- ldb: Language-DB-V1, a coleção pública de fontes abertas (licenças e atribuições);
- firstrun: o assistente da primeira vez (línguas, tutor, biblioteca, Language-DB-V1).

O mesmo servidor entrega as telas (atlas-linguistico-pessoal/, como estão: módulos do navegador,
sem etapa de build), em http://127.0.0.1:8000/. Só atende pedidos endereçados a este computador
(localhost): uma página de fora que tente falar com ele por outro nome (DNS rebinding) é recusada.
"""

from __future__ import annotations

import mimetypes
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__, i18n, jobs
from ..config import get_settings
from ..db import connect
from . import ai, firstrun, ldb, library, paths, plan, sessions, settings, speech, topics

# no Windows, o registro pode dizer text/plain para .js, e o navegador recusa o módulo
for _type, _ext in (("text/javascript", ".js"), ("text/css", ".css"), ("image/svg+xml", ".svg")):
    mimetypes.add_type(_type, _ext)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # tarefas que rodavam quando o servidor caiu: interrompidas, ou de volta à fila
    conn = connect(get_settings().db_path)
    try:
        i18n.load_default(conn)
        jobs.recover(conn)
    finally:
        conn.close()
    yield


class LanguageMiddleware:
    """A língua das mensagens de cada pedido: o cabeçalho X-Atlas-Lang (i18n.py)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        code = dict(scope["headers"]).get(b"x-atlas-lang", b"").decode("latin-1")
        with i18n.using(code):
            await self.app(scope, receive, send)


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def host_name(header: str) -> str:
    """O nome do cabeçalho Host, sem a porta ("[::1]:8000" → "::1")."""
    header = header.strip().lower()
    if header.startswith("["):
        return header[1 : header.find("]")] if "]" in header else header
    return header.rsplit(":", 1)[0] if header.count(":") == 1 else header


class LocalHostMiddleware:
    """Só pedidos para localhost (e os nomes de ATLAS_ALLOWED_HOSTS, separados por vírgula; "*"
    libera todos, para quem sobe o servidor numa rede de confiança)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        extra = {h.strip().lower() for h in os.environ.get("ATLAS_ALLOWED_HOSTS", "").split(",") if h.strip()}
        host = host_name(dict(scope["headers"]).get(b"host", b"").decode("latin-1"))
        if "*" in extra or host in LOCAL_HOSTS or host in extra:
            return await self.app(scope, receive, send)
        response = JSONResponse({"detail": "Host not allowed"}, status_code=400)
        return await response(scope, receive, send)


class FreshStaticFiles(StaticFiles):
    """Arquivos das telas sempre conferidos com o servidor (uma atualização vale ao recarregar)."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app = FastAPI(title="Atlas Linguístico", version=__version__, lifespan=lifespan)
app.add_middleware(LanguageMiddleware)
app.add_middleware(LocalHostMiddleware)
for module in (library, topics, sessions, paths, plan, speech, ai, settings, ldb, firstrun):
    app.include_router(module.router)


def mount_web(web_dir) -> bool:
    """As telas: index.html na raiz e as pastas que ele usa (src/ no código, assets/ num build)."""
    index = web_dir / "index.html"
    if not index.is_file():
        return False

    @app.get("/", include_in_schema=False)
    def index_html() -> FileResponse:
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    for sub in ("src", "assets"):
        if (web_dir / sub).is_dir():
            app.mount(f"/{sub}", FreshStaticFiles(directory=web_dir / sub), name=f"web-{sub}")
    return True


mount_web(get_settings().web_dir)
