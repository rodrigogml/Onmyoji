"""Diagnóstico autenticado da API do contribuinte em Produção Restrita."""

from __future__ import annotations

import http.client
import json
import secrets
import ssl
import tempfile
from contextlib import closing
from pathlib import Path

from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, Encoding, PrivateFormat

from ..artifacts import ArtifactPathError, reject_links
from .certificate import A1Certificate, NfseError


_ADN_HOST = "adn.producaorestrita.nfse.gov.br"
_TIMEOUT_SECONDS = 10
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def _client_context(a1: A1Certificate, root: Path) -> ssl.SSLContext:
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_default_certs(ssl.Purpose.SERVER_AUTH)
        temporary_root = root / "tmp"
        reject_links(temporary_root)
        temporary_root.mkdir(exist_ok=True)
        password = secrets.token_urlsafe(32).encode("ascii")
        with tempfile.TemporaryDirectory(prefix="nfse-tls-", dir=temporary_root) as directory:
            bundle = Path(directory) / "client.pem"
            with bundle.open("xb") as file:
                file.write(a1.certificate.public_bytes(Encoding.PEM))
                for certificate in a1.chain:
                    file.write(certificate.public_bytes(Encoding.PEM))
                # SSLContext exige um caminho. A chave só passa pelo disco em PKCS#8 cifrado.
                file.write(a1.key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, BestAvailableEncryption(password)))
            context.load_cert_chain(bundle, password=password)
        return context
    except (ArtifactPathError, OSError, ValueError):
        raise NfseError("certificate_tls_load", "Não foi possível preparar o certificado para a conexão TLS.") from None


def _diagnose(status: int, raw: bytes) -> dict[str, str]:
    if status in {401, 403}:
        raise NfseError("adn_unauthorized", "O ADN recusou o acesso ao CNPJ do perfil.")
    if status == 429 or 500 <= status < 600:
        raise NfseError("adn_unavailable", "O ADN está indisponível para esta consulta. Tente novamente mais tarde.")

    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        payload = None
    if isinstance(payload, dict):
        codes = set()
        for field in ("Erros", "Alertas"):
            messages = payload.get(field)
            if isinstance(messages, list):
                for item in messages:
                    if isinstance(item, dict) and isinstance(item.get("Codigo"), str):
                        codes.add(item["Codigo"])
        if codes & {"E2210", "E2211", "E2212", "E2213", "E2214"}:
            raise NfseError("adn_certificate", "O ADN rejeitou a validação do certificado de transmissão.")
        if codes & {"E2241", "E2243", "E2245"}:
            raise NfseError("adn_unauthorized", "O ADN recusou o acesso ao CNPJ do perfil.")
        if status == 404 and codes & {"E2220", "E2230"}:
            return {"status": "no_documents"}
        if status == 200 and payload.get("StatusProcessamento") == "DOCUMENTOS_LOCALIZADOS":
            documents = payload.get("LoteDFe")
            if isinstance(documents, list) and documents:
                return {"status": "reachable"}

    raise NfseError("adn_response", "O ADN retornou uma resposta inesperada para o teste de comunicação.")


def test_connection(a1: A1Certificate, root: Path) -> dict[str, str]:
    """Consulta um único NSU com mTLS e retorna somente o estado do diagnóstico.

    Um 404 com o código de ausência de documentos do ADN caracteriza acesso.
    Cada execução usa uma nova sessão TLS e descarta o conteúdo fiscal recebido.
    """
    context = _client_context(a1, root)
    path = f"/contribuintes/DFe/1?lote=false&cnpjConsulta={a1.cnpj}"
    try:
        with closing(http.client.HTTPSConnection(_ADN_HOST, timeout=_TIMEOUT_SECONDS, context=context)) as connection:
            connection.request("GET", path, headers={"Accept": "application/json"})
            with connection.getresponse() as response:
                status = response.status
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except ssl.SSLError:
        raise NfseError("adn_tls", "Falha na conexão TLS com o ADN de Produção Restrita.") from None
    except (OSError, http.client.HTTPException):
        raise NfseError("adn_unavailable", "Não foi possível comunicar com o ADN de Produção Restrita.") from None
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise NfseError("adn_response", "A resposta do ADN excedeu o limite do teste de comunicação.")
    return _diagnose(status, raw)
