"""Ferramentas MCP explícitas para o gateway Mini Apps."""
from __future__ import annotations

from typing import Any

from .service import MiniAppsMcpError, MiniAppsMcpService


SLUG = {"type": "string", "minLength": 1, "maxLength": 63, "pattern": r"^[a-z0-9]+(?:-[a-z0-9]+)*$"}
WORKSPACE_PATH = {"type": "string", "minLength": 1, "description": "Subdiretório absoluto no workspace do Shikigami."}
CATALOG_APP_FIELDS = {
    "title": {"type": "string", "minLength": 1, "maxLength": 120},
    "description": {"type": "string", "maxLength": 600},
    "root_path": WORKSPACE_PATH,
    "source_path": {"type": "string", "description": "Pasta servida, relativa a app/. Padrão public para estático e . para backend."},
    "image": {"type": "string", "description": "Alias de imagem aprovada pelo operador para o backend."},
    "command": {"type": "array", "items": {"type": "string"}, "description": "Executável e argumentos do backend no contêiner, sem shell implícito."},
}


class MiniAppsToolRegistry:
    """Expõe operações administrativas e cópias locais delimitadas ao workspace."""

    _TOOLS = {
        "status": ("status", "Consulta o estado do Gateway Mini Apps e a quantidade de publicações.", False, {}),
        "diagnose": ("diagnose", "Diagnostica pré-requisitos locais e públicos das Mini Apps.", False, {}),
        "list": ("list", "Lista as Mini Apps publicadas.", False, {}),
        "events": ("events", "Lista eventos recentes; informe id para restringir a uma Mini App.", False, {"id": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 1000}}),
        "create": ("create", "Cria o registro de uma Mini App a partir de referências existentes no workspace; não envia arquivos.", True, {}),
        "inspect": ("inspect", "Consulta uma Mini App pelo id.", False, {"id": {"type": "string", "minLength": 1}}),
        "update": ("update", "Altera os metadados de uma Mini App existente; não envia arquivos.", True, {"id": {"type": "string", "minLength": 1}, "values": {"type": "object"}}),
        "publish": ("publish", "Publica uma Mini App já registrada.", True, {"id": {"type": "string", "minLength": 1}}),
        "unpublish": ("unpublish", "Remove uma Mini App da publicação sem apagar seu código no workspace.", True, {"id": {"type": "string", "minLength": 1}}),
        "reload": ("reload", "Recarrega uma Mini App publicada.", True, {"id": {"type": "string", "minLength": 1}}),
        "delete": ("delete", "Exclui o registro de uma Mini App; não apaga arquivos no workspace.", True, {"id": {"type": "string", "minLength": 1}}),
        "tls_status": ("tls.status", "Consulta os certificados TLS locais do Gateway.", False, {}),
        "tls_install_trust": ("tls.install-trust", "Instala a CA local como confiável nesta máquina.", True, {}),
        "oauth_callback_url": ("oauth.callback-url", "Obtém a URI de callback OAuth do BTG MCP.", False, {}),
        "oauth_info": ("oauth.info", "Consulta a configuração OAuth remota do perfil BTG.", False, {"profile": {"type": "string", "minLength": 1}}),
        "oauth_active": ("oauth.active", "Consulta a autorização OAuth BTG ativa para um perfil.", False, {"profile": {"type": "string", "minLength": 1}}),
        "oauth_start": ("oauth.start", "Inicia a autorização OAuth remota do perfil BTG.", True, {"profile": {"type": "string", "minLength": 1}}),
        "oauth_status": ("oauth.status", "Consulta uma sessão OAuth BTG.", False, {"session_id": {"type": "string", "minLength": 1}, "profile": {"type": "string"}}),
        "oauth_cancel": ("oauth.cancel", "Cancela uma sessão OAuth BTG pendente.", True, {"session_id": {"type": "string", "minLength": 1}, "profile": {"type": "string"}}),
        "oauth_cancel_active": ("oauth.cancel-active", "Cancela a autorização OAuth BTG ativa de um perfil.", True, {"profile": {"type": "string", "minLength": 1}}),
        "catalog_list": ("catalog.list", "Lista o catálogo de Mini Apps desta instância.", False, {}),
        "catalog_inspect": ("catalog.inspect", "Consulta estado e endereços de uma Mini App do catálogo.", False, {"slug": SLUG}),
        "catalog_check_backend": ("catalog.check-backend", "Lista aliases aprovados e confere Docker e a imagem local antes da publicação.", False, {
            "image": {"type": "string", "description": "Alias opcional da imagem a verificar no Docker local."},
        }),
        "catalog_create": ("catalog.create", "Registra uma Mini App privada a partir do workspace.", True, {
            "slug": SLUG, "kind": {"type": "string", "enum": ["static", "backend"], "default": "static"}, **CATALOG_APP_FIELDS,
        }),
        "catalog_update": ("catalog.update", "Atualiza os metadados ou a origem da próxima versão.", True, {
            "slug": SLUG, "values": {"type": "object", "minProperties": 1, "properties": CATALOG_APP_FIELDS, "additionalProperties": False},
        }),
        "catalog_publish": ("catalog.publish", "Atualiza app/ e miniapp.toml. Na republicação, exige root_path e expected_revision da cópia de trabalho.", True, {
            "slug": SLUG,
            "root_path": {"type": "string", "description": "Pasta absoluta da cópia editada. Obrigatória após a primeira publicação."},
            "expected_revision": {"type": "integer", "minimum": 0, "description": "revision retornada por catalog_copy_source. Obrigatória na republicação."},
        }),
        "catalog_copy_source": ("catalog.copy-source", "Copia o manifesto e app/ para editar no workspace.", True, {
            "slug": SLUG, "target_path": WORKSPACE_PATH,
        }),
        "catalog_copy_data": ("catalog.copy-data", "Pausa o backend e copia data/ para uma pasta nova no workspace.", True, {
            "slug": SLUG, "target_path": WORKSPACE_PATH,
        }),
        "catalog_restore_data": ("catalog.restore-data", "Restaura data/ com backup e rejeita mudanças concorrentes.", True, {
            "slug": SLUG, "source_path": WORKSPACE_PATH,
            "expected_revision": {"type": "string", "minLength": 1, "pattern": r"^[a-f0-9]{64}$",
                                  "description": "data_revision retornada ao copiar o estado ativo de data/."},
        }),
        "catalog_unpublish": ("catalog.unpublish", "Encerra o acesso privado e externo à versão ativa.", True, {"slug": SLUG}),
        "catalog_set_external": ("catalog.set-external", "Habilita ou desabilita o endereço externo da Mini App publicada.", True, {
            "slug": SLUG, "enabled": {"type": "boolean"},
            "expected_release": {"type": "string", "pattern": r"^[a-f0-9]{32}$",
                                 "description": "Versão conferida. A ativação é recusada se a publicação já tiver mudado."},
        }),
    }

    def __init__(self, root):
        self.root = root

    def definitions(self) -> list[dict[str, Any]]:
        definitions: list[dict[str, Any]] = []
        for name, (_action, description, writes, properties) in self._TOOLS.items():
            schema_properties = dict(properties)
            if writes:
                schema_properties["confirm"] = {"type": "boolean", "description": "Obrigatório e deve ser true para alterar estado."}
            required = [key for key, value in properties.items() if value.get("minLength") == 1 or value.get("minProperties") == 1]
            if name == "catalog_set_external":
                required.append("enabled")
            if writes:
                required.append("confirm")
            definitions.append({"name": "mini_apps." + name, "description": description, "input_schema": {"type": "object", "properties": schema_properties, "required": required, "additionalProperties": not name.startswith("catalog_")}})
        return definitions

    def call(self, name: str, arguments: dict[str, Any]) -> Any:
        key = name.removeprefix("mini_apps.")
        definition = self._TOOLS.get(key)
        if definition is None or not name.startswith("mini_apps."):
            raise MiniAppsMcpError("Ferramenta Mini Apps indisponível.", "tool_unavailable")
        action, _description, writes, _properties = definition
        if not isinstance(arguments, dict):
            raise MiniAppsMcpError("Argumentos Mini Apps inválidos.", "invalid_arguments")
        if writes and arguments.get("confirm") is not True:
            raise MiniAppsMcpError("Confirme a operação Mini Apps com confirm=true.", "confirmation_required")
        return MiniAppsMcpService(self.root).invoke(action, dict(arguments))
