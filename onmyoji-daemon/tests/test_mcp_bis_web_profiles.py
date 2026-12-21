"""Validação e publicação dos catálogos BIS compartilhados entre o setup e a WebUI."""
from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from onmyoji_daemon.mcp.bis2cmd import Bis2CmdError
from onmyoji_daemon.mcp.bis10cmd import Bis10CmdError
from onmyoji_daemon.mcp.configuration import (
    McpConfiguration, McpConfigurationError, ProfileCatalogConflict, ProfileCatalogError,
)
from onmyoji_daemon.mcp.credentials import CredentialError, KeePassCredentialResolver
from onmyoji_daemon.mcp.web_profile_catalog import CATALOGS, dispatch


@pytest.fixture(params=["bis2cmd", "bis10cmd"])
def catalog(request, tmp_path, monkeypatch):
    config = McpConfiguration(tmp_path)
    service = CATALOGS[request.param]
    monkeypatch.setattr(config, "credentials", lambda: {"profiles": {"infra": {"vault": "infra"}, "erp": {"vault": "erp"}}})
    return config, service


@pytest.fixture
def prepared(catalog):
    config, service = catalog
    jar = config.root / "cliente.jar"
    jar.touch()
    (config.root / "libs").mkdir()
    document = service.load(config)
    document["web_installations"] = [{"jar_path": str(jar), "working_dir": str(config.root)}]
    service.save(config, document)
    status = dispatch(config, service, "status", {})
    form = {"name": "producao", "revision": status["revision"], "installation_id": status["installations"][0]["id"],
            "host": "erp.interno", "port": "8080", "description": "Produção"}
    if service.label == "BIS2CMD":
        form.update(credential_profile="infra", readable_roots="entrada\n\n outra ", writable_roots="")
    else:
        form.update(jndi_credential_profile="infra", bis_credential_profile="erp", locale="pt-BR")
    return config, service, form


def test_empty_status_does_not_create_files_or_require_java(catalog):
    config, service = catalog
    status = dispatch(config, service, "status", {})
    assert status["installations"] == status["profiles"] == []
    assert status["suggested_name"] == "default"
    assert not (config.root / "configs").exists()


@pytest.mark.parametrize("value", [None, {}, [None], [{"jar_path": " "}]])
def test_invalid_installation_list_cannot_be_saved(catalog, value):
    config, service = catalog
    with pytest.raises(McpConfigurationError, match="instalações Java"):
        service.save(config, {**service.load(config), "web_installations": value})


@pytest.mark.parametrize("overrides,code", [
    ({"name": "../empresa"}, "invalid_name"), ({"name": "x" * 65}, "invalid_name"),
    ({"host": ""}, "invalid_host"), ({"host": "https://erp.local"}, "invalid_host"),
    ({"host": "fe80::1%bad path"}, "invalid_host"), ({"port": "1.5"}, "invalid_port"),
    ({"port": "0"}, "invalid_port"), ({"port": "65536"}, "invalid_port"),
    ({"installation_id": "outro"}, "invalid_installation"), ({"host": None}, "invalid_form"),
])
def test_invalid_form_keeps_original_configuration(prepared, overrides, code):
    config, service, form = prepared
    original = service.load(config)
    with pytest.raises(ProfileCatalogError) as problem:
        dispatch(config, service, "create", form | overrides)
    assert problem.value.code == code
    assert service.load(config) == original


def test_invalid_credential_fields_and_entry_are_refused(prepared):
    config, service, form = prepared
    for ref in service.references:
        for fields, code in [
            ({"credential_profile": "ausente"}, "credential_required"),
            ({"password_field": "username"}, "invalid_field"),
            ({"username_field": "totp"}, "invalid_field"),
            ({"customize_credential_entry_path": "1", "credential_entry_path": "/ERP/../outra"}, "invalid_entry"),
        ]:
            with pytest.raises(ProfileCatalogError) as problem:
                dispatch(config, service, "create", form | {ref.prefix + key: value for key, value in fields.items()})
            assert problem.value.code == code
    if service.label == "BIS10CMD":
        with pytest.raises(ProfileCatalogError, match="idioma"):
            dispatch(config, service, "create", form | {"locale": "pt BR"})
        with pytest.raises(ProfileCatalogError, match="Operação"):
            dispatch(config, service, "rename", form)
    assert not service.load(config)["profiles"]


