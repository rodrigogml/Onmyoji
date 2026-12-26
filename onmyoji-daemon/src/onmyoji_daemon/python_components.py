"""Catálogo de componentes compartilhado entre a instalação e a manutenção Web."""
from __future__ import annotations

import os
from pathlib import Path
import re

PYTHON_COMPONENTS = (
    ("pip", "Ambiente", "Instalação de bibliotecas"),
    ("aiohttp", "Daemon", "Daemon, Telegram e Mini Apps"),
    ("cryptography", "Daemon", "Daemon e certificados locais"),
    ("pywebpush", "Daemon", "Notificações Web Push"),
    ("py-vapid", "Daemon", "Identificação do servidor Web Push"),
    ("pywin32", "Windows e Excel", "Serviço do Windows e MCP Excel desktop"),
    ("boto3", "Daemon", "MCP AWS"),
    ("paramiko", "Daemon", "MCP SSH"),
    ("setuptools", "Base MCP", "Host MCP e instalação de componentes"),
    ("mcp", "Base MCP", "Host de todas as integrações MCP"),
    ("pykeepass", "Base MCP", "Vault, OAuth e integrações com credenciais"),
    ("IMAPClient", "Base MCP", "MCP E-mail"),
    ("jsonschema", "Base MCP", "Validação de dados e schemas MCP"),
    ("BrazilFiscalReport", "Daemon e MCP", "DANFSe"),
    ("croniter", "Daemon", "Agendamentos e expressões cron"),
    ("tzdata", "Daemon", "Fusos horários IANA dos agendamentos"),
    ("PyMuPDF", "Documentos", "MCP PDF e OCR"),
    ("pypdf", "Documentos", "MCP PDF"),
    ("reportlab", "Documentos", "MCP PDF"),
    ("Pillow", "Daemon e documentos", "Miniaturas no chat, MCP PDF e OCR"),
    ("openpyxl", "Documentos", "MCP PDF e OCR"),
    ("pyHanko", "Documentos", "MCP PDF e PDF/A"),
    ("ocrmypdf", "OCR básico", "MCP OCR e PDF pesquisável"),
    ("paddleocr", "OCR avançado", "MCP OCR avançado"),
    ("paddlepaddle", "OCR avançado", "MCP OCR avançado CPU"),
    ("paddlepaddle-gpu", "OCR avançado", "MCP OCR avançado NVIDIA"),
)

OPERATIONS = {
    "venv": "Criar ambiente isolado",
    "pip": "Preparar pip",
    "daemon": "Daemon",
    "push": "Notificações Web Push",
    "mcp": "Base MCP",
    "documents": "PDF e OCR básico",
    "cpu": "OCR avançado para CPU",
    "gpu": "OCR avançado para GPU NVIDIA",
    "excel": "Excel desktop",
    "all": "Todos os componentes básicos",
}


def package_name(requirement: str) -> str:
    return re.match(r"[\w.-]+", requirement)[0]


def specifications() -> dict[str, list[str]]:
    """Usa as mesmas restrições dos instaladores, inclusive quando um pacote tem vários consumidores."""
    from .management import runtime_requirements
    from .mcp.runtime import MCP_REQUIREMENTS
    from .mcp.ocr.runtime import BASE_REQUIREMENTS, OCR_REQUIREMENTS, ADVANCED_REQUIREMENTS, GPU_REQUIREMENT

    groups = {"daemon": runtime_requirements(), "mcp": list(MCP_REQUIREMENTS),
              "documents": [*BASE_REQUIREMENTS, *OCR_REQUIREMENTS],
              "cpu": list(ADVANCED_REQUIREMENTS), "gpu": [ADVANCED_REQUIREMENTS[0], GPU_REQUIREMENT]}
    groups["push"] = [r for r in groups["daemon"] if package_name(r) in {"pywebpush", "py-vapid", "cryptography"}]
    if os.name == "nt":
        groups["excel"] = [r for r in groups["daemon"] if package_name(r) in {"pywin32", "jsonschema"}]
    return groups


def prepare(root: Path, target: str, report) -> None:
    """Executa apenas receitas da instância. Nenhum argumento do pip vem do navegador."""
    from . import management, runtime
    from .mcp import runtime as mcp
    from .mcp.excel.config.setup import prepare_components
    from .mcp.ocr import runtime as ocr

    if target not in OPERATIONS or (target == "excel" and os.name != "nt"):
        raise ValueError
    if not runtime.is_isolated(root) and runtime.installation_requires_sudo(root):
        raise PermissionError
    if target == "venv":
        if not runtime.is_isolated(root) or runtime.python(root).exists():
            raise ValueError
        report("venv")
        runtime.ensure(root, [], "import sys, pip; assert sys.prefix != sys.base_prefix")
    elif target == "pip":
        report("pip")
        executable = runtime.python(root)
        result, _ = runtime.run_with_progress(
            [str(executable), "-I", "-B", "-m", "ensurepip", "--upgrade"], environment=runtime._environment(),
            timeout=180, stage="Preparando o pip.", progress=None)
        if result:
            raise RuntimeError
        runtime.ensure(root, [], "import pip")
    elif target == "push":
        report("push")
        runtime.ensure(root, specifications()["push"], management.WEB_PUSH_PROBE)
    elif target == "excel":
        report("excel")
        prepare_components(root)
    else:
        if target in {"daemon", "all"}:
            report("daemon")
            ok, _ = management.ensure_runtime(root, repair=True)
            if not ok:
                raise RuntimeError
        if target == "mcp":
            report("mcp")
            mcp.ensure_mcp_runtime(root)
        if target in {"all", "documents", "cpu", "gpu"}:
            # O instalador documental já prepara a base MCP antes de instalar as bibliotecas.
            ocr.install_runtime(root, "advanced" if target in {"cpu", "gpu"} else "base",
                                gpu=target == "gpu", on_step=report)
