"""Servidor MCP local do Onmyōji, exposto somente por stdio."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys
from typing import Any

from .configuration import McpConfiguration
from .todoist.tools import TodoistToolRegistry
from .omie.tools import OmieToolRegistry
from .btg.tools import BtgToolRegistry
from ..cloudflare_tunnel.exception import TunnelError
from .cloudflare.tools import CloudflareToolRegistry
from .eccovox.tools import EccoVoxToolRegistry
from .forward_email.tools import ForwardEmailToolRegistry
from .notion.tools import NotionToolRegistry
from .aws.tools import AwsToolRegistry
from .mysql.tools import MySQLToolRegistry
from .ssh.tools import SshToolRegistry
from .bis2cmd.tools import Bis2CmdToolRegistry
from .bis10cmd.tools import Bis10CmdToolRegistry
from .bis10cmd import Bis10CmdError
from .google.tools import GoogleToolRegistry
from .spotify.tools import SpotifyToolRegistry
from .memory.tools import MemoryToolRegistry
from .data_tables.tools import DataTablesToolRegistry
from .telegram.tools import TelegramToolRegistry
from .mini_apps.tools import MiniAppsToolRegistry
from .tasks import TasksToolRegistry
from .notes import NotesToolRegistry
from ..notes.contracts import NotesError
from .mini_apps.service import MiniAppsMcpError
from .file_review.exception import FileReviewMcpError
from .file_review.tools import FileReviewToolRegistry
from .publication.tools import PublicationMcpError, PublicationToolRegistry
from .workflows import WorkflowRegistry
from .instructions import McpInstructionRegistry
from .email.tools import EmailToolRegistry
from .pdf.tools import PdfToolRegistry
from .ocr.tools import OcrToolRegistry
from .excel.tools import ExcelToolRegistry
from .excel.exception import ExcelExceptions
from .document_processing.contracts import DocumentError
from .mercado.exception import MercadoError
from .mercado.tools import MercadoToolRegistry
from .vintem.errors import VintemError
from .vintem.tools import VintemToolRegistry
from .credentials.keepass import CredentialError
from .nfse.certificate import NfseError
from .nfse.tools import NfseToolRegistry
from .omie import OmieError


class McpApplication:
    """Orquestra módulos MCP sem depender do transporte do protocolo."""

    def __init__(self, root: Path):
        self.configuration = McpConfiguration(root)
        self.todoist = TodoistToolRegistry(self.configuration)
        self.omie = OmieToolRegistry(self.configuration)
        self.btg = BtgToolRegistry(self.configuration)
        self.cloudflare = CloudflareToolRegistry(self.configuration.root)
        self.eccovox = EccoVoxToolRegistry(self.configuration)
        self.forward_email = ForwardEmailToolRegistry(self.configuration)
        self.notion = NotionToolRegistry(self.configuration)
        self.aws = AwsToolRegistry(self.configuration)
        self.mysql = MySQLToolRegistry(self.configuration)
        self.ssh = SshToolRegistry(self.configuration)
        self.bis2cmd = Bis2CmdToolRegistry(self.configuration)
        self.bis10cmd = Bis10CmdToolRegistry(self.configuration)
        self.google = GoogleToolRegistry(self.configuration)
        self.spotify = SpotifyToolRegistry(self.configuration)
        self.memory = MemoryToolRegistry(self.configuration)
        self.data_tables = DataTablesToolRegistry(self.configuration)
        self.telegram = TelegramToolRegistry(self.configuration.root)
        self.mini_apps = MiniAppsToolRegistry(self.configuration.root)
        self.tasks = TasksToolRegistry(self.configuration.root)
        self.notes = NotesToolRegistry(self.configuration.root)
        self.file_review = FileReviewToolRegistry(self.configuration.root)
        self.publication = PublicationToolRegistry(self.configuration.root)
        self.workflows = WorkflowRegistry(self.configuration)
        self.instructions_registry = McpInstructionRegistry(self.configuration)
        self.email = EmailToolRegistry(self.configuration)
        self.pdf = PdfToolRegistry(self.configuration)
        self.ocr = OcrToolRegistry(self.configuration)
        self.excel = ExcelToolRegistry(self.configuration)
        self.mercado = MercadoToolRegistry(self.configuration)
        self.vintem = VintemToolRegistry(self.configuration)
        self.nfse = NfseToolRegistry(self.configuration.root)

    def definitions(self) -> list[dict[str, Any]]:
        return self.todoist.definitions() + self.omie.definitions() + self.btg.definitions() + self.cloudflare.definitions() + self.eccovox.definitions() + self.forward_email.definitions() + self.notion.definitions() + self.aws.definitions() + self.mysql.definitions() + self.ssh.definitions() + self.bis2cmd.definitions() + self.bis10cmd.definitions() + self.google.definitions() + self.spotify.definitions() + self.memory.definitions() + self.data_tables.definitions() + self.telegram.definitions() + self.mini_apps.definitions() + self.file_review.definitions() + self.publication.definitions() + self.workflows.definitions() + self.email.definitions() + self.pdf.definitions() + self.ocr.definitions() + self.excel.definitions() + self.mercado.definitions() + self.vintem.definitions() + self.nfse.definitions() + self.tasks.definitions() + self.notes.definitions()

    def instructions(self) -> str | None:
        """Publica as contribuições dos módulos MCP habilitados."""
        return self.instructions_registry.developer_instructions()

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name.startswith("notes."):
            return self.notes.call(name, arguments)
        if name.startswith("tasks."):
            return self.tasks.call(name, arguments)
        if name.startswith("nfse."):
            return self.nfse.call(name, arguments)
        if name.startswith("vintem."):
            return self.vintem.call(name, arguments)
        if name.startswith(("mercado.", "mercadolivre.", "mercadopago.")):
            return self.mercado.call(name, arguments)
        if name.startswith("gateway."):
            return self.publication.call(name, arguments)
        if name.startswith("pdf."):
            return self.pdf.call(name, arguments)
        if name.startswith("ocr."):
            return self.ocr.call(name, arguments)
        if name.startswith("excel."):
            return self.excel.call(name, arguments)
        if name.startswith("email."):
            return self.email.call(name, arguments)
        if name.startswith("btg."):
            return self.btg.call(name, arguments)
        if name.startswith("omie."):
            return self.omie.call(name, arguments)
        if name.startswith("cloudflare."):
            return self.cloudflare.call(name, arguments)
        if name.startswith("eccovox."):
            return self.eccovox.call(name, arguments)
        if name.startswith("forward_email."):
            return self.forward_email.call(name, arguments)
        if name.startswith("notion."):
            return self.notion.call(name, arguments)
        if name.startswith("aws."):
            return self.aws.call(name, arguments)
        if name.startswith("mysql."):
            return self.mysql.call(name, arguments)
        if name.startswith("ssh."):
            return self.ssh.call(name, arguments)
        if name.startswith("bis2cmd."):
            return self.bis2cmd.call(name, arguments)
        if name.startswith("bis10cmd."):
            return self.bis10cmd.call(name, arguments)
        if name.startswith("google."):
            return self.google.call(name, arguments)
        if name.startswith("spotify."):
            return self.spotify.call(name, arguments)
        if name.startswith("memory."):
            return self.memory.call(name, arguments)
        if name.startswith("data_tables."):
            return self.data_tables.call(name, arguments)
        if name.startswith("telegram."):
            return self.telegram.call(name, arguments)
        if name.startswith("mini_apps."):
            return self.mini_apps.call(name, arguments)
        if name.startswith("file_review."):
            return self.file_review.call(name, arguments)
        if name.startswith("workflows."):
            return self.workflows.call(name, arguments)
        return self.todoist.call(name, arguments)


def create_server(root: Path):
    """Cria o servidor MCP com tools calculadas a cada ``tools/list``."""
    from mcp.server import Server
    from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

    application = McpApplication(root)

    async def list_tools(_ctx, _params):
        return ListToolsResult(tools=[Tool(name=item["name"], description=item["description"], input_schema=item["input_schema"]) for item in application.definitions()])

    async def call_tool(_ctx, params):
        try:
            if params.name.startswith(("pdf.", "ocr.", "excel.", "bis10cmd.", "file_review.", "mercado.", "mercadolivre.", "mercadopago.", "omie.", "vintem.", "nfse.", "tasks.", "notes.", "cloudflare.")):
                data = await asyncio.to_thread(application.call, params.name, params.arguments or {})
            else:
                data = application.call(params.name, params.arguments or {})
            text = json.dumps(data, ensure_ascii=False)
            return CallToolResult(content=[TextContent(type="text", text=text)], structured_content=data)
        except Exception as error:
            # Erros de domínio já são sanitizados; nunca serialize exceções ou tracebacks.
            if params.name.startswith("cloudflare."):
                code, message = ("cloudflare_unavailable", "Não foi possível concluir a operação Cloudflare.")
                if isinstance(error, TunnelError):
                    code, message = error.code, str(error)
                data = {"error": {"code": code, "message": message}}
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
                                      structured_content=data, is_error=True)
            if params.name.startswith("notes."):
                data = {"error": {"code": "notes_unavailable", "message": "Não foi possível concluir a operação de Notas."}}
                if isinstance(error, NotesError):
                    data["error"] = {"code": error.code, "message": str(error)}
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
                                      structured_content=data, is_error=True)
            if params.name.startswith("nfse."):
                data = {"error": {"code": "nfse_error", "message": "Não foi possível concluir a consulta de NFS-e."}}
                if isinstance(error, (NfseError, CredentialError)):
                    data["error"] = {"code": error.code, "message": str(error)}
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))],
                                      structured_content=data, is_error=True)
            if isinstance(error, OmieError):
                data = {"error": error.as_dict()}
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))], structured_content=data, is_error=True)
            if params.name.startswith("excel.") and isinstance(error, DocumentError):
                data = {"error": {"code": error.code, "message": str(error)}}
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))], structured_content=data, is_error=True)
            if isinstance(error, (PublicationMcpError, FileReviewMcpError, Bis10CmdError, ExcelExceptions, MiniAppsMcpError)):
                data = {"error": error.as_dict()}
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))], structured_content=data, is_error=True)
            if isinstance(error, (MercadoError, VintemError)):
                data = {"error": error.as_dict()}
                return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))], structured_content=data, is_error=True)
            if params.name.startswith("vintem."):
                return CallToolResult(content=[TextContent(type="text", text="Não foi possível concluir a operação no Vintém.")], is_error=True)
            return CallToolResult(content=[TextContent(type="text", text=str(error))], is_error=True)

    server = Server("Onmyoji", version="0.1.0", instructions=application.instructions(), on_list_tools=list_tools, on_call_tool=call_tool)
    server.document_application = application
    return server


async def serve(root: Path) -> None:
    """Atende um único cliente MCP no transporte stdio."""
    from mcp.server.stdio import stdio_server

    server = create_server(root)
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
    finally:
        server.document_application.pdf.close()
        server.document_application.ocr.close()
        server.document_application.excel.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="onmyoji-mcp")
    parser.add_argument("--onmyoji-root", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        asyncio.run(serve(args.onmyoji_root.resolve()))
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        print(f"Erro ao iniciar o MCP Onmyoji: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
