"""Rota de prova usada pelos listeners HTTP do daemon."""
from pathlib import Path

from aiohttp import web

from .proof import HEADER, PREFIXES, RESPONSE, RESPONSE_HEADERS, receive


def register_proof(app: web.Application, root: Path, service: str) -> None:
    async def confirm(request: web.Request) -> web.Response:
        authorities = request.headers.getall("Host", [])
        response = receive(root, service, request.raw_path, request.method, authorities[0]) if len(authorities) == 1 else None
        if response is None:
            raise web.HTTPNotFound(headers={"Cache-Control": "no-store"})
        return web.Response(body=RESPONSE, content_type="text/html", charset="utf-8",
                            headers={**RESPONSE_HEADERS, HEADER: response})

    app.router.add_get(PREFIXES[service] + "{nonce:[a-f0-9]{48}}", confirm, allow_head=False)
