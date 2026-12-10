"""Exercita seleção de conta, contrato financeiro e autenticação do MCP Vintém."""
from __future__ import annotations

import asyncio
from email.message import Message
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from jsonschema import Draft202012Validator
import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from onmyoji_daemon.mcp.vintem.catalog import CATALOG, contract, input_schema
from onmyoji_daemon.mcp.vintem.client import VintemClient
from onmyoji_daemon.mcp.vintem.configuration import revision
from onmyoji_daemon.mcp.vintem.errors import VintemError
from onmyoji_daemon.mcp.vintem.tools import VintemToolRegistry
from onmyoji_daemon.mcp.vintem.web import dispatch


def profile(name, *, mode="read", enabled=False):
    return {"description": name.title(), "origin": f"https://{name}.example.test", "mode": mode, "credential_profile": "vault",
            "credential_entry_path": f"Vintem/{name}", "enabled": enabled}


def config_for(root, **profiles):
    config = McpConfiguration(root)
    config.credentials_path.parent.mkdir(parents=True)
    config.credentials_path.write_text('[profiles.vault]\nvault="interno"\n', encoding="utf-8")
    config.save_vintem({**config.vintem(), "profiles": profiles}, expected_revision=revision(config.vintem()))
    return config


class VintemFixture:
    def __init__(self):
        self.calls = []

    def request(self, account, route, method, **kwargs):
        self.calls.append((account["origin"], route, method, kwargs))
        return (201 if method == "POST" else 200), {"linhas": [], "total": 0}


def test_catalog_covers_bearer_operations_with_valid_tool_schemas():
    published = {(route, method) for route, methods in contract()["routes"].items() for method in methods}
    assert len(published) == 22
    assert published == {(operation.route, operation.method) for operation in CATALOG.values()}
    for operation in CATALOG.values():
        Draft202012Validator.check_schema(input_schema(operation))


def test_profile_permissions_grade_query_and_preview_are_enforced(tmp_path):
    config = config_for(tmp_path, familiar=profile("familiar", enabled=True),
                        empresa=profile("empresa", mode="write", enabled=True), desativado=profile("desativado"))
    client = VintemFixture()
    tools = VintemToolRegistry(config, client=client)
    definitions = {tool["name"]: tool["input_schema"] for tool in tools.definitions()}
    assert definitions["vintem.lancamentos.criar"]["properties"]["profile"]["enum"] == ["empresa"]
    assert definitions["vintem.extratos.importar"]["properties"]["profile"]["enum"] == ["empresa"]
    profiles = tools.call("vintem.list_profiles", {})["profiles"]
    assert [(p["name"], p["import_csv"]) for p in profiles] == [("empresa", True), ("familiar", False)]
    with pytest.raises(VintemError, match="Escolha um perfil"):
        tools.call("vintem.cadastros.listar_categorias", {})
    with pytest.raises(VintemError) as denied:
        tools.call("vintem.lancamentos.criar", {"profile": "familiar", "confirm": True})
    assert denied.value.code == "read_only_profile" and client.calls == []

    result = tools.call("vintem.lancamentos.consultar_grade_por_post", {
        "profile": "familiar", "tamanho": 25, "ordem[]": ["id:asc"], "f": {"id": "51", "centro": ["1", "2"]},
    })
    assert result["status"] == 201
    origin, route, method, request = client.calls[-1]
    assert (origin, route, method, request["writes"]) == ("https://familiar.example.test", "lancamentos", "POST", False)
    assert request["body"]["acao"] == "consultar_grade"
    assert parse_qs(request["body"]["consulta"]) == {"tamanho": ["25"], "ordem[]": ["id:asc"], "f[id]": ["51"], "f[centro][]": ["1", "2"]}

    arguments = {"profile": "empresa", "id": 42, "movimento_id": None}
    preview = tools.call("vintem.lancamentos.excluir", {**arguments, "preview": True})
    assert preview["applied"] is False and len(client.calls) == 1
    with pytest.raises(VintemError) as changed:
        tools.call("vintem.lancamentos.excluir", {**arguments, "id": 43, "confirm": True, "preview_id": preview["preview_id"]})
    assert changed.value.code == "preview_required" and len(client.calls) == 1
    tools.call("vintem.lancamentos.excluir", {**arguments, "confirm": True, "preview_id": preview["preview_id"]})
    assert client.calls[-1] == ("https://empresa.example.test", "lancamentos", "DELETE",
                                {"query": {}, "body": {"id": 42, "movimento_id": None}, "files": None, "writes": True})

    upload = {"conta_id": 7, "arquivos": [str(tmp_path / "extrato.csv")]}
    with pytest.raises(VintemError) as error:
        tools.call("vintem.extratos.importar", {**upload, "profile": "familiar", "confirm": True})
    assert error.value.code == "read_only_profile"
    with pytest.raises(VintemError) as error:
        tools.call("vintem.extratos.importar", {**upload, "profile": "empresa"})
    assert error.value.code == "confirmation_required" and len(client.calls) == 2
    tools.call("vintem.extratos.importar", {**upload, "profile": "empresa", "confirm": True})
    assert client.calls[-1] == ("https://empresa.example.test", "extratos", "POST",
                                {"query": {}, "body": None, "files": upload, "writes": True})


