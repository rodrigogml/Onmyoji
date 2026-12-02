"""Contratos do canal privado de configuração Cloudflare do setup Web."""
import hashlib
import json
from pathlib import Path
import time

import pytest

from onmyoji_daemon.cloudflare_tunnel import web
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog


@pytest.fixture
def zone_setup(tmp_path, monkeypatch):
    system = tmp_path / "configs/onmyoji-system.toml"
    system.parent.mkdir()
    system.write_text('[shikigami]\nidentity = "Instância de Teste"\n', encoding="utf-8")
    setup = web.CloudflareWebSetup(tmp_path)
    catalog = CloudflareManagementCatalog(tmp_path)
    catalog.save("account", {"alias": "principal", "account_id": "a" * 32, "credential_profile": "vault",
                             "credential_entry_path": "Contas/Principal", "confirm": True})
    monkeypatch.setattr(setup, "_service", lambda *_args, **_kwargs: {"state": "stopped"})
    return setup, catalog


def zone_values(**values):
    return {"alias": "Zona_Norte", "account": "principal", "zone_id": "b" * 32, "domain": "example.com",
            "credential_profile": "vault", "revision": 1, "confirm": True, **values}


@pytest.mark.parametrize("submitted_path", [{}, {"credential_entry_path": "Caminho/Forjado"}])
def test_standard_zone_uses_server_keepass_path_without_altering_alias(zone_setup, submitted_path):
    setup, catalog = zone_setup

    before = setup.perform("status", {})
    setup.perform("save_zone", zone_values(credential_path_mode="standard", **submitted_path))

    template = "Instância de Teste/Serviço/Cloudflare:Zona:{alias}"
    assert before["zone_entry_path_template"] == template
    assert list(catalog.read()["zones"]) == ["zona_norte"]
    zone = catalog.read()["zones"]["zona_norte"]
    assert zone["credential_entry_path"] == template.replace("{alias}", "zona-norte")


def test_standard_zone_edit_preserves_the_catalog_key_and_existing_hostname(zone_setup):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(credential_entry_path="Credenciais/Zona antiga"))
    catalog.save("hostname", {"hostname": "app.example.com", "zone": "zona_norte", "confirm": True})

    setup.perform("save_zone", zone_values(credential_path_mode="standard", revision=3))

    state = catalog.read()
    assert list(state["zones"]) == ["zona_norte"]
    assert state["zones"]["zona_norte"]["credential_entry_path"] == "Instância de Teste/Serviço/Cloudflare:Zona:zona-norte"
    assert state["hostnames"]["app.example.com"]["zone"] == "zona_norte"


@pytest.mark.parametrize("entry", ["Integrações/DNS da zona", "/DNS da zona", r"Integrações\DNS da zona"])
def test_custom_zone_uses_selected_keepass_reference(zone_setup, entry):
    setup, catalog = zone_setup

    setup.perform("save_zone", zone_values(credential_path_mode="custom", credential_profile="alternate", credential_entry_path=entry))

    zone = catalog.read()["zones"]["zona_norte"]
    assert zone["credential_profile"] == "alternate"
    assert zone["credential_entry_path"] == entry


@pytest.mark.parametrize("entry", ["", "Grupos/../DNS", "Grupos/-DNS", "__DATABASE__"])
def test_custom_zone_requires_a_valid_keepass_path(zone_setup, entry):
    setup, catalog = zone_setup

    with pytest.raises(web.TunnelError) as caught:
        setup.perform("save_zone", zone_values(credential_path_mode="custom", credential_entry_path=entry))

    assert caught.value.code == "invalid_credential_path"
    assert not catalog.read()["zones"]


def test_zone_save_passes_resolved_reference_to_running_daemon(zone_setup, monkeypatch):
    setup, _ = zone_setup
    monkeypatch.setattr(setup, "_service", lambda _name: {"state": "running"})
    payload = zone_values(credential_path_mode="standard")

    def call(method, values):
        assert method == "cloudflare-management.save-zone"
        assert values == zone_values(credential_entry_path="Instância de Teste/Serviço/Cloudflare:Zona:zona-norte")
        return {"revision": 2}

    monkeypatch.setattr(setup, "_call", call)
    assert setup.perform("save_zone", payload) == {"revision": 2}


@pytest.mark.parametrize("rpc_error", [
    web.RpcError("unknown registered service"),
    web.RpcError("O serviço solicitado não está registrado no Daemon.", "service_not_registered"),
])
def test_import_explains_when_the_running_daemon_lacks_cloudflare_management(tmp_path, monkeypatch, rpc_error):
    setup = web.CloudflareWebSetup(tmp_path)

    def call_rpc(method, payload):
        assert method == "status" and payload == {"service": "cloudflare-management"}
        raise rpc_error

    monkeypatch.setattr(setup, "_call", call_rpc)

    with pytest.raises(web.TunnelError, match=r"cloudflare-management.+Reinicie o serviço do Daemon") as caught:
        setup.perform("import_gateway", {"confirm": True})

    assert caught.value.code == "service_not_registered"