@pytest.mark.parametrize("exists,user,password,state", [
    (False, "", "", "missing"), (True, "", "", "empty"),
    (True, "login-teste", "", "partial"), (True, "login-teste", "segredo-teste", "saved"),
])
def test_inspection_only_reports_presence_and_other_profiles(prepared, monkeypatch, exists, user, password, state):
    config, service, form = prepared
    ref = service.references[0]
    form[ref.prefix + "customize_credential_entry_path"] = "1"
    form[ref.prefix + "credential_entry_path"] = "ERP/compartilhada"
    dispatch(config, service, "create", form)
    form.update(revision=dispatch(config, service, "status", {})["revision"], editor_action="create", name="outra")
    read = Mock(return_value=(exists, {"UserName": user, "Password": password}, "revision"))
    monkeypatch.setattr(KeePassCredentialResolver, "inspect_managed_fields", read)
    with pytest.raises(ProfileCatalogError, match="referência"):
        dispatch(config, service, "inspect", form | {"credential_kind": "incorreta"})
    report = dispatch(config, service, "inspect", form | {"credential_kind": ref.kind})
    read.assert_called_once_with("infra", "ERP/compartilhada", ("UserName", "Password"))
    assert report["entry"]["state"] == state
    assert report["entry"]["shared"] == ["producao"]
    assert "login-teste" not in json.dumps(report) and "segredo-teste" not in json.dumps(report)
    form.update(editor_action="edit", name="producao", credential_kind=ref.kind)
    assert dispatch(config, service, "inspect", form)["entry"]["shared"] == []


def test_edited_active_description_keeps_runtime_and_does_not_reconnect(prepared, monkeypatch):
    config, service, form = prepared
    form.update(host="[::1]", port="65535")
    dispatch(config, service, "create", form)
    document = service.load(config)
    profile = document["profiles"]["producao"]
    assert profile["host"] == "::1" and profile["port"] == 65535 and not profile["enabled"]
    profile["enabled"] = True
    document["defaults"].update(java_path="java-local", timeout_seconds=402, encoding="cp1252")
    if service.label == "BIS2CMD":
        profile["java_options"] = "-Xmx123m"
        assert profile["readable_roots"] == ["entrada", "outra"] and not profile["writable_roots"]
    service.save(config, document)
    status = dispatch(config, service, "status", {})
    assert len(status["installations"]) == 1
    assert "java-local" not in json.dumps(status) and "-Xmx123m" not in json.dumps(status)
    probe = Mock()
    monkeypatch.setattr(service.service, "check_profile_connection", probe)
    form.update(revision=status["revision"], description="Nova descrição", java_path="externo", java_options="-jar outro.jar")
    dispatch(config, service, "edit", form)
    probe.assert_not_called()
    profile["description"] = "Nova descrição"
    assert service.load(config) == document


def test_missing_credentials_or_installation_prevent_activation(prepared, monkeypatch):
    config, service, form = prepared
    dispatch(config, service, "create", form)
    form["revision"] = dispatch(config, service, "status", {})["revision"]
    read = Mock(return_value=(False, {"UserName": "", "Password": ""}, "revision"))
    monkeypatch.setattr(KeePassCredentialResolver, "inspect_managed_fields", read)
    with pytest.raises(ProfileCatalogError, match="senha"):
        dispatch(config, service, "enable", form)
    (config.root / "cliente.jar").unlink()
    assert not dispatch(config, service, "status", {})["installations"][0]["available"]
    with pytest.raises(ProfileCatalogError, match="instalação local"):
        dispatch(config, service, "enable", form)
    assert read.call_count == 1
    assert not service.load(config)["profiles"]["producao"]["enabled"]


