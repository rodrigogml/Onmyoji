"""Interface MCP stdio do navegador, delegada ao Gateway por loopback."""

from __future__ import annotations

import asyncio
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from .configuration import BrowserError, PORTAL_ID


DEFINITIONS = {
    "list_portals": ("Lista os portais autorizados para o projeto e a disponibilidade de navegação pública.", {}),
    "open_url": ("Abre uma página pública na sessão da conversa.", {"url": 4096}),
    "open_portal": ("Abre um portal cadastrado e seleciona o perfil persistente correspondente.", {"portal": 64}),
    "inspect": ("Lê o texto visível e obtém referências aos controles da aba atual.", {}),
    "screenshot": ("Captura a renderização visual da aba em uso.", {}),
    "click": ("Clica numa referência obtida por inspect.", {"target": 64}),
    "fill": ("Preenche um campo comum. Use login para autenticar um portal cadastrado.", {"target": 64, "text": 4000}),
    "login": ("Autentica um portal autorizado com o KeePass e retorna apenas o resultado.", {"portal": 64}),
}


def validate_call(name: str, arguments: dict):
    if not isinstance(name, str) or name not in DEFINITIONS or not isinstance(arguments, dict):
        raise BrowserError("invalid_tool")
    fields = DEFINITIONS[name][1]
    if arguments.keys() != fields.keys() or any(not isinstance(value, str) or len(value) > fields[key]
                                                for key, value in arguments.items()):
        raise BrowserError("invalid_request")
    if "portal" in arguments and not PORTAL_ID.fullmatch(arguments["portal"]):
        raise BrowserError("invalid_portal")


def _call(port: int, capability: str, name: str, arguments: dict) -> dict:
    from .service import TOOL_PATH

    validate_call(name, arguments)
    request = Request(f"http://127.0.0.1:{port}{TOOL_PATH}", method="POST",
                      data=json.dumps({"tool": name, "arguments": arguments}).encode("utf-8"),
                      headers={"Authorization": f"Bearer {capability}", "Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=215) as response:
            return json.loads(response.read(1024 * 1024))
    except HTTPError as error:
        with error:
            payload = json.loads(error.read(8192))
            raise BrowserError(payload.get("error", {}).get("code", "browser_unavailable"), error.code) from None
    except (URLError, OSError, ValueError):
        raise BrowserError("browser_unavailable", 503) from None


def create_server(port: int, capability: str):
    from mcp.server import Server
    from mcp.types import CallToolResult, ImageContent, ListToolsResult, TextContent, Tool

    async def list_tools(_context, _params):
        return ListToolsResult(tools=[
            Tool(name=name, description=description, input_schema={
                "type": "object", "required": list(fields), "additionalProperties": False,
                "properties": {key: {"type": "string", "maxLength": limit} for key, limit in fields.items()},
            }) for name, (description, fields) in DEFINITIONS.items()
        ])

    async def call_tool(_context, params):
        try:
            data = await asyncio.to_thread(_call, port, capability, params.name, params.arguments or {})
            if params.name == "screenshot" and "image" in data:
                return CallToolResult(content=[ImageContent(type="image", data=data["image"], mime_type="image/jpeg")])
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
                                  structured_content=data)
        except BrowserError as error:
            data = {"error": {"code": error.code}}
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(data))],
                                  structured_content=data, is_error=True)
        except Exception:
            return CallToolResult(content=[TextContent(type="text", text="Navegador indisponível.")], is_error=True)

    return Server("Onmyoji Browser", version="1.0.0", on_list_tools=list_tools, on_call_tool=call_tool)


async def main():
    from mcp.server.stdio import stdio_server

    port = int(os.environ.get("ONMYOJI_BROWSER_PORT", "0"))
    capability = os.environ.get("ONMYOJI_BROWSER_CAPABILITY", "")
    if not 1 <= port <= 65535 or len(capability) != 43:
        return
    server = create_server(port, capability)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
