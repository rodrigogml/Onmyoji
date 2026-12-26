"""Compatibilidade do MCP com o runtime único da instância."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import subprocess

from .. import runtime as shared_runtime


MCP_REQUIREMENT = "mcp>=2,<3"
OAUTH_REQUIREMENT = "pykeepass>=4.1,<5"
EMAIL_REQUIREMENT = "IMAPClient>=3,<4"
IMAGE_REQUIREMENT = "Pillow>=12.1,<14"
VALIDATION_REQUIREMENT = "jsonschema>=4,<5"
DANFSE_REQUIREMENT = "BrazilFiscalReport==1.5.0"
SETUPTOOLS_REQUIREMENT = "setuptools>=65"
MCP_REQUIREMENTS = (SETUPTOOLS_REQUIREMENT, MCP_REQUIREMENT, OAUTH_REQUIREMENT, EMAIL_REQUIREMENT,
                    IMAGE_REQUIREMENT, VALIDATION_REQUIREMENT, DANFSE_REQUIREMENT)


class McpRuntimeError(RuntimeError):
    """Indica que o runtime único não pode atender ao MCP."""


def mcp_runtime_directory(root: Path) -> Path:
    """Retorna o local do runtime isolado único, quando selecionado."""
    return shared_runtime.venv_path(root)


def mcp_runtime_python(root: Path) -> Path:
    return shared_runtime.python(root)


def _probe() -> str:
    return "import setuptools; from importlib.metadata import version; from pykeepass import PyKeePass; from imapclient import IMAPClient; from PIL import Image; from jsonschema import Draft202012Validator; from brazilfiscalreport.danfse import Danfse; value=tuple(map(int, version('mcp').split('.')[:2])); assert (2, 0) <= value < (3, 0)"


def mcp_runtime_ready(root: Path) -> bool:
    try:
        executable = mcp_runtime_python(root)
        if not executable.is_file():
            return False
        completed = subprocess.run([str(executable), "-I", "-B", "-c", _probe()], text=True, capture_output=True, timeout=10, check=False)
        return completed.returncode == 0
    except (OSError, subprocess.TimeoutExpired, shared_runtime.RuntimeError):
        return False


def ensure_mcp_runtime(root: Path, progress: Callable[[str], None] | None = None, *, use_sudo: bool = False) -> str:
    """Prepara os componentes MCP com autorização explícita para instalação global.

    ``use_sudo`` é repassado ao runtime central, que restringe a elevação ao pip
    global e mantém a validação sob a conta original.

    Raises:
        McpRuntimeError: Se o runtime central não puder preparar ou validar as
            dependências, preservando seu diagnóstico operacional.
    """
    try:
        installation_options = {"use_sudo": True} if use_sudo else {}
        return shared_runtime.ensure(root, list(MCP_REQUIREMENTS), _probe(), progress, **installation_options)
    except shared_runtime.RuntimeError as error:
        raise McpRuntimeError(str(error)) from error
