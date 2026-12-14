"""Operações DNS no escopo publicado pelo catálogo Cloudflare."""
from __future__ import annotations

from contextlib import nullcontext
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from ...mcp.credentials import KeePassCredentialResolver
from ..exception import TunnelError
from .catalog import CF_ID, CloudflareManagementCatalog, alias
from .remote import ManagementCloudflareClient, zone_api_token


DNS_OPERATIONS = {
    "get_zone": ("GET", "", "Consulta uma zona publicada."),
    "list_dns_records": ("GET", "/dns_records", "Lista registros DNS."),
    "get_dns_record": ("GET", "/dns_records/{record_id}", "Consulta um registro DNS."),
    "create_dns_record": ("POST", "/dns_records", "Cria um registro DNS."),
    "update_dns_record": ("PATCH", "/dns_records/{record_id}", "Atualiza parcialmente um registro DNS."),
    "replace_dns_record": ("PUT", "/dns_records/{record_id}", "Substitui integralmente um registro DNS."),
    "delete_dns_record": ("DELETE", "/dns_records/{record_id}", "Remove um registro DNS."),
    "export_dns_records": ("GET", "/dns_records/export", "Exporta os registros DNS em formato BIND."),
    "import_dns_records": ("POST", "/dns_records/import", "Importa registros DNS em formato BIND."),
    "get_dns_usage": ("GET", "/dns_records/usage", "Consulta o uso de registros DNS."),
}


def _name(value: Any) -> str:
    return value.strip().rstrip(".").casefold() if isinstance(value, str) else ""


def _protect_managed_dns(state, zone, operation, record_id, path, body, client) -> None:
    managed = [
        entry for group in ("tunnels", "routes") for entry in state[group].values()
        if entry.get("zone") == zone["alias"] and entry.get("hostname")
    ]
    names = {_name(entry["hostname"]) for entry in managed}
    ids = {str(entry["dns_record_id"]).casefold() for entry in managed if entry.get("dns_record_id")}
    if not names and not ids:
        return
    if operation == "import_dns_records":
        raise TunnelError("managed_dns_import", "A importação BIND não pode validar as reservas DNS desta zona.")
    proposed = _name(body.get("name")) if isinstance(body, dict) else ""
    domain = _name(zone["domain"])
    expanded = domain if proposed == "@" else f"{proposed}.{domain}"
    protected = TunnelError("managed_dns_record", "Altere o DNS reservado na configuração do túnel em Túneis.")
    if names.intersection({proposed, expanded}) or record_id in ids:
        raise protected
    if record_id:
        current = client._call("GET", path)
        if not isinstance(current, dict) or not (current_name := _name(current.get("name"))):
            raise TunnelError("managed_dns_unverifiable", "A Cloudflare não confirmou o nome do registro DNS.")
        if current_name in names:
            raise protected


def _bind_form(body: dict[str, Any]) -> tuple[bytes, str]:
    data, proxied = body.get("file"), body.get("proxied", False)
    if (set(body) - {"file", "proxied"} or not isinstance(data, str) or not data.strip() or type(proxied) is not bool):
        raise TunnelError("invalid_bind", "Informe o conteúdo BIND em body.file e, opcionalmente, body.proxied como booleano.")
    try:
        content = data.encode("utf-8")
    except UnicodeEncodeError:
        raise TunnelError("invalid_bind", "O conteúdo BIND deve ser um texto UTF-8 válido.") from None
    if len(content) > 32 * 1024 * 1024:
        raise TunnelError("invalid_bind", "O arquivo de zona BIND excede 32 MiB.")
    boundary = uuid4().hex
    prefix = f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="zone.txt"\r\nContent-Type: text/plain\r\n\r\n'
    suffix = (f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="proxied"\r\n\r\n'
              f'{str(proxied).lower()}\r\n--{boundary}--\r\n')
    return prefix.encode("ascii") + content + suffix.encode("ascii"), f"multipart/form-data; boundary={boundary}"


def invoke_dns(catalog: CloudflareManagementCatalog, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Valida o escopo e compartilha a credencial e o bloqueio de escrita com os túneis."""
    method, route, _description = DNS_OPERATIONS[operation]
    writes = method != "GET"
    if writes and arguments.get("confirm") is not True:
        raise TunnelError("confirmation_required", "Confirme a alteração de DNS com confirm=true.")
    zone_key = alias(arguments, "zone")
    record_id = arguments.get("record_id", "")
    if "{record_id}" in route and (not isinstance(record_id, str) or not CF_ID.fullmatch(record_id)):
        raise TunnelError("invalid_identifier", "Informe um identificador de registro DNS de 32 caracteres hexadecimais.")
    body = arguments.get("body")
    if method in {"POST", "PATCH", "PUT"} and not isinstance(body, dict):
        raise TunnelError("invalid_arguments", "Informe um objeto JSON em body.")
    query = arguments.get("query", {})
    if not isinstance(query, dict):
        raise TunnelError("invalid_arguments", "Informe um objeto JSON em query.")
    form = _bind_form(body) if operation == "import_dns_records" else None
    query_string = urlencode(query, doseq=True)

    with catalog.transaction() if writes else nullcontext(catalog.read()) as state:
        accounts, zones = catalog.mcp_scope(state)
        zone = zones.get(zone_key)
        if zone is None:
            raise TunnelError("mcp_resource_unavailable", "A zona não está disponível para o MCP.")
        zone_id = zone["zone_id"]
        if not CF_ID.fullmatch(zone_id):
            raise TunnelError("invalid_zone_id", "O Zone ID cadastrado é inválido.")
        path = f"/zones/{zone_id}" + route.format(record_id=record_id)
        token, _, _ = zone_api_token(catalog.root, KeePassCredentialResolver(catalog.root), zone, accounts[zone["account"]])
        client = ManagementCloudflareClient(token)
        if writes:
            _protect_managed_dns(state, zone, operation, record_id, path, body, client)
        if query_string:
            path += "?" + query_string
        if form is not None:
            payload, content_type = form
            result = client._request(method, path, payload, content_type=content_type)
        elif operation == "export_dns_records":
            result = client._request(method, path, None, plain_text=True)
        else:
            result = client._call(method, path, body)
    return {"data": result}
