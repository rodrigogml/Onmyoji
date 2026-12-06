"""Ponte MCP para o contrato administrativo do gateway Mini Apps."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Callable
from ...rpc import RpcError, call
from ...supervisor import endpoint

class MiniAppsMcpError(ValueError):
    """Erro operacional com código estável para tratamento pelo agente."""

    def __init__(self, message: str, code: str = "mini_apps_unavailable"):
        super().__init__(message)
        self.code = code

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": str(self)}

class MiniAppsMcpService:
    """Encaminha somente parâmetros estruturados ao daemon local autenticado."""
    def __init__(self, root: Path, rpc: Callable[..., Any] = call, endpoint_reader: Callable[[Path], tuple[str, int, str]] = endpoint):
        self.root, self.rpc, self.endpoint_reader = root.resolve(), rpc, endpoint_reader
    def invoke(self, action: str, params: dict[str, Any] | None = None) -> Any:
        oauth_alias = action.startswith("oauth.")
        namespace = "callbacks." if oauth_alias else "mini-apps."
        try:
            host, port, token = self.endpoint_reader(self.root)
            long_catalog = {"catalog.publish", "catalog.unpublish", "catalog.copy-source", "catalog.copy-data", "catalog.restore-data"}
            timeout = 120 if action in long_catalog else {
                "catalog.check-backend": 45, "tls.install-trust": 30,
            }.get(action, 200 if oauth_alias else 5)
            return self.rpc(host, port, token, namespace + action, params or {}, timeout=timeout)
        except Exception as error:
            if oauth_alias:
                raise MiniAppsMcpError("Serviço de Callbacks indisponível ou recusou a operação.") from error
            if action.startswith("catalog.") and isinstance(error, RpcError) and error.code in {
                "confirmation_required", "invalid_action", "invalid_app", "invalid_directory", "invalid_release",
                "invalid_slug", "invalid_source", "app_not_found", "release_not_found", "release_too_large",
                "slug_in_use", "source_changed", "invalid_backend", "backend_unavailable", "release_changed",
                "publication_source_required", "publication_revision_required", "invalid_revision",
                "app_busy", "data_changed", "data_too_large", "invalid_data_path", "invalid_data_revision",
                "data_target_exists", "data_io", "data_recovery_required", "invalid_manifest", "git_required", "target_exists",
            }:
                raise MiniAppsMcpError(str(error), error.code) from error
            if isinstance(error, RpcError) and error.code == "service_unavailable":
                raise MiniAppsMcpError("O serviço Mini Apps está indisponível. Confira o daemon da instância.", error.code) from error
            raise MiniAppsMcpError("Gateway Mini Apps indisponível ou recusou a operação.") from error
