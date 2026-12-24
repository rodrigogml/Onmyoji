"""MCP stdio privado. A espera assíncrona não ocupa uma conexão do painel Web."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import secrets
from urllib.request import build_opener, ProxyHandler, Request

TOOL_PATH = "/_onmyoji/specialists"
SERVER_NAME = "onmyoji_specialists"
_REFERENCE = {"specialist_id": {"type": "string", "minLength": 1},
              "source_id": {"type": "string", "description": "Origem exata fornecida pelo catálogo."}}
TOOLS = {
    "list_specialists": ("Consulte os especialistas disponíveis nesta conversa e no projeto.", {}),
    "get_specialist": ("Leia os trabalhos, esquemas JSON, resultados e restrições do especialista.", _REFERENCE),
    "call_specialist": ("Execute um trabalho delegável. Consulte get_specialist e envie somente inputs válidos. "
                        "Uma continuação do mesmo trabalho reutiliza a delegação pendente.",
                        {**_REFERENCE, "work_id": {"type": "string", "minLength": 1}, "inputs": {"type": "object"}}),
}


def configuration(root, port, capability):
    from ..mcp.codex import DEFAULT_TOOLS_APPROVAL_MODE
    from ..mcp.runtime import mcp_runtime_python

    return {"command": str(mcp_runtime_python(root)),
            "args": ["-B", "-P", "-m", "onmyoji_daemon.specialists.transport"],
            "env": {"PYTHONPATH": str(Path(__file__).resolve().parents[2]),
                    "ONMYOJI_SPECIALISTS_PORT": str(port), "ONMYOJI_SPECIALISTS_TOKEN": capability},
            "default_tools_approval_mode": DEFAULT_TOOLS_APPROVAL_MODE,
            # Sem a barreira o App Server pode enviar o primeiro pedido antes do handshake stdio.
            "required": True, "startup_timeout_sec": 30,
            # O relógio renovável e o cancelamento pertencem ao Gateway, inclusive no modo sem limite.
            "tool_timeout_sec": 2147483647}


def _post(port, token, body):
    request = Request(f"http://127.0.0.1:{port}{TOOL_PATH}", method="POST",
                      data=json.dumps(body, ensure_ascii=False, allow_nan=False).encode(),
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with build_opener(ProxyHandler({})).open(request, timeout=12) as response:
        return json.load(response)


def create_server(port, token):
    from mcp.server import Server
    from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

    instance = secrets.token_hex(24)

    async def list_tools(_context, _params):
        return ListToolsResult(tools=[Tool(name=name, description=description, input_schema={
            "type": "object", "properties": fields, "required": list(fields), "additionalProperties": False,
        }) for name, (description, fields) in TOOLS.items()])

    async def call_tool(context, params):
        identifier = hashlib.sha256(json.dumps([instance, context.request_id]).encode()).hexdigest()
        body = {"request_id": identifier, "tool": params.name, "arguments": params.arguments or {}}
        try:
            while True:
                envelope = await asyncio.to_thread(_post, port, token, body)
                if not envelope.get("pending"):
                    result = envelope["response"]
                    break
                await asyncio.sleep(0.25)
                body = {"request_id": identifier}
        except (OSError, ValueError, KeyError, RecursionError):
            result = {"error": {"code": "specialist_transport", "message":
                      "Comunicação interrompida. Confira o estado do trabalho antes de repetir qualquer ação."}}
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                              structured_content=result, is_error="error" in result)

    return Server("Onmyoji Specialists", version="1.0.0", on_list_tools=list_tools, on_call_tool=call_tool)


async def main():
    from mcp.server.stdio import stdio_server

    port = int(os.environ["ONMYOJI_SPECIALISTS_PORT"])
    token = os.environ["ONMYOJI_SPECIALISTS_TOKEN"]
    if not 1 <= port <= 65535 or len(token) != 43:
        return
    server = create_server(port, token)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
