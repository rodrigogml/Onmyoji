"""Transporte HTTP autenticado do Vintém e montagem de uploads CSV."""
from __future__ import annotations

from http import HTTPStatus
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import socket
import ssl
import stat
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from ..artifacts import ArtifactPathError, reject_links
from ..credentials import CredentialError, KeePassCredentialResolver
from .configuration import KEEPASS_PASSWORD_FIELD, TOKEN_PATTERN, https_origin
from .errors import VintemError


MAX_RESPONSE = 8 * 1024 * 1024
MAX_ERROR_RESPONSE = 64 * 1024
MAX_JSON_REQUEST = 2 * 1024 * 1024
MAX_CSV_BYTES = 20 * 1024 * 1024
USER_AGENT = "Onmyoji-Vintem-MCP/1.0"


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


def _csv_upload(fields: dict) -> tuple[bytes, dict[str, str]]:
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
            path = Path(value).expanduser()
            if not path.is_absolute():
                raise ArtifactPathError("Informe caminhos absolutos para os arquivos CSV.")
            if path.suffix.lower() != ".csv" or any(char in path.name for char in ('"', '\\', '\r', '\n')):
                raise ArtifactPathError("Envie arquivos com nome válido e extensão CSV.")
            reject_links(path)
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode):
                raise ArtifactPathError("Envie um arquivo CSV regular.")
            if not 0 < before.st_size <= remaining:
                raise ArtifactPathError("Os CSVs precisam ter conteúdo e respeitar o limite total de 20 MiB.")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                    raise ArtifactPathError("O arquivo CSV mudou antes da leitura.")
                data = stream.read(remaining + 1)
            if not data or len(data) > remaining:
                raise ArtifactPathError("Os CSVs precisam ter conteúdo e respeitar o limite total de 20 MiB.")
            part(field_name, data, path.name)
            remaining -= len(data)
    except (OSError, ValueError) as error:
        message = str(error) if isinstance(error, ArtifactPathError) else "Não foi possível ler um dos arquivos CSV informados."
        raise VintemError("invalid_csv", message) from None
    for date in deadlines:
        part("vencimentos[]", date.encode("ascii"))
    content.extend(f"--{boundary}--\r\n".encode("ascii"))
    return bytes(content), {"Content-Type": f"multipart/form-data; boundary={boundary}", "X-Vintem-Upload": "1"}


def _json_response(response, maximum: int = MAX_RESPONSE) -> dict:
    content_type = response.headers.get_content_type()
    if content_type != "application/json" and not content_type.endswith("+json"):
        raise ValueError(f"O servidor retornou {content_type} em vez de JSON.")
    content = response.read(maximum + 1)
    if len(content) > maximum:
        raise ValueError("A resposta excedeu o limite suportado. Reduza a consulta se necessário.")
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        raise ValueError("O servidor retornou JSON inválido.") from None
    if not isinstance(data, dict):
        raise ValueError("O servidor retornou JSON fora do formato esperado.")
    try:
        return sanitize_api_data(data)
    except RecursionError:
        raise ValueError("O servidor retornou JSON com aninhamento excessivo.") from None


def _diagnostic(value: object, *, limit: int = 480) -> str:
    """Limita e redige texto de origem externa antes de enviá-lo ao painel."""
    if not isinstance(value, str):
        return ""
    text = TOKEN_PATTERN.sub("[redigido]", value)
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text).split())[:limit]


