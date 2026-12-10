"""Transporte HTTP autenticado do Vintém e montagem de uploads CSV."""
from __future__ import annotations

from http.client import HTTPException
import json
from pathlib import Path
import re
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from ..artifacts import ArtifactPathError, authorized_file
from ..credentials import CredentialError, KeePassCredentialResolver
from .configuration import TOKEN_PATTERN, https_origin, upload_roots
from .errors import VintemError


MAX_RESPONSE = 8 * 1024 * 1024
MAX_JSON_REQUEST = 2 * 1024 * 1024
MAX_CSV_BYTES = 20 * 1024 * 1024


class _RejectRedirects(HTTPRedirectHandler):
    """Mantém cada token restrito à origem configurada no perfil."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def encode_query(values: dict) -> str:
    """Serializa parâmetros com as convenções de listas e filtros do PHP."""
    pairs = []
    for name, value in values.items():
        if isinstance(value, dict):
            for column, item in value.items():
                if not re.fullmatch(r"[A-Za-z0-9_]+", column):
                    raise VintemError("invalid_filter", "Use nomes de coluna válidos nos filtros.")
                key = f"{name}[{column}]"
                if isinstance(item, list):
                    pairs.extend((f"{key}[]", part) for part in item)
                else:
                    pairs.append((key, item))
        elif isinstance(value, list):
            pairs.extend((name, item) for item in value)
        else:
            pairs.append((name, value))
    return urlencode(pairs)


def sanitize_api_data(value):
    """Remove credenciais mesmo quando um servidor as reflete em texto livre."""
    if isinstance(value, dict):
        blocked = {"authorization", "token", "password", "senha", "csrf", "cookie", "set-cookie"}
        return {TOKEN_PATTERN.sub("[redigido]", key): sanitize_api_data(item)
                for key, item in value.items() if key.lower() not in blocked}
    if isinstance(value, list):
        return [sanitize_api_data(item) for item in value]
    if isinstance(value, str):
        return TOKEN_PATTERN.sub("[redigido]", value)
    return value


def _csv_upload(root: Path, profile: dict, fields: dict) -> tuple[bytes, dict[str, str]]:
    roots = upload_roots(root, profile["readable_roots"])
    if not roots:
        raise VintemError("uploads_disabled", "Configure diretórios de importação no perfil Vintém.")
    files = fields["arquivos"]
    deadlines = fields.get("vencimentos", [])
    if deadlines and len(deadlines) != len(files):
        raise VintemError("invalid_upload_dates", "No lote de faturas, informe um vencimento por arquivo ou omita a lista.")
    boundary = uuid4().hex
    content = bytearray()

    def part(name: str, data: bytes, filename: str = "") -> None:
        header = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
        if filename:
            header += f'; filename="{filename}"\r\nContent-Type: text/csv'
        content.extend(header.encode("utf-8") + b"\r\n\r\n")
        content.extend(data)
        content.extend(b"\r\n")

    part("conta_id", str(fields["conta_id"]).encode("ascii"))
    batch = len(files) > 1 or bool(deadlines)
    field_name = "arquivos[]" if batch else "arquivo"
    if batch:
        part("quantidade_arquivos", str(len(files)).encode("ascii"))
    remaining = MAX_CSV_BYTES
    try:
        for value in files:
            path = authorized_file(value, roots, maximum=remaining)
            if path.suffix.lower() != ".csv" or any(char in path.name for char in ('"', '\\', '\r', '\n')):
                raise ArtifactPathError("Envie arquivos com nome válido e extensão CSV.")
            with path.open("rb") as stream:
                data = stream.read(remaining + 1)
            if not data or len(data) > remaining:
                raise ArtifactPathError("Os CSVs precisam ter conteúdo e respeitar o limite total de 20 MiB.")
            part(field_name, data, path.name)
            remaining -= len(data)
    except (OSError, ValueError) as error:
        message = str(error) if isinstance(error, ArtifactPathError) else "Não foi possível ler um dos CSVs autorizados."
        raise VintemError("invalid_csv", message) from None
    for date in deadlines:
        part("vencimentos[]", date.encode("ascii"))
    content.extend(f"--{boundary}--\r\n".encode("ascii"))
    return bytes(content), {"Content-Type": f"multipart/form-data; boundary={boundary}", "X-Vintem-Upload": "1"}


def _json_response(response) -> dict:
    if response.headers.get_content_type() != "application/json":
        raise ValueError
    content = response.read(MAX_RESPONSE + 1)
    if len(content) > MAX_RESPONSE:
        raise ValueError
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError
    return sanitize_api_data(data)


def _http_error(response: HTTPError, writes: bool) -> VintemError:
    status = response.code
    if 300 <= status < 400:
        return VintemError("unexpected_redirect", "O Vintém redirecionou a chamada. Confira a origem HTTPS do perfil.", status=status)
    if status == 401:
        return VintemError("invalid_token", "O Vintém recusou o token. Confira se a credencial KeePass está ativa na instalação selecionada.", status=status)
    if writes and status >= 500:
        return VintemError("outcome_unknown", "O Vintém falhou após receber a escrita. Consulte o estado antes de repetir.", status=status)
    codes = {400: "invalid_request", 403: "forbidden", 404: "not_found", 405: "method_unavailable", 409: "conflict",
             413: "upload_too_large", 415: "unsupported_media", 422: "validation_failed", 429: "rate_limited"}
    try:
        details = _json_response(response) if status in codes else {}
    except (ValueError, OSError, HTTPException):
        details = {}
    message = details.pop("erro", None)
    if not isinstance(message, str) or not message or len(message) > 600 or re.search(r"[\x00-\x1f\x7f]", message):
        message = "O Vintém não concluiu a operação. Confira os dados e o estado do recurso."
    return VintemError(codes.get(status, "api_error"), message, status=status, details=details)


class VintemClient:
    """Resolve o Bearer no KeePass e executa uma única chamada HTTPS autenticada."""

    def __init__(self, root: Path, *, opener=None, resolver=None):
        self.root = root
        self.opener = opener or build_opener(_RejectRedirects())
        self.resolver = resolver or KeePassCredentialResolver(root)

    def request(self, profile: dict, route: str, method: str, *, query: dict | None = None,
                body: dict | None = None, files: dict | None = None, writes: bool = False,
                candidate_token: str | None = None) -> tuple[int, dict]:
        """Envia argumentos já validados. Uma escrita ambígua exige reconciliação."""
        url = f"{https_origin(profile['origin'])}/api/{route}.php"
        if query:
            url += "?" + encode_query(query)
        headers = {"Accept": "application/json"}
        payload = None
        if files is not None:
            payload, upload_headers = _csv_upload(self.root, profile, files)
            headers.update(upload_headers)
        elif body is not None:
            try:
                payload = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except (TypeError, ValueError, UnicodeError, RecursionError):
                raise VintemError("invalid_arguments", "Envie um objeto JSON válido.") from None
            if len(payload) > MAX_JSON_REQUEST:
                raise VintemError("request_too_large", "Reduza o volume de dados da operação.")
            headers["Content-Type"] = "application/json"
        token = candidate_token
        if token is None:
            try:
                entry = (profile["credential_profile"], profile["credential_entry_path"])
                field = profile["credential_field"]
                token = self.resolver.resolve(*entry, field) if field == "password" else self.resolver.read_protected_field(*entry, field)
            except CredentialError:
                raise VintemError("credential_unavailable", "Confira o perfil, a entrada e o campo do token no KeePass.") from None
        if not TOKEN_PATTERN.fullmatch(token):
            raise VintemError("invalid_token_format", "O campo KeePass precisa conter o token Vintém completo.")
        headers["Authorization"] = f"Bearer {token}"
        request = Request(url, data=payload, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=20) as response:
                return response.status, _json_response(response)
        except HTTPError as error:
            with error:
                raise _http_error(error, writes) from None
        except (OSError, ValueError, HTTPException) as error:
            cause = error.reason if isinstance(error, URLError) else error
            if isinstance(cause, ssl.SSLCertVerificationError):
                raise VintemError("tls_error", "O certificado HTTPS da instalação Vintém foi recusado.") from None
            if writes:
                raise VintemError("outcome_unknown", "Não foi possível confirmar a escrita no Vintém. Consulte o estado antes de repetir.") from None
            if isinstance(cause, TimeoutError):
                raise VintemError("timeout", "O tempo de resposta do Vintém foi excedido.") from None
            if isinstance(error, ValueError):
                raise VintemError("invalid_response", "O Vintém retornou uma resposta inválida ou acima do limite. Reduza a consulta se necessário.") from None
            raise VintemError("connection_failed", "Não foi possível acessar a origem HTTPS do Vintém.") from None

    def test_connection(self, profile: dict, *, candidate_token: str | None = None) -> None:
        """Confirma acesso com uma leitura e descarta os dados financeiros retornados."""
        status, data = self.request(profile, "cadastros", "GET", query={"tipo": "categorias"}, candidate_token=candidate_token)
        if status != 200 or not isinstance(data.get("categorias"), list):
            raise VintemError("invalid_response", "A origem não respondeu com o catálogo de categorias esperado do Vintém.")