def test_commitment_idempotency_key_survives_ambiguous_write(tmp_path, monkeypatch):
    config = config_for(tmp_path, empresa=profile("empresa", mode="write", enabled=True))
    client = VintemFixture()
    tools = VintemToolRegistry(config, client=client)
    calls = []

    def timeout(*args, **kwargs):
        calls.append(kwargs["body"])
        raise VintemError("outcome_unknown", "Resposta indisponível.")

    monkeypatch.setattr(client, "request", timeout)
    arguments = {"confirm": True, "id": 21, "versao": 1, "data_pagamento": "2026-12-09", "valor": "85.00"}
    with pytest.raises(VintemError) as error:
        tools.call("vintem.compromissos.baixar", arguments)
    key = error.value.details["chave_operacao"]
    with pytest.raises(VintemError):
        tools.call("vintem.compromissos.baixar", {**arguments, "chave_operacao": key})
    assert calls == [{**calls[0], "chave_operacao": key}] * 2


class JSONResponse(BytesIO):
    def __init__(self, payload, status=200):
        super().__init__(json.dumps(payload).encode("utf-8"))
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = "application/json"


def test_client_uploads_explicit_csv_without_a_configured_directory(tmp_path):
    root = tmp_path / "instance"
    csv = tmp_path / "Fatura2026-12-15.csv"
    csv_data = b"Data;Valor\n01/11/2026;42.00\n"
    csv.write_bytes(csv_data)
    token = "vintem_" + "a" * 32 + "_" + "b" * 64
    calls = []

    class Resolver:
        def resolve(self, vault, entry, field, *, diagnose_missing_entry=True):
            assert (vault, entry, field) == ("vault", "Vintem/empresa", "password")
            return token

    class Opener:
        def open(self, request, *, timeout):
            calls.append(request)
            assert timeout == 20
            return JSONResponse({"importacao": {"arquivos": [{"novo_arquivo": False}]}, "token": token, "observacao": f"Bearer {token}"})

    client = VintemClient(root, opener=Opener(), resolver=Resolver())
    account = profile("empresa", mode="write")
    status, data = client.request(account, "extratos", "POST", files={"conta_id": 7, "arquivos": [str(csv)], "vencimentos": ["2026-12-20"]}, writes=True)
    request = calls[0]
    assert status == 200 and data == {"importacao": {"arquivos": [{"novo_arquivo": False}]}, "observacao": "Bearer [redigido]"}
    assert urlsplit(request.full_url).netloc == "empresa.example.test"
    assert request.get_header("Authorization") == f"Bearer {token}"
    assert request.get_header("X-vintem-upload") == "1"
    assert b'name="arquivos[]"; filename="Fatura2026-12-15.csv"' in request.data
    assert b'name="quantidade_arquivos"\r\n\r\n1' in request.data
    assert b'name="vencimentos[]"\r\n\r\n2026-12-20' in request.data
    assert csv_data in request.data

    directory = tmp_path / "diretorio.csv"
    directory.mkdir()
    with pytest.raises(VintemError, match="arquivo CSV regular") as error:
        client.request(account, "extratos", "POST", files={"conta_id": 7, "arquivos": [str(directory)]}, writes=True)
    assert error.value.code == "invalid_csv" and len(calls) == 1