def _http_error(response: HTTPError, writes: bool) -> VintemError:
    status = response.code
    if 300 <= status < 400:
        return VintemError("unexpected_redirect", f"HTTP {status} · A origem redirecionou a chamada. Confira o endereço HTTPS do perfil.", status=status)
    codes = {400: "invalid_request", 401: "invalid_token", 403: "forbidden", 404: "not_found", 405: "method_unavailable", 409: "conflict",
             413: "upload_too_large", 415: "unsupported_media", 422: "validation_failed", 429: "rate_limited"}
    try:
        details = _json_response(response, MAX_ERROR_RESPONSE)
    except (ValueError, OSError, HTTPException):
        details = {}

    code = codes.get(status, "api_error")
    summary = f"HTTP {status}"
    message = next((text for field in ("erro", "error", "message", "detail", "title")
                    if (text := _diagnostic(details.pop(field, None)))), "")
    cloudflare_code = details.get("error_code")
    if details.get("cloudflare_error") is True and type(cloudflare_code) is int:
        summary += f" · Cloudflare {cloudflare_code}"
        details = {"cloudflare_code": cloudflare_code}
        if cloudflare_code == 1010:
            code = "client_blocked"
            message = "O Cloudflare recusou a identificação do cliente HTTP."
    cf_ray = response.headers.get("CF-Ray", "")
    if re.fullmatch(r"[a-fA-F0-9]{8,32}(?:-[A-Z]{3})?", cf_ray):
        summary += f" · CF-Ray {cf_ray}"
        details["cf_ray"] = cf_ray

    if not message:
        try:
            reason = HTTPStatus(status).phrase
        except ValueError:
            reason = "Erro do servidor"
        content_type = _diagnostic(response.headers.get_content_type(), limit=100)
        message = f"{reason}. A origem respondeu com {content_type} sem uma mensagem de erro da API."
    if status == 401:
        message += " Confira o token salvo no campo Password da entrada KeePass."
    if writes and status >= 500:
        code = "outcome_unknown"
        message += " O resultado da escrita é incerto. Consulte o estado antes de repetir."
    return VintemError(code, f"{summary} · {message}", status=status, details=details)


class VintemClient:
    """Resolve o Bearer no KeePass e executa uma única chamada HTTPS autenticada."""

    def __init__(self, root: Path, *, opener=None, resolver=None):
        self.opener = opener or build_opener(_RejectRedirects())
        self.resolver = resolver or KeePassCredentialResolver(root)

    def request(self, profile: dict, route: str, method: str, *, query: dict | None = None,
                body: dict | None = None, files: dict | None = None, writes: bool = False,
                candidate_token: str | None = None) -> tuple[int, dict]:
        """Envia argumentos já validados. Uma escrita ambígua exige reconciliação."""
        url = f"{https_origin(profile['origin'])}/api/{route}.php"
        if query:
            url += "?" + encode_query(query)
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        payload = None
        if files is not None:
            payload, upload_headers = _csv_upload(files)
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
                token = self.resolver.resolve(*entry, KEEPASS_PASSWORD_FIELD, diagnose_missing_entry=True)
            except CredentialError as error:
                reason = _diagnostic(str(error))
                raise VintemError("credential_unavailable", f"KeePass ({error.code}) · {reason}", details={"credential_error": error.code}) from None
        if not TOKEN_PATTERN.fullmatch(token):
            raise VintemError("invalid_token_format", "O campo Password da entrada KeePass precisa conter o token Vintém completo.")
        headers["Authorization"] = f"Bearer {token}"
        request = Request(url, data=payload, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=20) as response:
                try:
                    return response.status, _json_response(response)
                except ValueError as error:
                    message = f"HTTP {response.status} · {_diagnostic(str(error))}"
                    if writes:
                        raise VintemError("outcome_unknown", message + " Consulte o estado antes de repetir a escrita.", status=response.status) from None
                    raise VintemError("invalid_response", message, status=response.status) from None
        except HTTPError as error:
            with error:
                raise _http_error(error, writes) from None
        except (OSError, HTTPException) as error:
            cause = error.reason if isinstance(error, URLError) else error
            reason = _diagnostic(str(cause))
            detail = f" Detalhe · {reason}" if reason else ""
            if isinstance(cause, ssl.SSLCertVerificationError):
                raise VintemError("tls_error", "Não foi possível validar o certificado HTTPS do Vintém." + detail) from None
            if writes:
                raise VintemError("outcome_unknown", "Não foi possível confirmar a escrita no Vintém. Consulte o estado antes de repetir." + detail) from None
            if isinstance(cause, TimeoutError):
                raise VintemError("timeout", "O tempo de resposta do Vintém foi excedido." + detail) from None
            if isinstance(cause, socket.gaierror):
                raise VintemError("dns_error", "O nome da origem do Vintém não foi resolvido pelo DNS." + detail) from None
            raise VintemError("connection_failed", "Não foi possível conectar à origem HTTPS do Vintém." + detail) from None

    def test_connection(self, profile: dict, *, candidate_token: str | None = None) -> None:
        """Confirma acesso com uma leitura e descarta os dados financeiros retornados."""
        status, data = self.request(profile, "cadastros", "GET", query={"tipo": "categorias"}, candidate_token=candidate_token)
        if status != 200 or not isinstance(data.get("categorias"), list):
            raise VintemError("invalid_response", f"HTTP {status} · A origem não respondeu com o catálogo de categorias esperado do Vintém.", status=status)
