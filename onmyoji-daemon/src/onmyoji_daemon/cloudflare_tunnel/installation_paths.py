"""Separa o local de instalação gerenciada dos arquivos de configuração."""
from __future__ import annotations

import os
from pathlib import Path
import stat

from ..state_layout import cloudflared_bin_path, legacy_cloudflared_bin_path
from .exception import TunnelError


def ensure_cloudflared_outside_configs(root: Path, path: str | Path) -> Path:
    """Resolve o caminho sem permitir que a seleção aponte para configs."""
    configs = root.resolve() / "configs"
    try:
        absolute = Path(os.path.abspath(path))
        resolved = absolute.resolve()
        configs_resolved = configs.resolve()
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        raise TunnelError("invalid_executable", "Não foi possível resolver o caminho do executável cloudflared.") from error
    if absolute.is_relative_to(configs) or resolved.is_relative_to(configs) or resolved.is_relative_to(configs_resolved):
        raise TunnelError("executable_in_configs", "Selecione um executável fora de configs ou instale a versão gerenciada em state.")
    return resolved


def managed_cloudflared_directory(root: Path, requested: str | Path | None = None) -> Path:
    """Valida o diretório fixo da instância, inclusive os componentes já presentes."""
    directory = cloudflared_bin_path(root)
    if requested is not None and (not isinstance(requested, (str, Path)) or Path(requested) != directory):
        raise TunnelError("invalid_install_directory", "Use o diretório gerenciado do cloudflared em state.")
    validate_managed_cloudflared_path(root, directory)
    return directory


def validate_managed_cloudflared_path(root: Path, path: Path) -> None:
    """Recusa links e pontos de redirecionamento na árvore de instalação."""
    root = root.resolve()
    try:
        if not path.is_relative_to(root) or ensure_cloudflared_outside_configs(root, path) != path:
            raise TunnelError("invalid_install_directory", "A instalação gerenciada deve permanecer no diretório da instância em state.")
        for component in (path, *path.parents):
            if component == root:
                break
            try:
                info = component.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise TunnelError("invalid_install_directory", "A instalação gerenciada não aceita links ou junctions em seus caminhos.")
    except OSError as error:
        raise TunnelError("invalid_install_directory", "Não foi possível validar o diretório de instalação gerenciada.") from error


def relocated_cloudflared_path(root: Path, value: str) -> str:
    """Traduz referências legadas depois de o layout mover o diretório padrão."""
    legacy = legacy_cloudflared_bin_path(root)
    candidate = Path(value)
    if candidate.is_absolute() and candidate.is_relative_to(legacy):
        target = cloudflared_bin_path(root) / candidate.relative_to(legacy)
        if ".." not in target.parts and target.exists():
            return str(target)
    return value