def test_status_is_read_only_and_shows_local_binary(tmp_path, monkeypatch):
    binary = tmp_path / ("cloudflared.exe" if web.os.name == "nt" else "cloudflared")
    binary.write_bytes(b"not executed")
    binary.chmod(0o700)
    setup = web.CloudflareWebSetup(tmp_path)
    monkeypatch.setattr(setup.configuration, "settings", lambda: {"cloudflared_executable": str(binary), "api_token": "private"})
    monkeypatch.setattr(web.McpConfiguration, "vault_profile_names", lambda self: ["production"])
    monkeypatch.setattr(web, "probe_cloudflared", lambda path: pytest.fail("status must not execute the binary"))
    monkeypatch.setattr(web, "_official_release", lambda version: pytest.fail("status must not fetch releases"))

    result = setup.perform("status", {})

    assert result["tunnel"]["cloudflared_available"] is True
    assert result["inspection_path"] == ""
    assert result["active_binary"] == str(binary)
    assert result["binary_candidates"] == [{"executable": str(binary), "source": "manual", "version": None,
                                             "verified": False, "selectable": True, "active": True, "previous": False}]
    assert result["vault_profiles"] == ["production"]
    assert result["daemon_running"] is False
    assert "private" not in json.dumps(result)


def test_new_binary_is_checked_against_official_bytes_before_rpc(tmp_path, monkeypatch):
    binary = tmp_path / web.asset_name()
    binary.write_bytes(b"official sample")
    binary.chmod(0o700)
    setup = web.CloudflareWebSetup(tmp_path)
    digest = "sha256:" + hashlib.sha256(binary.read_bytes()).hexdigest()
    monkeypatch.setattr(web, "_official_release", lambda version: ("2026.11.0", digest, 15))
    monkeypatch.setattr(web, "probe_cloudflared", lambda path: pytest.fail("the browser-selected file must not execute in the web process"))
    calls = []
    monkeypatch.setattr(setup, "_service", lambda name, start: calls.append((name, start)))
    monkeypatch.setattr(setup, "_started_operation", lambda action, params: calls.append((action, params)) or {"state": "queued"})

    offline = setup.perform("inspect_binary", {"path": str(binary), "online": False})
    candidate = {"executable": str(binary), "version": None, "verified": False, "selectable": False,
                 "source": "manual", "active": False, "previous": False}
    assert offline["candidates"] == [candidate]
    verified = setup.perform("inspect_binary", {"path": str(binary)})
    assert verified["candidates"] == [{**candidate, "version": "2026.11.0", "verified": True, "selectable": True}]
    assert setup.perform("use_binary", {"path": str(binary), "confirm": True}) == {"state": "queued"}
    assert calls == [("cloudflare-tunnel", True), ("use-cloudflared", {"executable": str(binary), "confirm": True,
                                                                    "expected_version": "2026.11.0", "expected_digest": digest})]

    binary.write_bytes(b"changed bytes!!")
    with pytest.raises(web.TunnelError, match="SHA-256"):
        setup.perform("use_binary", {"path": str(binary), "confirm": True})
    assert len(calls) == 2


def _executable(binary: Path, body: bytes) -> str:
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(body)
    binary.chmod(0o700)
    return "sha256:" + hashlib.sha256(body).hexdigest()


