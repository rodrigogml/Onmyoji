"""Publica ações Vintém conforme os perfis ativos e suas permissões."""
from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from ..configuration import McpConfiguration, McpConfigurationError
from .catalog import CATALOG, Operation, input_schema, validate
from .client import VintemClient, encode_query, sanitize_api_data
from .errors import VintemError


IDEMPOTENT_ACTIONS = {
    "compromissos.baixar", "compromissos.vincular", "compromissos.desvincular",
    "compromissos.baixar_legado", "compromissos.agendar_legado",
}


def _tool_schema(operation: Operation, profiles: list[str], multiple: bool) -> dict:
    base = input_schema(operation)
    schema = {**base, "properties": dict(base["properties"])}
    required = list(base.get("required", ()))
    schema["properties"]["profile"] = {"type": "string", "enum": profiles, "description": "Perfil Vintém que receberá a operação."}
    if multiple:
        required.append("profile")
    if operation.writes:
        schema["properties"]["confirm"] = {"type": "boolean", "description": "Envie true para executar a alteração autorizada."}
        if operation.preview:
            schema["properties"]["preview"] = {"type": "boolean", "description": "Use true para revisar o alvo e gerar preview_id."}
            schema["properties"]["preview_id"] = {"type": "string", "pattern": "^[a-f0-9]{64}$",
                                                   "description": "Use o identificador devolvido pela prévia dos mesmos argumentos."}
            schema["oneOf"] = [
                {"required": ["preview"], "properties": {"preview": {"const": True}, "confirm": {"const": False}},
                 "not": {"required": ["preview_id"]}},
                {"required": ["confirm", "preview_id"], "properties": {"confirm": {"const": True}, "preview": {"const": False}}},
            ]
        else:
            required.append("confirm")
    if required:
        schema["required"] = required
    return schema


class VintemToolRegistry:
    """Resolve a instalação, valida a ação e envia somente os campos publicados."""

    def __init__(self, configuration: McpConfiguration, *, client: VintemClient | None = None):
        self.configuration = configuration
        self.client = client or VintemClient(configuration.root)

    def definitions(self) -> list[dict]:
        try:
            profiles = self.configuration.enabled_vintem_profiles()
        except (VintemError, McpConfigurationError):
            return []
        if not profiles:
            return []
        result = [{"name": "vintem.list_profiles", "description": "Lista os perfis Vintém ativos, seus contextos e permissões.",
                   "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}]
        for name, operation in sorted(CATALOG.items()):
            allowed = [name for name, profile in sorted(profiles.items()) if not operation.writes or profile["mode"] == "write"]
            if operation.route == "extratos" and operation.writes:
                allowed = [name for name in allowed if profiles[name]["readable_roots"]]
            if allowed:
                description = operation.description
                if operation.preview:
                    description += " Gere a prévia antes de confirmar a escrita."
                result.append({"name": "vintem." + name, "description": description,
                               "input_schema": _tool_schema(operation, allowed, len(profiles) > 1)})
        return result

    def call(self, name: str, arguments: dict) -> dict:
        """Aplica a política do perfil tanto a chamadas diretas quanto via stdio."""
        if not isinstance(arguments, dict):
            raise VintemError("invalid_arguments", "Informe os argumentos como objeto JSON.")
        try:
            profiles = self.configuration.enabled_vintem_profiles()
        except McpConfigurationError:
            raise VintemError("invalid_config", "Não foi possível ler a configuração do MCP Vintém.") from None
        if not profiles:
            raise VintemError("profile_unavailable", "Ative um perfil Vintém na interface web.")
        if name == "vintem.list_profiles":
            if arguments:
                raise VintemError("invalid_arguments", "A listagem de perfis dispensa argumentos.")
            return {"profiles": [{"name": key, **{field: value[field] for field in ("description", "mode", "origin")},
                                  "import_csv": value["mode"] == "write" and bool(value["readable_roots"])}
                                 for key, value in sorted(profiles.items())]}
        operation_name = name.removeprefix("vintem.")
        if not name.startswith("vintem.") or (operation := CATALOG.get(operation_name)) is None:
            raise VintemError("unsupported_operation", "A ação Vintém solicitada não está disponível.")
        selected = arguments.get("profile", next(iter(profiles)) if len(profiles) == 1 else None)
        if not isinstance(selected, str) or selected not in profiles:
            raise VintemError("profile_required", "Escolha um perfil ativo em vintem.list_profiles.")
        profile = profiles[selected]
        if operation.writes and profile["mode"] != "write":
            raise VintemError("read_only_profile", "O perfil selecionado permite somente consultas.")
        if operation.route == "extratos" and operation.writes and not profile["readable_roots"]:
            raise VintemError("uploads_disabled", "Configure diretórios de importação no perfil Vintém.")
        fields = {key: value for key, value in arguments.items() if key != "profile"}
        confirmation = fields.pop("confirm", None) if operation.writes else None
        preview = fields.pop("preview", False) if operation.preview else False
        preview_id = fields.pop("preview_id", None) if operation.preview else None
        validate(operation, fields)
        query = operation.query.copy()
        body = files = None
        if operation.method == "GET":
            query.update(fields)
        elif operation.route == "extratos":
            files = fields
        else:
            body = {"acao": "consultar_grade", "consulta": encode_query(fields)} if operation.grade_post else {**fields, **operation.body}
            validate(operation, body, wire_body=True)
        if operation.route == "fechamentos" and operation.method == "GET" and {"conta_financeira_id", "centro_custo_id"} <= query.keys():
            raise VintemError("invalid_arguments", "Consulte uma conta ou um centro de custo por vez.")
        if operation.preview:
            scope = {"profile": selected, "origin": profile["origin"], "operation": name, "query": query, "body": body}
            try:
                value = json.dumps({"scope": scope, "configuration": profile}, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
            except (ValueError, TypeError, RecursionError):
                raise VintemError("invalid_arguments", "Envie um objeto JSON válido.") from None
            expected = hashlib.sha256(value).hexdigest()
            if preview is True and (confirmation is False or confirmation is None) and preview_id is None:
                return {**sanitize_api_data(scope), "preview_id": expected, "effect": operation.preview, "applied": False}
            if preview is not False or preview_id != expected:
                raise VintemError("preview_required", "Gere uma prévia para este perfil e estes argumentos antes de confirmar.")
        if operation.writes and confirmation is not True:
            raise VintemError("confirmation_required", "Confirme a alteração com confirm=true.")
        operation_key = None
        if operation_name in IDEMPOTENT_ACTIONS:
            operation_key = body.setdefault("chave_operacao", uuid4().hex)
        try:
            status, data = self.client.request(profile, operation.route, operation.method, query=query, body=body, files=files, writes=operation.writes)
        except VintemError as error:
            if operation_key:
                error.details["chave_operacao"] = operation_key
            raise
        response = {"profile": selected, "status": status, "data": data}
        if operation_key:
            response["chave_operacao"] = operation_key
        return response