@pytest.mark.parametrize("status,code", [(302, "unexpected_redirect"), (401, "invalid_token"), (409, "conflict"), (500, "outcome_unknown")])
def test_client_maps_http_errors(status, code, tmp_path):
    token = "vintem_" + "a" * 32 + "_" + "b" * 64

    class Opener:
        def open(self, request, *, timeout):
            response = JSONResponse({"erro": "Falha", "ids_pendentes": [9], "token": token})
            raise HTTPError(request.full_url, status, "Error", response.headers, response)

    client = VintemClient(tmp_path, opener=Opener())
    with pytest.raises(VintemError) as error:
        client.request(profile("empresa"), "fechamentos", "POST", body={"data_fechamento": "2026-12-09"},
                       writes=True, candidate_token=token)
    assert error.value.code == code and error.value.status == status
    assert f"HTTP {status}" in str(error.value)
    assert token not in json.dumps(error.value.as_dict())
    if status == 409:
        assert error.value.details == {"ids_pendentes": [9]}


def test_connection_identifies_the_application_and_reports_cloudflare_block(tmp_path):
    token = "vintem_" + "a" * 32 + "_" + "b" * 64

    class Opener:
        def open(self, request, *, timeout):
            assert request.get_header("User-agent") == "Onmyoji-Vintem-MCP/1.0"
            assert request.get_header("Authorization") == f"Bearer {token}"
            response = JSONResponse({"cloudflare_error": True, "error_code": 1010, "title": "Access denied", "detail": token})
            response.headers["CF-Ray"] = "a67d22a84af9a195-GRU"
            raise HTTPError(request.full_url, 403, "Forbidden", response.headers, response)

    client = VintemClient(tmp_path, opener=Opener())
    with pytest.raises(VintemError, match="HTTP 403 · Cloudflare 1010 · CF-Ray a67d22a84af9a195-GRU") as caught:
        client.test_connection(profile("empresa"), candidate_token=token)
    assert caught.value.code == "client_blocked"
    assert caught.value.details == {"cloudflare_code": 1010, "cf_ray": "a67d22a84af9a195-GRU"}
    assert token not in json.dumps(caught.value.as_dict())


def test_connection_reports_unexpected_content_type(tmp_path):
    class Opener:
        def open(self, request, *, timeout):
            response = JSONResponse({})
            response.headers.replace_header("Content-Type", "text/html; charset=utf-8")
            return response

    client = VintemClient(tmp_path, opener=Opener())
    token = "vintem_" + "a" * 32 + "_" + "b" * 64
    with pytest.raises(VintemError, match="HTTP 200.*text/html") as caught:
        client.test_connection(profile("empresa"), candidate_token=token)
    assert caught.value.code == "invalid_response"


def test_legacy_profile_discards_obsolete_token_field_and_csv_directories(tmp_path):
    config = config_for(tmp_path, empresa=profile("empresa", mode="write", enabled=True))
    with config.vintem_path.open("a", encoding="utf-8") as legacy:
        legacy.write('credential_field = "TokenAntigo"\nreadable_roots = ["/work/antigo"]\n')

    document = config.vintem()
    assert document["profiles"] == {"empresa": profile("empresa", mode="write", enabled=True)}
    config.save_vintem(document, expected_revision=revision(document))
    content = config.vintem_path.read_text(encoding="utf-8")
    assert "credential_field" not in content and "readable_roots" not in content