def test_binary_inventory_combines_daemon_paths_and_managed_versions(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    directory = setup._install_directory()
    active = directory / "versions" / "2026.11.2" / name
    previous = directory / "versions" / "2026.11.1" / name
    older = directory / "versions" / "2026.11.0" / name
    system = tmp_path / "runtime-path" / name
    _executable(older, b"older installed release")
    _executable(system, b"runtime system installation")
    setup.configuration.configure_executable({
        "cloudflared_executable": str(active), "managed_version": "2026.11.2", "managed_digest": _executable(active, b"active release"),
        "previous_executable": str(previous), "previous_version": "2026.11.1", "previous_digest": _executable(previous, b"previous release"),
    })
    monkeypatch.setattr(setup, "_call", lambda method, **_: {"resolved": str(active), "paths": [str(system)]}
                        if method.endswith("executable-inventory") else {})
    monkeypatch.setattr(web, "system_cloudflared_paths", lambda *, root: [])
    monkeypatch.setattr(web, "_trusted_system_binary", lambda path: path == system)
    monkeypatch.setattr(web, "probe_cloudflared", lambda path: {"version": "2026.10.1", "executable": str(path)}
                        if path == system else pytest.fail("O inventário não deve executar versões com digest registrado ou desconhecidas."))

    inventory = setup.perform("inspect_binary", {"path": "", "online": False})
    assert inventory["path"] == ""
    current, prior, historical, installed = inventory["candidates"]
    assert current == {"executable": str(active), "source": "managed", "version": "2026.11.2", "verified": True,
                       "selectable": True, "active": True, "previous": False}
    assert prior["executable"] == str(previous) and prior["previous"] and prior["verified"]
    assert historical["executable"] == str(older) and historical["version"] == "2026.11.0" and historical["selectable"] and not historical["verified"]
    assert installed["executable"] == str(system) and installed["source"] == "system" and installed["version"] == "2026.10.1"
    status = setup.perform("status", {})
    assert [(item["executable"], item["version"]) for item in status["binary_candidates"]] == [(str(active), "2026.11.2"), (str(previous), "2026.11.1")]
    assert status["active_binary_source"] == "managed" and status["active_binary_version"] == "2026.11.2"
    assert status["previous_binary_available"]


def test_choose_managed_history_uses_pinned_release_and_preserves_rollback(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    directory = setup._install_directory()
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    current = directory / "versions" / "2026.11.2" / name
    older = directory / "versions" / "2026.11.0" / name
    digest = _executable(older, b"older verified release")
    setup.configuration.configure_executable({"cloudflared_executable": str(current), "managed_version": "2026.11.2",
                                             "managed_digest": _executable(current, b"active release")})
    consulted = []
    monkeypatch.setattr(web, "_official_release", lambda version: consulted.append(version) or (version, digest, older.stat().st_size))
    monkeypatch.setattr(web, "probe_cloudflared", lambda _: pytest.fail("Verificação web não deve executar arquivo selecionado pelo navegador."))
    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.probe_cloudflared",
                        lambda path: {"executable": str(path), "version": "2026.11.0"})

    selected = setup.perform("use_binary", {"path": str(older), "confirm": True})

    assert selected["executable"] == str(older) and selected["version"] == "2026.11.0"
    assert consulted == ["2026.11.0"]
    settings = setup.configuration.settings()
    assert settings["cloudflared_executable"] == str(older) and settings["managed_digest"] == digest
    assert settings["previous_executable"] == str(current) and settings["previous_version"] == "2026.11.2"
    assert current.read_bytes() == b"active release" and older.read_bytes() == b"older verified release"


def test_configure_requires_confirmation_revision_and_vault_reference(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    monkeypatch.setattr(setup.configuration.credentials, "password_exists", lambda profile, entry: (profile, entry) == ("prod", "Agent/Serviço/CloudflareTunnel:APIToken"))
    values = {"account_id": "a" * 32, "zone_id": "b" * 32, "hostname": "APP.EXAMPLE.COM",
              "credential_profile": "prod", "credential_entry_path": "Agent/Serviço/CloudflareTunnel:APIToken",
              "revision": setup.status()["revision"]}

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("configure", values)
    assert failure.value.code == "confirmation_required"
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("configure", {**values, "confirm": True, "api_token": "private"})
    assert failure.value.code == "invalid_arguments"
    assert not setup.configuration.path.exists()

    updated = setup.perform("configure", {**values, "confirm": True})
    assert updated["settings"]["hostname"] == "app.example.com"
    assert updated["settings"]["credential_profile"] == "prod"
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("configure", {**values, "confirm": True})
    assert failure.value.code == "stale_config"


def test_provision_requires_recent_new_inspection(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    calls = []
    id_ = "a" * 32
    inspection = {"operation_id": id_, "operation": "inspect-publication", "state": "succeeded", "finished_at": time.time(),
                  "result": {"status": "existing", "hostname": "app.example.com", "new_origin": "https://localhost:39390"}}
    monkeypatch.setattr(setup.configuration, "settings", lambda: {"hostname": "app.example.com", "gateway_url": "https://localhost:39390"})
    monkeypatch.setattr(setup, "_operation", lambda identifier: inspection)
    monkeypatch.setattr(setup, "_prepare_publication", lambda: calls.append("prepare") or {"gateway_url": "https://localhost:39390"})
    monkeypatch.setattr(setup, "_started_operation", lambda action, params: calls.append(action) or {"state": "queued"})

    with pytest.raises(web.TunnelError) as failure:
        setup.perform("provision", {"preview_id": id_, "confirm": True})
    assert failure.value.code == "stale_preview"
    assert calls == []
    inspection["result"]["status"] = "new"
    assert setup.perform("provision", {"preview_id": id_, "confirm": True}) == {"state": "queued"}
    assert calls == ["prepare", "provision"]

    monkeypatch.setattr(setup, "_prepare_publication", lambda: {"gateway_url": "https://localhost:40800"})
    with pytest.raises(web.TunnelError) as failure:
        setup.perform("provision", {"preview_id": id_, "confirm": True})
    assert failure.value.code == "stale_preview"


def test_operation_status_reads_sanitized_history_when_daemon_is_offline(tmp_path):
    setup = web.CloudflareWebSetup(tmp_path)
    id_ = "a" * 32
    history = Path(web.cloudflare_tunnel_state_path(tmp_path)) / "operations.json"
    history.parent.mkdir(parents=True)
    history.write_text(json.dumps({"operations": {id_: {"operation_id": id_, "operation": "inspect-publication", "state": "succeeded",
                       "result": {"status": "existing", "tunnel_token": "private", "current_origin": "https://user:secret@example.com/"}}}}),
                       encoding="utf-8")

    result = setup.perform("operation_status", {"operation_id": id_})

    assert result["result"] == {"status": "existing", "current_origin": ""}