def test_concurrent_terminal_change_wins_during_web_connection_test(prepared, monkeypatch):
    config, service, form = prepared
    dispatch(config, service, "create", form)
    form["revision"] = dispatch(config, service, "status", {})["revision"]
    document = deepcopy(service.load(config))
    document["profiles"]["producao"]["description"] = "Edição pelo terminal"
    read = Mock(return_value=(True, {"UserName": "login", "Password": "senha"}, "revision"))
    monkeypatch.setattr(KeePassCredentialResolver, "inspect_managed_fields", read)

    def concurrent_change(client, profile, defaults):
        with pytest.raises(CredentialError, match="referência"):
            client.credentials.resolve("infra", "outra entrada", "username")
        service.save(config, document, expected_revision=form["revision"])

    monkeypatch.setattr(service.service, "check_profile_connection", concurrent_change)
    with pytest.raises(ProfileCatalogConflict):
        dispatch(config, service, "enable", form)
    assert service.load(config) == document


def test_only_explicit_activation_publishes_a_verified_profile(prepared, monkeypatch):
    config, service, form = prepared
    dispatch(config, service, "create", form)
    form["revision"] = dispatch(config, service, "status", {})["revision"]
    read = Mock(return_value=(True, {"UserName": "login", "Password": "senha"}, "revision"))
    monkeypatch.setattr(KeePassCredentialResolver, "inspect_managed_fields", read)
    error = Bis2CmdError if service.label == "BIS2CMD" else Bis10CmdError
    probe = Mock(side_effect=error("connection_failed", "Conexão recusada."))
    monkeypatch.setattr(service.service, "check_profile_connection", probe)
    with pytest.raises(ProfileCatalogError, match="recusada"):
        dispatch(config, service, "enable", form)
    probe.side_effect = None
    dispatch(config, service, "test", form)
    assert not service.load(config)["profiles"]["producao"]["enabled"]
    dispatch(config, service, "enable", form)
    status = dispatch(config, service, "status", {})
    assert status["profiles"][0]["enabled"]
    probe.side_effect = error("connection_failed", "Servidor indisponível.")
    with pytest.raises(ProfileCatalogError, match="indisponível"):
        dispatch(config, service, "edit", form | {"revision": status["revision"], "host": "erp2.interno"})
    assert dispatch(config, service, "status", {}) == status
    dispatch(config, service, "disable", form | {"revision": status["revision"]})
    assert not service.load(config)["profiles"]["producao"]["enabled"]
    assert probe.call_count == 4


def test_rename_and_removal_keep_the_explicit_installation_and_never_open_the_vault(prepared, monkeypatch):
    config, service, form = prepared
    read = Mock()
    monkeypatch.setattr(KeePassCredentialResolver, "inspect_managed_fields", read)
    original = dispatch(config, service, "status", {})
    dispatch(config, service, "create", form)
    form["revision"] = dispatch(config, service, "status", {})["revision"]
    if service.label == "BIS2CMD":
        previous = service.load(config)["profiles"]["producao"]
        with pytest.raises(ProfileCatalogError, match="disponível"):
            dispatch(config, service, "rename", form | {"new_name": "producao", "confirm": "1"})
        with pytest.raises(ProfileCatalogError, match="Confirme"):
            dispatch(config, service, "rename", form | {"new_name": "novo"})
        dispatch(config, service, "rename", form | {"new_name": "novo", "confirm": "1"})
        assert service.load(config)["profiles"] == {"novo": previous}
        form.update(name="novo", revision=dispatch(config, service, "status", {})["revision"])
    with pytest.raises(ProfileCatalogError, match="REMOVER"):
        dispatch(config, service, "remove", form)
    dispatch(config, service, "remove", form | {"confirm": "REMOVER"})
    assert dispatch(config, service, "status", {}) == original
    read.assert_not_called()
