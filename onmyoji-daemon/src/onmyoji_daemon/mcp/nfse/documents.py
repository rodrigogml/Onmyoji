"""Grava XMLs do ADN no Work e renderiza o DANFSe localmente."""

from __future__ import annotations

import base64
import binascii
import gzip
import io
from pathlib import Path
import re
from uuid import uuid4
from xml.etree import ElementTree
import zlib

from ..artifacts import authorized_file, default_output, workspace
from .certificate import NfseError
from .client import MAX_NSU


_MAX_XML_BYTES = 4 * 1024 * 1024
_MAX_BATCH_XML_BYTES = 64 * 1024 * 1024
_NAMESPACE = "{http://www.sped.fazenda.gov.br/nfse}"
_KEY = re.compile(r"[A-Z0-9]{50}")


def _xml_text(raw: bytes) -> str:
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeError:
        raise NfseError("invalid_xml", "O XML deve estar codificado em UTF-8.") from None
    if "<!DOCTYPE" in content or "<!ENTITY" in content:
        raise NfseError("invalid_xml", "Use um XML fiscal sem declarações de entidades.")
    return content


def _xml_bytes(encoded: object) -> bytes:
    if not isinstance(encoded, str):
        raise NfseError("adn_response", "O ADN não informou o XML de um documento do lote.")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(encoded, validate=True))) as stream:
            raw = stream.read(_MAX_XML_BYTES + 1)
    except (binascii.Error, ValueError, OSError, EOFError, zlib.error):
        raise NfseError("adn_response", "O ADN retornou um documento XML compactado inválido.") from None
    if len(raw) > _MAX_XML_BYTES:
        raise NfseError("adn_response", "Um XML do ADN excedeu o limite de tamanho.")
    try:
        ElementTree.fromstring(_xml_text(raw))
    except (ElementTree.ParseError, NfseError):
        raise NfseError("adn_response", "O ADN retornou um documento que não é um XML fiscal legível.") from None
    return raw


def save_batch(root: Path, batch: list[dict], after_nsu: int) -> dict:
    """Valida a ordem exclusiva dos NSUs e grava cada XML sem alterar seus bytes."""
    documents = []
    previous = after_nsu
    total = 0
    for item in batch:
        if not isinstance(item, dict):
            raise NfseError("adn_response", "O ADN incluiu um item inválido no lote.")
        nsu = item.get("NSU")
        if type(nsu) is not int or not previous < nsu <= MAX_NSU:
            raise NfseError("adn_response", "O ADN retornou NSUs fora da ordem esperada.")
        raw = _xml_bytes(item.get("ArquivoXml"))
        total += len(raw)
        if total > _MAX_BATCH_XML_BYTES:
            raise NfseError("adn_response", "Os XMLs do lote excederam o limite total de tamanho.")
        metadata = {"nsu": nsu}
        for field, source in (("chave_acesso", "ChaveAcesso"), ("tipo", "TipoDocumento"),
                              ("tipo_evento", "TipoEvento"), ("data_geracao_nsu", "DataHoraGeracao")):
            value = item.get(source)
            if isinstance(value, str) and len(value) <= 64:
                metadata[field] = value
        documents.append((metadata, raw))
        previous = nsu

    if not documents:
        return {"status": "sem_documentos", "ultimo_nsu": after_nsu, "documentos": []}

    directory = default_output(root, "nfse", uuid4().hex)
    created = []
    allocated = False
    try:
        directory.mkdir(parents=True)
        allocated = True
        for document, raw in documents:
            path = directory / f"nsu-{document['nsu']}.xml"
            with path.open("xb") as file:
                created.append(path)
                file.write(raw)
            document["xml"] = str(path)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        if allocated:
            directory.rmdir()
        raise NfseError("workspace_write_failed", "Não foi possível gravar os XMLs no Work.") from None
    return {"status": "documentos_localizados", "ultimo_nsu": previous,
            "documentos": [document for document, _ in documents]}


def render_danfse(root: Path, source: str) -> dict:
    """Converte uma NFS-e do Work em PDF usando o leiaute nacional."""
    path = authorized_file(source, [str(workspace(root))], _MAX_XML_BYTES)
    if path.suffix.lower() != ".xml":
        raise NfseError("invalid_xml", "Selecione um arquivo XML da NFS-e.")
    with path.open("rb") as file:
        raw = file.read(_MAX_XML_BYTES + 1)
    if len(raw) > _MAX_XML_BYTES:
        raise NfseError("invalid_xml", "O XML excedeu o limite de tamanho.")
    xml = _xml_text(raw)
    try:
        invoice = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        raise NfseError("invalid_xml", "O XML da NFS-e é inválido.") from None
    info = invoice.find(f"{_NAMESPACE}infNFSe")
    identifier = info.get("Id", "") if info is not None else ""
    if invoice.tag != f"{_NAMESPACE}NFSe" or not identifier.startswith("NFS") or not _KEY.fullmatch(identifier[3:]):
        raise NfseError("invalid_xml", "O DANFSe requer o XML da nota no leiaute nacional.")
    key = identifier[3:]
    try:
        from brazilfiscalreport.danfse import Danfse
    except ImportError:
        raise NfseError("danfse_unavailable", "O gerador local do DANFSe não está instalado.") from None
    try:
        pdf = Danfse(xml=xml).output()
    except Exception:
        raise NfseError("danfse_render_failed", "O gerador não conseguiu renderizar o DANFSe deste XML.") from None

    destination = default_output(root, "nfse", f"danfse-{key}-{uuid4().hex}.pdf")
    destination.parent.mkdir(parents=True, exist_ok=True)
    output = destination.open("xb")
    try:
        with output:
            output.write(pdf)
    except OSError:
        destination.unlink(missing_ok=True)
        raise
    return {"chave_acesso": key, "xml": str(path), "pdf": str(destination)}
