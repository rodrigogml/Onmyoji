"""Exercita a coleta sob demanda do ADN e a entrega local dos XMLs."""

from base64 import b64encode
import gzip
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onmyoji_daemon.mcp.nfse import client
from onmyoji_daemon.mcp.nfse.certificate import NfseError
from onmyoji_daemon.mcp.nfse.tools import NfseToolRegistry


@pytest.fixture
def registry(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    config = tmp_path / "configs" / "onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(f"[codex]\nproject_directory = {json.dumps(str(work))}\n", encoding="utf-8")
    certificate = SimpleNamespace(cnpj="12345678000195")
    vault = Mock()
    vault.certificate.return_value = certificate
    monkeypatch.setattr("onmyoji_daemon.mcp.nfse.tools.NfseVault", lambda _root: vault)
    return NfseToolRegistry(tmp_path), work, vault


def _response(status, **fields):
    return status, json.dumps({"TipoAmbiente": "PRODUCAO", **fields}).encode()


def test_first_nsu_and_exclusive_batches_preserve_xml_and_return_an_explicit_cursor(registry, monkeypatch):
    tools, work, vault = registry
    invoice = '<?xml version="1.0"?><NFSe>Serviço de teste</NFSe>'.encode()
    event = b"<evento>Teste</evento>"
    batch = [{"NSU": nsu, "TipoDocumento": kind, "ArquivoXml": b64encode(gzip.compress(xml)).decode()}
             for nsu, kind, xml in ((20, "NFSE", invoice), (22, "EVENTO", event))]
    request = Mock(side_effect=[
        _response(200, StatusProcessamento="DOCUMENTOS_LOCALIZADOS", PrimeiroNSU=20),
        _response(200, StatusProcessamento="DOCUMENTOS_LOCALIZADOS", LoteDFe=batch),
        _response(404, StatusProcessamento="NENHUM_DOCUMENTO_LOCALIZADO"),
    ])
    monkeypatch.setattr(client, "_get", request)

    first = tools.call("nfse.primeiro_nsu", {"data": "2026-12-01"})
    assert first == {"status": "documentos_localizados", "data": "2026-12-01", "primeiro_nsu": 20, "apos_nsu": 19}
    result = tools.call("nfse.baixar_lote", {"apos_nsu": first["apos_nsu"]})
    assert result["ultimo_nsu"] == 22
    note, occurrence = result["documentos"]
    assert note["tipo"] == "NFSE" and Path(note["xml"]).read_bytes() == invoice
    assert occurrence["tipo"] == "EVENTO" and Path(occurrence["xml"]).read_bytes() == event
    assert all(Path(document["xml"]).is_relative_to(work) for document in result["documentos"])
    assert tools.call("nfse.baixar_lote", {"apos_nsu": result["ultimo_nsu"]}) == {
        "status": "sem_documentos", "ultimo_nsu": 22, "documentos": [],
    }
    assert [call.args[2] for call in request.call_args_list] == [
        "/contribuintes/DFe/PrimeiroNSU/2026-12-01",
        "/contribuintes/DFe/19?lote=true&cnpjConsulta=12345678000195",
        "/contribuintes/DFe/22?lote=true&cnpjConsulta=12345678000195",
    ]
    vault.certificate.assert_called_with("default", "default")
    assert {path.suffix for path in work.rglob("*") if path.is_file()} == {".xml"}


@pytest.mark.parametrize(("status", "payload", "code"), [
    (200, {"TipoAmbiente": "HOMOLOGACAO", "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS", "PrimeiroNSU": 1}, "adn_response"),
    (404, {"TipoAmbiente": "PRODUCAO", "Erros": [{"Codigo": "E2241"}]}, "adn_unauthorized"),
    (200, {"TipoAmbiente": "PRODUCAO", "StatusProcessamento": "DOCUMENTOS_LOCALIZADOS", "PrimeiroNSU": True}, "adn_response"),
])
def test_first_nsu_refuses_an_unconfirmed_result(registry, monkeypatch, status, payload, code):
    tools, _work, _vault = registry
    monkeypatch.setattr(client, "_get", lambda *_args: (status, json.dumps(payload).encode()))
    with pytest.raises(NfseError) as refused:
        tools.call("nfse.primeiro_nsu", {"data": "2026-12-01"})
    assert refused.value.code == code


def test_danfse_accepts_only_original_invoice_xml_from_the_work(registry, tmp_path):
    tools, work, _vault = registry
    outside = tmp_path / "fora.xml"
    outside.write_bytes(b"<NFSe/>")
    with pytest.raises(NfseError) as refused:
        tools.call("nfse.gerar_danfse", {"xml": str(outside)})
    assert refused.value.code == "workspace_path"
    event = work / "evento.xml"
    event.write_bytes(b"<evento/>")
    with pytest.raises(NfseError) as refused:
        tools.call("nfse.gerar_danfse", {"xml": str(event)})
    assert refused.value.code == "invalid_xml"