def test_setup_activation_checks_each_saved_account_and_preserves_failed_edit(tmp_path):
    config = config_for(tmp_path, empresa=profile("empresa", mode="write"), familiar=profile("familiar"))
    calls = []

    class Client:
        def test_connection(self, candidate):
            calls.append(candidate["origin"])
            if candidate["origin"] == "https://errado.example.test":
                raise VintemError("invalid_token", "Token recusado.")

    client = Client()
    initial = revision(config.vintem())
    dispatch(config, "enable", {"name": "empresa", "revision": initial}, client=client)
    with pytest.raises(VintemError) as stale:
        dispatch(config, "enable", {"name": "familiar", "revision": initial}, client=client)
    assert stale.value.code == "stale_revision"
    form = {key: value for key, value in profile("empresa", mode="write").items() if isinstance(value, str)}
    form.update(name="empresa", revision=revision(config.vintem()), origin="https://errado.example.test")
    with pytest.raises(VintemError) as failure:
        dispatch(config, "edit", form, client=client)
    assert failure.value.code == "invalid_token"
    assert config.vintem()["profiles"]["empresa"]["origin"] == "https://empresa.example.test"
    dispatch(config, "enable", {"name": "familiar", "revision": revision(config.vintem())}, client=client)
    assert set(config.enabled_vintem_profiles()) == {"empresa", "familiar"}
    assert calls == ["https://empresa.example.test", "https://errado.example.test", "https://familiar.example.test"]


def test_active_profile_validates_candidate_before_replacing_token(tmp_path):
    config = config_for(tmp_path, empresa=profile("empresa", mode="write", enabled=True))
    original = "vintem_" + "a" * 32 + "_" + "b" * 64
    replacement = "vintem_" + "c" * 32 + "_" + "d" * 64
    writes = []

    class Vault:
        def inspect_managed_field(self, *_reference):
            return True, original, "vault-revision"

        def save_managed_field(self, *args, expected_revision):
            writes.append((args, expected_revision))

    class Client:
        def __init__(self, accepts):
            self.accepts = accepts

        def test_connection(self, account, *, candidate_token):
            assert account["origin"] == "https://empresa.example.test" and candidate_token == replacement
            if not self.accepts:
                raise VintemError("invalid_token", "Token recusado.")

    vault = Vault()
    form = {"name": "empresa", "revision": revision(config.vintem())}
    inspected = dispatch(config, "token_check", form, resolver=vault)["token_editor"]
    assert inspected["state"] == "saved_token" and original not in json.dumps(inspected)
    form.update(token=replacement, token_ticket=inspected["ticket"], replace_token="1")
    with pytest.raises(VintemError, match="Token recusado"):
        dispatch(config, "token_save", form, resolver=vault, client=Client(accepts=False))
    assert writes == []
    dispatch(config, "token_save", form, resolver=vault, client=Client(accepts=True))
    assert writes == [(('vault', 'Vintem/empresa', 'password', replacement), 'vault-revision')]
    assert config.vintem()["profiles"]["empresa"]["enabled"]


def test_vintem_is_discoverable_through_stdio(tmp_path):
    pytest.importorskip("mcp")
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    config_for(tmp_path, empresa=profile("empresa", mode="write", enabled=True), familiar=profile("familiar", enabled=True))
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PYTHONUTF8": "1"}
    parameters = StdioServerParameters(command=sys.executable,
                                       args=["-B", "-m", "onmyoji_daemon.mcp.server", "--onmyoji-root", str(tmp_path)], env=env)

    async def check():
        async with stdio_client(parameters) as (reads, writes):
            async with ClientSession(reads, writes) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert "vintem.compromissos.baixar" in tools
                assert tools["vintem.compromissos.baixar"].input_schema["properties"]["profile"]["enum"] == ["empresa"]
                data = await session.call_tool("vintem.list_profiles", {})
                assert [entry["name"] for entry in data.structured_content["profiles"]] == ["empresa", "familiar"]
                error = await session.call_tool("vintem.lancamentos.excluir", {"profile": "empresa", "id": 1, "movimento_id": None, "confirm": True})
                assert error.is_error and error.structured_content["error"]["code"] == "preview_required"

    asyncio.run(check())
