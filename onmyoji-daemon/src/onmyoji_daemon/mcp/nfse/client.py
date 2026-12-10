"""Consultas autenticadas à API do contribuinte em Produção."""

from __future__ import annotations

import http.client
import json
import secrets
import ssl
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path

from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, Encoding, PrivateFormat

from ..artifacts import ArtifactPathError, reject_links
from .certificate import A1Certificate, NfseError


_ADN_HOST = "adn.nfse.gov.br"
_TIMEOUT_SECONDS = 10
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_BATCH_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_NSU = (1 << 63) - 1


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
    path = f"/contribuintes/DFe/1?lote=false&cnpjConsulta={a1.cnpj}"
    status, raw = _get(a1, root, path, _MAX_RESPONSE_BYTES)
    return _diagnose(status, raw)


def _get(a1: A1Certificate, root: Path, path: str, maximum: int) -> tuple[int, bytes]:
    context = _client_context(a1, root)
    try:
        with closing(http.client.HTTPSConnection(_ADN_HOST, timeout=_TIMEOUT_SECONDS, context=context)) as connection:
            connection.request("GET", path, headers={"Accept": "application/json"})
            with connection.getresponse() as response:
                status = response.status
                raw = response.read(maximum + 1)
    except ssl.SSLError:
        raise NfseError("adn_tls", "Falha na conexão TLS com o ADN de Produção.") from None
    except (OSError, http.client.HTTPException):
        raise NfseError("adn_unavailable", "Não foi possível comunicar com o ADN de Produção.") from None
    if len(raw) > maximum:
        raise NfseError("adn_response", "A resposta do ADN excedeu o limite da consulta.")
    return status, raw


def _distribution_response(a1: A1Certificate, root: Path, path: str, maximum: int) -> dict | None:
    status, raw = _get(a1, root, path, maximum)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, dict) and data.get("TipoAmbiente") == "HOMOLOGACAO":
        raise NfseError("adn_response", "O ADN retornou um ambiente diferente de Produção.")
    if isinstance(data, dict) and data.get("TipoAmbiente") == "PRODUCAO":
        state = data.get("StatusProcessamento")
        if status == 200 and state == "DOCUMENTOS_LOCALIZADOS":
            return data
        if status == 404 and state == "NENHUM_DOCUMENTO_LOCALIZADO" and not data.get("Erros"):
            return None
    if _diagnose(status, raw)["status"] == "no_documents":
        return None
    raise NfseError("adn_response", "O ADN não confirmou uma resposta de distribuição de Produção.")


def first_nsu(a1: A1Certificate, root: Path, generated_on: date) -> int | None:
    """Obtém o primeiro NSU da data de disponibilização para o titular do A1."""
    data = _distribution_response(a1, root, f"/contribuintes/DFe/PrimeiroNSU/{generated_on.isoformat()}", _MAX_RESPONSE_BYTES)
    if data is None:
        return None
    nsu = data.get("PrimeiroNSU")
    if type(nsu) is not int or not 1 <= nsu <= MAX_NSU:
        raise NfseError("adn_response", "O ADN retornou um primeiro NSU inválido.")
    return nsu


def fetch_batch(a1: A1Certificate, root: Path, after_nsu: int) -> list[dict]:
    """Busca um único lote após o NSU informado, sem guardar o cursor."""
    path = f"/contribuintes/DFe/{after_nsu}?lote=true&cnpjConsulta={a1.cnpj}"
    data = _distribution_response(a1, root, path, _MAX_BATCH_RESPONSE_BYTES)
    if data is None:
        return []
    batch = data.get("LoteDFe")
    if not isinstance(batch, list) or not batch:
        raise NfseError("adn_response", "O ADN retornou um lote inválido.")
    return batch
