"""Contratos do canal privado de configuração Cloudflare do setup Web."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from threading import Barrier
import time
from types import SimpleNamespace

import pytest

from onmyoji_daemon.cloudflare_tunnel import web
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.mcp.credentials import CredentialError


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
    return {"account": "principal", "zone_id": "b" * 32, "domain": "example.com",
            "credential_profile": "vault", "revision": 1, "confirm": True, **values}


@pytest.fixture
def tunnel_registration(zone_setup, monkeypatch):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(credential_source="account"))

    def unexpected(*_args, **_kwargs):
        pytest.fail("O cadastro deve funcionar sem Daemon, KeePass, Cloudflare ou resolução de DNS.")

    monkeypatch.setattr(setup, "_call", unexpected)
    monkeypatch.setattr(setup, "_service", unexpected)
    monkeypatch.setattr(setup.configuration.credentials, "resolve", unexpected)
    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", unexpected)
    monkeypatch.setattr("socket.getaddrinfo", unexpected)
    return setup, catalog


def tunnel_values(**values):
    return {"hostname_label": "Apps", "zone": "example-com", "destination_type": "instance", "revision": 2,
            "confirm": True, **values}


@pytest.mark.parametrize(("destination", "supplied", "expected"), [
    ("instance", "", None),
    ("forward", "HTTPS://Servidor.Example:8443/", "https://servidor.example:8443"),
    ("forward", "http://192.168.0.12:8080", "http://192.168.0.12:8080"),
    ("forward", "http://127.0.0.1:8200", "http://127.0.0.1:8200"),
    ("forward", "http://[::1]:8000/", "http://[::1]:8000"),
    ("forward", "https://server.example", "https://server.example"),
])
def test_register_tunnel_saves_only_a_local_definition(tunnel_registration, destination, supplied, expected):
    setup, catalog = tunnel_registration
    payload = tunnel_values(destination_type=destination)
    if supplied:
        payload["destination_url"] = supplied
    result = setup.perform("register_tunnel", payload)
    assert result == {"registered": True, "alias": "apps-example-com", "hostname": "apps.example.com"}
    state = catalog.read()
    assert state["revision"] == 3
    assert not any(state[name] for name in ("hostnames", "routes", "origins"))
    expected_tunnel = {"alias": "apps-example-com", "name": "apps-example-com", "hostname": "apps.example.com",
                       "zone": "example-com", "account": "principal", "tunnel_id": "", "enabled": False,
                       "configuration_pending": True, "destination_type": destination}
    if expected is not None:
        expected_tunnel["destination_url"] = expected
    assert state["tunnels"]["apps-example-com"] == expected_tunnel
    assert catalog.status()["tunnels"] == [expected_tunnel]


@pytest.mark.parametrize(("change", "error"), [
    ({"hostname_label": ""}, "invalid_hostname_label"),
    ({"hostname_label": "a" * 64}, "invalid_hostname_label"),
    ({"hostname_label": "a.b"}, "invalid_hostname_label"),
    ({"hostname_label": "A_B"}, "invalid_hostname_label"),
    ({"hostname_label": "-app"}, "invalid_hostname_label"),
    ({"hostname_label": "app-"}, "invalid_hostname_label"),
    ({"hostname_label": "K"}, "invalid_hostname_label"),
    ({"zone": "missing"}, "unknown_resource"),
    ({"destination_type": "unknown"}, "invalid_destination_type"),
    ({"destination_type": "forward"}, "invalid_destination_url"),
    ({"destination_url": "http://server:8080"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "ftp://server"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://user:password@server"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://server/path"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://server?key=value"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://server#key"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://server:0"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://server:65536"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://server:"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://[::1]suffix"}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://server.."}, "invalid_destination_url"),
    ({"destination_type": "forward", "destination_url": "http://192.168.0.256"}, "invalid_destination_url"),
    ({"account": "forged"}, "invalid_arguments"),
    ({"confirm": False}, "confirmation_required"),
    ({"revision": 1}, "stale_config"),
])
def test_register_tunnel_refuses_an_invalid_definition_without_changing_the_catalog(tunnel_registration, change, error):
    setup, catalog = tunnel_registration
    before = catalog.read()
    with pytest.raises(web.TunnelError) as caught:
        setup.perform("register_tunnel", tunnel_values(**change))
    assert caught.value.code == error
    assert catalog.read() == before


def test_register_tunnel_coexists_with_catalog_hostname_but_rejects_duplicate_tunnels_and_legacy_overwrite(tunnel_registration):
    setup, catalog = tunnel_registration
    catalog.save("hostname", {"hostname": "apps.example.com", "zone": "example-com", "confirm": True})
    original_hostnames = catalog.read()["hostnames"]
    result = setup.perform("register_tunnel", tunnel_values(revision=3))
    before = catalog.read()
    assert before["hostnames"] == original_hostnames
    with pytest.raises(web.TunnelError) as duplicate:
        setup.perform("register_tunnel", tunnel_values(hostname_label="apps", revision=4))
    assert duplicate.value.code == "hostname_in_use"
    with pytest.raises(web.TunnelError) as overwrite:
        catalog.save("tunnel", {"alias": result["alias"], "account": "principal", "name": "De outro cliente", "confirm": True})
    assert overwrite.value.code == "tunnel_configuration_pending"
    assert catalog.read() == before


@pytest.mark.parametrize("reverse", [False, True])
def test_register_tunnel_rejects_duplicate_hostname_across_destination_types(tunnel_registration, reverse):
    setup, catalog = tunnel_registration
    default = tunnel_values(hostname_label="PaInEl")
    forward = {**default, "destination_type": "forward", "destination_url": "https://servidor.example"}
    first, second = (forward, default) if reverse else (default, forward)
    setup.perform("register_tunnel", first)
    before = catalog.read()

    with pytest.raises(web.TunnelError) as duplicate:
        setup.perform("register_tunnel", {**second, "hostname_label": "PAINEL", "revision": before["revision"]})
    assert duplicate.value.code == "hostname_in_use"
    assert catalog.read() == before


def test_register_tunnel_serializes_concurrent_requests_for_the_same_hostname(tunnel_registration):
    setup, catalog = tunnel_registration
    start = Barrier(2)

    def register(payload):
        start.wait(timeout=5)
        try:
            return setup.perform("register_tunnel", payload)
        except web.TunnelError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as executor:
        default = executor.submit(register, tunnel_values(hostname_label="APPS"))
        forward = executor.submit(register, tunnel_values(hostname_label="apps", destination_type="forward",
                                                           destination_url="https://servidor.example"))
        results = [default.result(timeout=10), forward.result(timeout=10)]

    assert sum(isinstance(result, dict) and result["registered"] is True for result in results) == 1
    assert [result for result in results if isinstance(result, str)][0] in {"operation_in_progress", "stale_config"}
    state = catalog.read()
    assert state["revision"] == 3
    assert list(state["tunnels"]) == ["apps-example-com"]


@pytest.mark.parametrize("group", ["tunnels", "routes", "hostnames"])
def test_register_tunnel_refuses_noncanonical_hostname_in_saved_catalog(tunnel_registration, group):
    setup, catalog = tunnel_registration
    with catalog.transaction() as state:
        if group == "tunnels":
            state[group]["legacy-tunnel"] = {"alias": "legacy-tunnel", "name": "Túnel anterior", "account": "principal",
                                              "zone": "example-com", "hostname": "Apps.Example.COM.", "tunnel_id": "",
                                              "enabled": False}
        elif group == "routes":
            state[group]["Apps.Example.COM."] = {"zone": "example-com"}
        else:
            state[group]["Apps.Example.COM."] = {"zone": "example-com", "reserved": True}
    before = catalog.read()

    with pytest.raises(web.TunnelError) as duplicate:
        setup.perform("register_tunnel", tunnel_values(revision=before["revision"]))
    assert duplicate.value.code == "hostname_in_use"
    assert catalog.read() == before


def test_tunnel_registration_derives_an_available_alias_and_protects_its_zone(tunnel_registration):
    setup, catalog = tunnel_registration
    catalog.save("tunnel", {"alias": "apps-example-com", "account": "principal", "name": "Legado", "confirm": True})
    result = setup.perform("register_tunnel", tunnel_values(revision=3))
    assert result["alias"].startswith("tunnel-") and len(result["alias"]) <= 64
    assert catalog.read()["tunnels"]["apps-example-com"]["name"] == "Legado"
    assert catalog.status()["zones"][0]["can_delete"] is False

    with pytest.raises(web.TunnelError) as deletion:
        setup.perform("delete_zone", {"alias": "example-com", "revision": 4, "confirm": True})
    assert deletion.value.code == "zone_in_use" and "túneis" in str(deletion.value)
    with pytest.raises(web.TunnelError) as editing:
        setup.perform("save_zone", zone_values(alias="example-com", revision=4, domain="other.example.com", credential_source="account"))
    assert editing.value.code == "zone_in_use"


@pytest.mark.parametrize(("reservation", "error"), [("route", "hostname_in_use"), ("gateway", "gateway_reserved"),
                                                     ("other_zone", "hostname_in_use")])
def test_tunnel_registration_rejects_hostname_conflicts(tunnel_registration, reservation, error):
    setup, catalog = tunnel_registration
    payload = tunnel_values()
    if reservation == "gateway":
        setup.configuration.configure({"account_id": "a" * 32, "zone_id": "b" * 32, "hostname": "apps.example.com",
                                       "credential_profile": "vault", "credential_entry_path": "legacy"}, validate_credentials=False)
    elif reservation == "route":
        with catalog.transaction() as state:
            state["routes"]["apps.example.com"] = {"zone": "example-com"}
        payload["revision"] = 3
    else:
        catalog.save("zone", zone_values(alias="nested-example-com", zone_id="c" * 32, revision=2,
                                        domain="nested.example.com", credential_source="account"))
        catalog.save("hostname", {"hostname": "apps.nested.example.com", "zone": "example-com", "confirm": True})
        payload.update(zone="nested-example-com", revision=4)
    with pytest.raises(web.TunnelError) as caught:
        setup.perform("register_tunnel", payload)
    assert caught.value.code == error
    assert not catalog.read()["tunnels"]


def test_prepare_tunnel_update_preserves_identity_and_operational_data_without_writing(tunnel_registration):
    setup, catalog = tunnel_registration
    result = setup.perform("register_tunnel", tunnel_values(destination_type="forward", destination_url="http://server:8080"))
    key = result["alias"]
    with catalog.transaction() as state:
        state["tunnels"][key].update(tunnel_id="4dd04348-065d-40fb-81e2-38e2677abe19", enabled=True,
                                    configuration_pending=False, operational_state="connected")
    before = catalog.read()
    previous = before["tunnels"][key]

    same_hostname = catalog.prepare_registered_tunnel_update(before, tunnel_values(alias=key, hostname_label="APPS"))
    changed_hostname = catalog.prepare_registered_tunnel_update(before, tunnel_values(alias=key, hostname_label="novo"))

    assert same_hostname["hostname"] == previous["hostname"]
    assert changed_hostname["hostname"] == "novo.example.com"
    for definition in (same_hostname, changed_hostname):
        assert definition["destination_type"] == "instance" and "destination_url" not in definition
        assert all(definition[field] == previous[field] for field in
                   ("alias", "name", "tunnel_id", "enabled", "configuration_pending", "operational_state"))
    assert previous["destination_url"] == "http://server:8080"
    assert catalog.read() == before


def test_prepare_tunnel_update_checks_duplicate_hostname_and_legacy_ownership(tunnel_registration):
    setup, catalog = tunnel_registration
    first = setup.perform("register_tunnel", tunnel_values())
    second = setup.perform("register_tunnel", tunnel_values(hostname_label="outro", revision=3))
    catalog.save("tunnel", {"alias": "legacy", "account": "principal", "name": "Legado", "confirm": True})
    with catalog.transaction() as state:
        state["tunnels"][first["alias"]]["configuration_pending"] = False
    before = catalog.read()

    with pytest.raises(web.TunnelError) as duplicate:
        catalog.prepare_registered_tunnel_update(before, tunnel_values(alias=second["alias"], hostname_label="APPS"))
    assert duplicate.value.code == "hostname_in_use"
    with pytest.raises(web.TunnelError) as legacy:
        catalog.prepare_registered_tunnel_update(before, tunnel_values(alias="legacy"))
    assert legacy.value.code == "legacy_tunnel"
    with pytest.raises(web.TunnelError) as overwrite:
        catalog.save("tunnel", {"alias": first["alias"], "account": "principal", "name": "Test overwrite", "confirm": True})
    assert overwrite.value.code == "managed_tunnel"
    with pytest.raises(web.TunnelError) as legacy_route:
        catalog.require_operational_tunnel(before, first["alias"])
    assert legacy_route.value.code == "managed_tunnel"
    assert catalog.read() == before


def test_prepare_tunnel_update_can_change_account_only_before_a_remote_tunnel_is_allocated(tunnel_registration):
    setup, catalog = tunnel_registration
    result = setup.perform("register_tunnel", tunnel_values())
    key = result["alias"]
    catalog.save("account", {"alias": "alternate", "account_id": "c" * 32, "credential_profile": "vault",
                             "credential_entry_path": "Contas/Alternativa", "confirm": True})
    catalog.save("zone", {"alias": "alternate-zone", "account": "alternate", "zone_id": "d" * 32,
                          "domain": "example.net", "credential_source": "account", "confirm": True})
    request = tunnel_values(alias=key, zone="alternate-zone")

    candidate = catalog.prepare_registered_tunnel_update(catalog.read(), request)
    assert (candidate["account"], candidate["zone"], candidate["hostname"]) == ("alternate", "alternate-zone", "apps.example.net")
    assert (candidate["alias"], candidate["name"]) == (key, key)

    with catalog.transaction() as state:
        state["tunnels"][key]["tunnel_id"] = "4dd04348-065d-40fb-81e2-38e2677abe19"
    with pytest.raises(web.TunnelError) as change:
        catalog.prepare_registered_tunnel_update(catalog.read(), request)
    assert change.value.code == "tunnel_account_in_use"


@pytest.mark.parametrize(("action", "method", "payload"), [
    ("update_tunnel", "update-registered-tunnel", tunnel_values(alias="apps-example-com")),
    ("update_tunnel", "update-registered-tunnel", tunnel_values(alias="apps-example-com", origin_windows_service="")),
    ("set_tunnel_active", "set-registered-tunnel-active", {"alias": "apps-example-com", "revision": 2, "active": True, "confirm": True}),
    ("set_tunnel_active", "set-registered-tunnel-active", {"alias": "apps-example-com", "revision": 2, "active": False, "confirm": True}),
    ("delete_registered_tunnel", "delete-registered-tunnel", {"alias": "apps-example-com", "revision": 2, "confirm": True}),
    ("test_registered_tunnel", "test-registered-tunnel", {"alias": "apps-example-com"}),
    ("test_registered_tunnel", "test-registered-tunnel", {"alias": "apps-example-com", "revision": 2}),
    ("repair_registered_tunnel", "repair-registered-tunnel", {"alias": "apps-example-com", "revision": 2,
                                                               "repair_id": "c" * 32, "confirm": True}),
])
def test_web_dispatches_registered_tunnel_actions_to_the_daemon(zone_setup, monkeypatch, action, method, payload):
    setup, _ = zone_setup
    calls = []
    monkeypatch.setattr(setup, "_service", lambda name, start: calls.append((name, start)))
    monkeypatch.setattr(setup, "_call", lambda name, params: calls.append((name, params)) or {"operation_id": "e" * 32})

    result = setup.perform(action, payload)

    expected = [("cloudflare-management", True)]
    if action == "set_tunnel_active" and payload["active"]:
        expected.append(("enable", {"service": "cloudflare-management"}))
    assert calls == [*expected, (f"cloudflare-management.{method}", payload)]
    assert result == {"operation_id": "e" * 32}


@pytest.mark.parametrize(("action", "values", "code"), [
    ("update_tunnel", {"revision": 2}, "confirmation_required"),
    ("delete_registered_tunnel", {"revision": 2}, "confirmation_required"),
    ("set_tunnel_active", {"active": True, "confirm": True}, "invalid_arguments"),
    ("set_tunnel_active", {"active": "false", "revision": 2, "confirm": True}, "invalid_arguments"),
    ("test_registered_tunnel", {"revision": True}, "invalid_arguments"),
    ("test_registered_tunnel", {"alias": "invalid/alias"}, "invalid_alias"),
    ("repair_registered_tunnel", {"revision": 2, "repair_id": "c" * 32}, "confirmation_required"),
    ("repair_registered_tunnel", {"revision": 2, "repair_id": "forged", "confirm": True}, "invalid_repair"),
    ("repair_registered_tunnel", {"revision": 2, "repair_id": True, "confirm": True}, "invalid_repair"),
])
def test_web_refuses_invalid_tunnel_operations_before_asking_the_daemon(zone_setup, monkeypatch, action, values, code):
    setup, _ = zone_setup
    monkeypatch.setattr(setup, "_service", lambda *_args, **_kwargs: pytest.fail("O Daemon não deve ser consultado."))

    with pytest.raises(web.TunnelError) as error:
        setup.perform(action, {"alias": "apps-example-com", **values})

    assert error.value.code == code


@pytest.mark.parametrize("submitted_path", [{}, {"credential_entry_path": "Caminho/Forjado"}])
def test_standard_zone_uses_server_keepass_path_and_domain_without_submitted_alias(zone_setup, submitted_path):
    setup, catalog = zone_setup

    before = setup.perform("status", {})
    setup.perform("save_zone", zone_values(domain="Example.COM.", credential_path_mode="standard", **submitted_path))

    template = "Instância de Teste/Serviço/Cloudflare:Zona:{domain}"
    assert before["zone_entry_path_template"] == template
    assert list(catalog.read()["zones"]) == ["example-com"]
    zone = catalog.read()["zones"]["example-com"]
    assert zone["domain"] == "example.com"
    assert zone["credential_entry_path"] == template.replace("{domain}", "example.com")


def test_standard_zone_edit_preserves_the_catalog_key_and_existing_hostname(zone_setup):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(alias="Zona_Norte", credential_entry_path="Credenciais/Zona antiga"))
    catalog.save("hostname", {"hostname": "app.example.com", "zone": "zona_norte", "confirm": True})

    setup.perform("save_zone", zone_values(alias="Zona_Norte", credential_path_mode="standard", revision=3))

    state = catalog.read()
    assert list(state["zones"]) == ["zona_norte"]
    assert state["zones"]["zona_norte"]["credential_entry_path"] == "Instância de Teste/Serviço/Cloudflare:Zona:example.com"
    assert state["hostnames"]["app.example.com"]["zone"] == "zona_norte"


def test_legacy_client_edit_keeps_a_zones_own_token_explicit(zone_setup):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(credential_source="zone", credential_path_mode="standard"))

    catalog.save("zone", zone_values(alias="example-com", revision=2, credential_entry_path="Zona/Outro token"))

    zone = catalog.read()["zones"]["example-com"]
    assert zone["credential_source"] == "zone"
    assert zone["credential_entry_path"] == "Zona/Outro token"


@pytest.mark.parametrize("entry", ["Integrações/DNS da zona", "/DNS da zona", r"Integrações\DNS da zona"])
def test_custom_zone_uses_selected_keepass_reference(zone_setup, entry):
    setup, catalog = zone_setup

    setup.perform("save_zone", zone_values(credential_path_mode="custom", credential_profile="alternate", credential_entry_path=entry))

    zone = catalog.read()["zones"]["example-com"]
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
        assert values == zone_values(alias="example-com", credential_entry_path="Instância de Teste/Serviço/Cloudflare:Zona:example.com")
        return {"revision": 2}

    monkeypatch.setattr(setup, "_call", call)
    assert setup.perform("save_zone", payload) == {"revision": 2}


def test_zone_domain_is_unique_even_with_legacy_alias_and_distinct_zone_id(zone_setup):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(alias="Zona_Norte", credential_entry_path=r"Legado\DNS"))

    with pytest.raises(web.TunnelError) as caught:
        setup.perform("save_zone", zone_values(domain="EXAMPLE.COM.", zone_id="c" * 32,
                                              revision=2, credential_path_mode="standard"))

    assert caught.value.code == "duplicate_zone_domain"
    assert list(catalog.read()["zones"]) == ["zona_norte"]
    assert catalog.read()["zones"]["zona_norte"]["credential_entry_path"] == r"Legado\DNS"


def test_zone_identity_change_checks_existing_miniapps_binding_even_without_hostname_record(zone_setup):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(alias="zona_norte", credential_entry_path="Legado/DNS"))
    publication = setup.configuration.path
    publication.parent.mkdir(parents=True)
    publication.write_text('schema_version = 1\ncatalog_zone_alias = "zona_norte"\n', encoding="utf-8")

    with pytest.raises(web.TunnelError) as caught:
        setup.perform("save_zone", zone_values(alias="zona_norte", domain="changed.example.com", revision=2,
                                              credential_path_mode="standard"))

    assert caught.value.code == "zone_in_use"
    assert catalog.read()["zones"]["zona_norte"]["domain"] == "example.com"


@pytest.mark.parametrize("domain", ["a-b.example.com", "x" * 63 + ".example.com"])
def test_zone_internal_key_falls_back_when_derived_key_collides_or_exceeds_limit(zone_setup, domain):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(alias="a-b-example-com", domain="a.b-example.com", credential_entry_path="Legado/DNS"))

    setup.perform("save_zone", zone_values(domain=domain, zone_id="c" * 32, revision=2, credential_path_mode="standard"))

    key = "zone-" + hashlib.sha256(domain.encode("ascii")).hexdigest()[:58]
    zones = catalog.read()["zones"]
    assert zones["a-b-example-com"]["domain"] == "a.b-example.com"
    assert zones[key]["domain"] == domain
    assert zones[key]["credential_entry_path"].endswith(f":Zona:{domain}")


@pytest.mark.parametrize("source", ["form", "saved", "account_entry", "account", "saved_account"])
def test_zone_access_uses_selected_entry_and_checks_zone_account_and_dns_read_without_saving(zone_setup, monkeypatch, source):
    setup, catalog = zone_setup
    payload = {name: value for name, value in zone_values(credential_path_mode="standard").items() if name != "confirm"}
    profile, path = "vault", "Instância de Teste/Serviço/Cloudflare:Zona:example.com"
    if source == "saved":
        profile, path = "zone_vault", "Existing/Zone"
        setup.perform("save_zone", zone_values(alias="legacy_zone", credential_profile=profile, credential_entry_path=path))
        payload = {"alias": "legacy_zone", "revision": 2}
    elif source == "account_entry":
        path = "Contas/Principal"
        payload.update(credential_path_mode="custom", credential_entry_path=path)
    elif source in {"account", "saved_account"}:
        payload = {"account": "principal", "zone_id": "b" * 32, "domain": "example.com", "revision": 1,
                   "credential_source": "account"}
        path = "Contas/Principal"
        if source == "saved_account":
            setup.perform("save_zone", {**payload, "confirm": True})
            assert catalog.read()["zones"]["example-com"] == {
                "alias": "example-com", "account": "principal", "domain": "example.com", "zone_id": "b" * 32,
                "credential_source": "account",
            }
            catalog.save_existing_account({"alias": "principal", "credential_profile": "alternate",
                                           "credential_entry_path": "Contas/Rotacionada"}, revision=2)
            profile, path = "alternate", "Contas/Rotacionada"
            payload = {"alias": "example-com", "revision": 3}
    calls = []

    def resolve(actual_profile, actual_path, field, *, diagnose_missing_entry):
        assert (actual_profile, actual_path, field) == (profile, path, "password")
        assert diagnose_missing_entry
        return "fixture-zone-token"

    def call(client, method, endpoint):
        assert client.token == "fixture-zone-token" and method == "GET"
        calls.append(endpoint)
        if endpoint == f"/zones/{'b' * 32}":
            return {"id": "b" * 32, "name": "example.com", "account": {"id": "a" * 32}}
        assert endpoint == f"/zones/{'b' * 32}/dns_records?per_page=1"
        return []

    monkeypatch.setattr(setup.configuration.credentials, "resolve", resolve)
    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", call)
    before = catalog.read()

    assert setup.perform("test_zone_credentials", payload) == {
        "authenticated": True, "domain": "example.com", "dns_read": True, "credential_fallback": False,
        "credential_source": "account" if source in {"account", "saved_account"} else "zone",
    }
    assert calls == [f"/zones/{'b' * 32}", f"/zones/{'b' * 32}/dns_records?per_page=1"]
    assert catalog.read() == before


def test_zone_access_refuses_wrong_cloudflare_account_before_dns_check(zone_setup, monkeypatch):
    setup, catalog = zone_setup
    payload = {name: value for name, value in zone_values(credential_path_mode="standard").items() if name != "confirm"}
    monkeypatch.setattr(setup.configuration.credentials, "resolve", lambda *_args, **_kwargs: "fixture-zone-token")

    def call(_client, method, endpoint):
        assert (method, endpoint) == ("GET", f"/zones/{'b' * 32}")
        return {"id": "b" * 32, "name": "example.com", "account": {"id": "c" * 32}}

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", call)
    with pytest.raises(web.TunnelError) as caught:
        setup.perform("test_zone_credentials", payload)

    assert caught.value.code == "zone_mismatch"
    assert not catalog.read()["zones"]


def test_zone_access_sanitizes_dns_permission_failures(zone_setup, monkeypatch):
    setup, catalog = zone_setup
    payload = {name: value for name, value in zone_values(credential_path_mode="standard").items() if name != "confirm"}
    token = "fixture-zone-token"
    monkeypatch.setattr(setup.configuration.credentials, "resolve", lambda *_args, **_kwargs: token)
    monkeypatch.setattr(web.ManagementCloudflareClient, "check_zone", lambda *_args: None)

    def denied(_client, zone_id):
        raise web.TunnelError("cloudflare_http_error", f"DNS denied for account {'a' * 32}, zone {zone_id}, token {token}")

    monkeypatch.setattr(web.ManagementCloudflareClient, "check_zone_dns", denied)
    with pytest.raises(web.TunnelError) as caught:
        setup.perform("test_zone_credentials", payload)

    assert caught.value.code == "cloudflare_http_error"
    assert all(value not in str(caught.value) for value in (token, "a" * 32, "b" * 32))
    assert not catalog.read()["zones"]


def test_zone_access_does_not_treat_incomplete_form_as_saved_row(zone_setup, monkeypatch):
    setup, _ = zone_setup
    setup.perform("save_zone", zone_values(alias="legacy_zone", credential_entry_path="Existing/Zone"))
    monkeypatch.setattr(setup.configuration.credentials, "resolve", lambda *_args: pytest.fail("Partial values must fail before KeePass."))

    with pytest.raises(web.TunnelError) as caught:
        setup.perform("test_zone_credentials", {"alias": "legacy_zone", "revision": 2, "credential_profile": "vault"})

    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize("editing", [False, True])
def test_zone_access_checks_draft_values_even_if_they_cannot_be_saved(zone_setup, monkeypatch, editing):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(credential_path_mode="standard"))
    catalog.save("hostname", {"hostname": "app.example.com", "zone": "example-com", "confirm": True})
    before = catalog.read()
    domain, zone_id = ("outra.example.org", "c" * 32) if editing else ("example.com", "b" * 32)
    payload = {"account": "principal", "domain": domain, "zone_id": zone_id,
               "credential_source": "account", "revision": before["revision"]}
    if editing:
        payload["alias"] = "example-com"

    def request(client, method, path):
        assert (client.token, method) == ("account-token", "GET")
        if path == f"/zones/{zone_id}":
            return {"id": zone_id, "name": domain, "account": {"id": "a" * 32}}
        assert path == f"/zones/{zone_id}/dns_records?per_page=1"
        return []

    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", request)
    monkeypatch.setattr(setup.configuration.credentials, "resolve", lambda *_args, **_kwargs: "account-token")
    assert setup.perform("test_zone_credentials", payload)["domain"] == domain
    with pytest.raises(web.TunnelError) as caught:
        setup.perform("save_zone", {**payload, "confirm": True})

    assert caught.value.code == ("zone_in_use" if editing else "duplicate_zone_domain")
    assert catalog.read() == before


@pytest.mark.parametrize(("source", "suffix", "vault_error", "expected_code"), [
    (None, "example.com", "entry_not_found", None),
    (None, "zona-legada", "entry_not_found", None),
    (None, "example.com", "secret_not_found", "secret_not_found"),
    (None, "example.com", "keepass_error", "keepass_error"),
    (None, "example.com", None, None),
    (None, "custom", "entry_not_found", "credential_entry_not_found"),
    ("zone", "example.com", "entry_not_found", "credential_entry_not_found"),
])
def test_saved_zone_only_falls_back_when_a_legacy_standard_entry_is_missing(zone_setup, monkeypatch,
                                                                          source, suffix, vault_error, expected_code):
    setup, catalog = zone_setup
    path = f"Instância de Teste/Serviço/Cloudflare:Zona:{suffix}"
    values = zone_values(alias="zona_legada", credential_entry_path=path)
    if source:
        values["credential_source"] = source
    catalog.save("zone", values)
    before = catalog.read()
    public_zone = setup.perform("status", {})["management"]["zones"][0]
    assert bool(public_zone.get("legacy_standard_credential")) == (source is None and suffix != "custom")
    assert public_zone.get("credential_source") == source
    calls = []

    def resolve(profile, entry, field, *, diagnose_missing_entry):
        assert (profile, field, diagnose_missing_entry) == ("vault", "password", True)
        calls.append(entry)
        if entry == path and vault_error:
            raise CredentialError(vault_error, "private KeePass output")
        return "zone-token" if entry == path else "account-token"

    def request(client, method, route):
        assert client.token == ("account-token" if vault_error else "zone-token") and method == "GET"
        if route == f"/zones/{'b' * 32}":
            return {"id": "b" * 32, "name": "example.com", "account": {"id": "a" * 32}}
        return []

    monkeypatch.setattr(setup.configuration.credentials, "resolve", resolve)
    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", request)
    payload = {"alias": "zona_legada", "revision": before["revision"]}
    if expected_code:
        with pytest.raises(web.TunnelError) as caught:
            setup.perform("test_zone_credentials", payload)
        assert caught.value.code == expected_code and "private KeePass output" not in str(caught.value)
        assert calls == [path]
    else:
        fallback = vault_error is not None
        result = setup.perform("test_zone_credentials", payload)
        assert result["credential_source"] == ("account" if fallback else "zone")
        assert result["credential_fallback"] is fallback
        assert calls == ([path, "Contas/Principal"] if fallback else [path])
    assert catalog.read() == before


@pytest.mark.parametrize(("vault_error", "code", "message"), [
    ("entry_not_found", "credential_entry_not_found", "Personalizar entrada"),
    ("secret_not_found", "secret_not_found", "campo Senha da entrada KeePass da zona está vazio"),
    ("entry_read_failed", "credential_entry_read_failed", "cofre KeePass abriu"),
    ("keepass_error", "keepass_error", "perfil, o arquivo e a senha mestra"),
])
def test_zone_access_reports_vault_cause_without_retrying_with_account_credential(zone_setup, monkeypatch, vault_error, code, message):
    setup, catalog = zone_setup
    payload = {name: value for name, value in zone_values(credential_path_mode="standard").items() if name != "confirm"}
    calls = []

    def resolve(profile, path, field, *, diagnose_missing_entry):
        calls.append((profile, path, field, diagnose_missing_entry))
        raise CredentialError(vault_error, "private stderr from KeePassXC")

    monkeypatch.setattr(setup.configuration.credentials, "resolve", resolve)
    monkeypatch.setattr(web.ManagementCloudflareClient, "_call", lambda *_args: pytest.fail("Cloudflare deve aguardar uma senha válida."))

    with pytest.raises(web.TunnelError) as caught:
        setup.perform("test_zone_credentials", payload)

    assert caught.value.code == code and message in str(caught.value)
    assert "private stderr" not in str(caught.value)
    assert calls == [("vault", "Instância de Teste/Serviço/Cloudflare:Zona:example.com", "password", True)]
    assert not catalog.read()["zones"]


def test_delete_zone_confirmed_removes_only_catalog_record(zone_setup, monkeypatch):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(credential_path_mode="standard"))
    monkeypatch.setattr(setup.configuration.credentials, "prepare_entry_removal", lambda *_args: pytest.fail("KeePass fica intacto."))
    monkeypatch.setattr(setup, "_call", lambda *_args: pytest.fail("A exclusão é local."))
    request = {"alias": "example-com", "revision": 2}

    assert catalog.status()["zones"][0]["can_delete"] is True

    with pytest.raises(web.TunnelError) as confirmation:
        setup.perform("delete_zone", request)
    assert confirmation.value.code == "confirmation_required"
    with pytest.raises(web.TunnelError) as stale:
        setup.perform("delete_zone", {**request, "confirm": True, "revision": 1})
    assert stale.value.code == "stale_config"
    with pytest.raises(web.TunnelError) as vault_request:
        setup.perform("delete_zone", {**request, "confirm": True, "delete_keepass": True})
    assert vault_request.value.code == "invalid_arguments"

    assert setup.perform("delete_zone", {**request, "confirm": True}) == {"alias": "example-com", "deleted": True}
    state = catalog.read()
    assert not state["zones"] and state["revision"] == 3 and "principal" in state["accounts"]


@pytest.mark.parametrize("dependency", ["hostname", "route", "miniapps", "legacy"])
def test_delete_zone_preserves_hostname_routes_and_integrated_publication(zone_setup, dependency):
    setup, catalog = zone_setup
    setup.perform("save_zone", zone_values(credential_path_mode="standard"))
    publication = setup.configuration.path
    if dependency == "hostname":
        catalog.save("hostname", {"hostname": "app.example.com", "zone": "example-com", "confirm": True})
    elif dependency == "route":
        with catalog.transaction(2) as state:
            state["routes"]["app.example.com"] = {"zone": "example-com"}
    elif dependency == "miniapps":
        publication.parent.mkdir(parents=True)
        publication.write_text('schema_version = 1\ncatalog_zone_alias = "example-com"\n', encoding="utf-8")
    else:
        legacy = publication.parent.parent / "mini-apps/tunnel.toml"
        legacy.parent.mkdir(parents=True)
        legacy.write_text(f'schema_version = 1\nzone_id = "{"B" * 32}"\n', encoding="utf-8")
    before = catalog.read()
    assert catalog.status()["zones"][0]["can_delete"] is False

    with pytest.raises(web.TunnelError) as caught:
        setup.perform("delete_zone", {"alias": "example-com", "revision": before["revision"], "confirm": True})

    assert caught.value.code == "zone_in_use"
    assert catalog.read() == before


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


def test_remote_tunnel_delete_check_explains_when_the_running_daemon_has_older_management(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    tunnel_id = "11111111-1111-4111-8111-111111111111"
    monkeypatch.setattr(setup, "_service", lambda name, start: {"name": name, "started": start})

    def call_rpc(method, payload):
        assert method == "cloudflare-management.prepare-delete-remote-tunnel"
        assert payload == {"account": "principal", "tunnel_id": tunnel_id}
        raise web.RpcError("Ação ou parâmetros inválidos para a gestão Cloudflare.", "invalid_arguments")

    monkeypatch.setattr(setup, "_call", call_rpc)

    with pytest.raises(web.TunnelError, match="Reinicie o daemon atualizado e clique novamente na lixeira") as caught:
        setup.perform("prepare_remote_tunnel_delete", {"account": "principal", "tunnel_id": tunnel_id})

    assert caught.value.code == "rpc_method_not_found"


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
    assert [(error["executable"], error["code"]) for error in offline["errors"]] == [(str(binary), "unverified_executable")]
    assert "Verificar caminho" in offline["errors"][0]["message"]
    verified = setup.perform("inspect_binary", {"path": str(binary)})
    assert verified["candidates"] == [{**candidate, "version": "2026.11.0", "verified": True, "selectable": True}]
    assert verified["errors"] == []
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


def test_status_inspects_selected_manual_versions_without_network(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    current = tmp_path / "current" / name
    previous = tmp_path / "previous" / name
    managed = setup._install_directory() / "versions" / "2026.12.1" / name
    _executable(current, b"external cloudflared")
    _executable(previous, b"external cloudflared older")
    _executable(managed, b"independent managed release")
    setup.configuration.configure_executable({"cloudflared_executable": str(current), "previous_executable": str(previous)})
    versions = {str(current): "2026.11.22", str(previous): "2026.10.5"}
    probed = []

    def run(command, *, timeout, **_kwargs):
        assert command[1:] == ["--version"] and timeout == 2
        probed.append(command[0])
        return SimpleNamespace(returncode=0, stdout=f"cloudflared version {versions[command[0]]}")

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", run)
    monkeypatch.setattr(web, "_official_release", lambda *_: pytest.fail("A abertura do painel não consulta releases."))

    before = setup.perform("status", {"inspect_versions": True})
    assert before["active_binary_version"] == "2026.11.22"
    assert before["binary_candidate_errors"] == []
    assert [(item["version"], item["active"], item["previous"], item["verified"]) for item in before["binary_candidates"]] == [
        ("2026.11.22", True, False, True), ("2026.10.5", False, True, True), ("2026.12.1", False, False, False),
    ]
    assert before["binary_candidates"][-1]["executable"] == str(managed)
    assert before["binary_candidates"][-1]["source"] == "managed" and before["binary_candidates"][-1]["selectable"]
    assert probed == [str(current), str(previous)]

    setup.configuration.configure_executable({"cloudflared_executable": str(previous), "previous_executable": str(current)})
    after = setup.perform("status", {"inspect_versions": True})
    assert after["active_binary_version"] == "2026.10.5"
    assert [item["version"] for item in after["binary_candidates"]] == ["2026.10.5", "2026.11.22", "2026.12.1"]


def test_status_explains_failed_version_launch_and_changed_checksum(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    current = tmp_path / "external" / name
    previous = setup._install_directory() / "versions" / "2026.11.1" / name
    _executable(current, b"external cloudflared")
    old_digest = _executable(previous, b"old verified bytes")
    _executable(previous, b"changed bytes")
    setup.configuration.configure_executable({"cloudflared_executable": str(current), "previous_executable": str(previous),
                                              "previous_version": "2026.11.1", "previous_digest": old_digest})

    def run(command, **_kwargs):
        assert command[0] == str(current)
        return SimpleNamespace(returncode=5, stdout="")

    monkeypatch.setattr("onmyoji_daemon.cloudflare_tunnel.installer.subprocess.run", run)

    status = setup.perform("status", {"inspect_versions": True})
    assert status["active_binary_version"] == ""
    assert all(item["version"] is None and not item["verified"] for item in status["binary_candidates"])
    assert [(error["executable"], error["code"]) for error in status["binary_candidate_errors"]] == [
        (str(current), "invalid_executable"), (str(previous), "checksum_mismatch"),
    ]
    assert "código 5" in status["binary_candidate_errors"][0]["message"]


def test_status_does_not_probe_untrusted_path_binary(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    binary = tmp_path / ("cloudflared.exe" if web.os.name == "nt" else "cloudflared")
    _executable(binary, b"untrusted from PATH")
    monkeypatch.setattr(web, "runtime_cloudflared_path", lambda executable, **_: str(binary))
    monkeypatch.setattr(web, "probe_cloudflared", lambda **_: pytest.fail("Executável desconhecido do PATH."))
    monkeypatch.setattr(web, "_official_release", lambda *_: pytest.fail("A abertura do painel não consulta releases."))

    status = setup.perform("status", {"inspect_versions": True})
    assert status["active_binary_version"] == ""
    assert not status["binary_candidates"][0]["selectable"]
    assert [(error["executable"], error["code"]) for error in status["binary_candidate_errors"]] == [(str(binary), "unverified_executable")]


@pytest.mark.parametrize("matching_path", [True, False])
def test_status_reads_version_only_for_path_selected_by_daemon(tmp_path, monkeypatch, matching_path):
    setup = web.CloudflareWebSetup(tmp_path)
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    daemon_binary = tmp_path / "daemon-path" / name
    web_binary = tmp_path / "web-path" / name
    _executable(daemon_binary, b"cloudflared in the daemon PATH")
    _executable(web_binary, b"untrusted from the web PATH")
    monkeypatch.setattr(web, "runtime_cloudflared_path", lambda executable, **_: str(web_binary))
    monkeypatch.setattr(web, "probe_cloudflared", lambda *_, **__: pytest.fail("A sonda usa o ambiente do Supervisor."))
    calls = []

    def call(method, payload=None, **kwargs):
        if method == "ping":
            return {"state": "running"}
        if method == "status":
            return {"state": "stopped"}
        if method == "cloudflare-tunnel.executable-inventory":
            return {"resolved": str(daemon_binary), "paths": [str(web_binary), str(daemon_binary)]}
        if method == "cloudflare-tunnel.executable-version":
            calls.append((payload, kwargs["timeout"]))
            return {"executable": str(daemon_binary if matching_path else web_binary), "version": "2026.12.2"}
        pytest.fail(f"RPC inesperada: {method}")

    monkeypatch.setattr(setup, "_call", call)
    result = setup.perform("status", {"inspect_versions": True})
    assert calls == [(None, 3)]
    assert result["active_binary"] == str(daemon_binary)
    candidate, = result["binary_candidates"]
    assert candidate["active"] and not candidate["selectable"] and candidate["source"] == "system"
    if matching_path:
        assert candidate["version"] == result["active_binary_version"] == "2026.12.2"
        assert result["binary_candidate_errors"] == []
    else:
        assert candidate["version"] is None and result["active_binary_version"] == ""
        assert result["binary_candidate_errors"][0]["code"] == "unverified_executable"


def test_status_and_selection_reuse_verified_metadata_for_updated_path_binary(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    active = tmp_path / "path" / name
    other = tmp_path / "other" / name
    digest = _executable(active, b"official external update")
    _executable(other, b"official external update")
    settings = {"cloudflared_executable": "cloudflared", "verified_external_executable": str(active),
                "verified_external_version": "2026.12.3", "verified_external_digest": digest}
    monkeypatch.setattr(setup.configuration, "settings", lambda: settings)
    monkeypatch.setattr(web, "runtime_cloudflared_path", lambda executable, **_: str(active))
    monkeypatch.setattr(web, "_trusted_system_binary", lambda path: False)
    monkeypatch.setattr(web, "probe_cloudflared", lambda *_, **__: pytest.fail("Os bytes oficiais já foram verificados."))
    monkeypatch.setattr(web, "_official_release", lambda *_: pytest.fail("Os metadados verificados são locais."))
    queued = []
    monkeypatch.setattr(setup, "_binary_operation", lambda action, params: queued.append((action, params)) or {"state": "queued"})

    status = setup.perform("status", {"inspect_versions": True})
    assert status["active_binary_version"] == "2026.12.3"
    assert status["active_binary_source"] == "system" and not status["managed_installed"]
    assert status["binary_candidates"] == [{"executable": str(active), "version": "2026.12.3", "source": "system",
                                             "verified": True, "selectable": True, "active": True, "previous": False}]
    assert status["binary_candidate_errors"] == []

    assert setup.perform("use_binary", {"path": str(active), "confirm": True}) == {"state": "queued"}
    assert queued == [("use-cloudflared", {"executable": str(active), "confirm": True,
                                         "expected_version": "2026.12.3", "expected_digest": digest})]
    inspection = setup.perform("inspect_binary", {"path": str(other), "online": False})
    assert inspection["candidates"] == [{"executable": str(other), "version": None, "source": "manual",
                                         "verified": False, "selectable": False, "active": False, "previous": False}]


@pytest.mark.parametrize("legacy", [False, True])
def test_status_reads_current_external_version_after_manual_replacement(tmp_path, monkeypatch, legacy):
    setup = web.CloudflareWebSetup(tmp_path)
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    binary = tmp_path / "external" / name
    previous_digest = _executable(binary, b"formerly verified bytes")
    _executable(binary, b"new installation selected locally")
    settings = {"cloudflared_executable": str(binary)}
    if legacy:
        settings.update(managed_version="2026.11.2", managed_digest=previous_digest)
    else:
        settings.update(verified_external_executable=str(binary), verified_external_version="2026.11.2",
                        verified_external_digest=previous_digest)
    monkeypatch.setattr(setup.configuration, "settings", lambda: settings)
    monkeypatch.setattr(web, "_trusted_system_binary", lambda path: False)
    monkeypatch.setattr(web, "probe_cloudflared", lambda path, **kwargs: {"executable": str(path), "version": "2026.12.6"})
    monkeypatch.setattr(web, "_official_release", lambda *_: pytest.fail("A seleção manual já está cadastrada."))
    queued = []
    monkeypatch.setattr(setup, "_binary_operation", lambda action, params: queued.append((action, params)) or {"state": "queued"})

    status = setup.perform("status", {"inspect_versions": True})
    assert status["active_binary_version"] == "2026.12.6"
    assert status["active_binary_source"] == "manual" and not status["managed_installed"]
    assert status["binary_candidates"] == [{"executable": str(binary), "version": "2026.12.6", "source": "manual",
                                             "verified": True, "selectable": True, "active": True, "previous": False}]
    assert status["binary_candidate_errors"] == []
    assert setup.perform("use_binary", {"path": str(binary), "confirm": True}) == {"state": "queued"}
    assert queued == [("use-cloudflared", {"executable": str(binary), "confirm": True})]


@pytest.mark.parametrize("daemon_running", [False, True])
def test_stale_external_path_metadata_uses_only_an_authorized_supervisor_probe(tmp_path, monkeypatch, daemon_running):
    setup = web.CloudflareWebSetup(tmp_path)
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    binary = tmp_path / "path" / name
    outdated_digest = _executable(binary, b"previous verified installation")
    _executable(binary, b"changed external installation")
    settings = {"cloudflared_executable": "cloudflared", "verified_external_executable": str(binary),
                "verified_external_version": "2026.11.2", "verified_external_digest": outdated_digest}
    monkeypatch.setattr(setup.configuration, "settings", lambda: settings)
    monkeypatch.setattr(web, "runtime_cloudflared_path", lambda executable, **_: str(binary))
    monkeypatch.setattr(web, "_trusted_system_binary", lambda path: False)
    monkeypatch.setattr(web, "probe_cloudflared", lambda *_, **__: pytest.fail("O painel não executa arquivo do PATH arbitrário."))

    def call(method, payload=None, **kwargs):
        if method == "ping":
            return {"state": "running" if daemon_running else "stopped"}
        if method == "status":
            return {"state": "stopped"}
        if method == "cloudflare-tunnel.executable-inventory":
            return {"resolved": str(binary)}
        if method == "cloudflare-tunnel.executable-version":
            assert daemon_running and payload is None
            return {"executable": str(binary), "version": "2026.12.6"}
        pytest.fail(f"RPC inesperada: {method}")

    monkeypatch.setattr(setup, "_call", call)
    status = setup.perform("status", {"inspect_versions": True})
    assert not status["binary_candidates"][0]["selectable"]
    if daemon_running:
        assert status["active_binary_version"] == "2026.12.6"
        assert status["binary_candidate_errors"] == []
    else:
        assert status["active_binary_version"] == ""
        assert status["binary_candidate_errors"][0]["code"] == "checksum_mismatch"


def test_status_rejects_non_boolean_version_inspection(tmp_path):
    setup = web.CloudflareWebSetup(tmp_path)
    with pytest.raises(web.TunnelError) as error:
        setup.perform("status", {"inspect_versions": "true"})
    assert error.value.code == "invalid_arguments"


def test_uninstall_managed_binary_offline_preserves_external_selection(tmp_path):
    setup = web.CloudflareWebSetup(tmp_path)
    managed = setup._install_directory() / "versions" / "2026.11.2" / ("cloudflared.exe" if web.os.name == "nt" else "cloudflared")
    external = tmp_path / "external" / managed.name
    _executable(managed, b"managed executable")
    _executable(external, b"external executable")
    setup.configuration.configure_executable({"cloudflared_executable": str(external)})

    status = setup.perform("status", {})
    assert status["managed_installed"] and not status["managed_uninstall_blocked"]
    assert status["active_binary"] == str(external)
    with pytest.raises(web.TunnelError) as error:
        setup.perform("uninstall_binary", {"confirm": True, "path": str(external)})
    assert error.value.code == "invalid_arguments"

    assert setup.perform("uninstall_binary", {"confirm": True}) == {"status": "uninstalled"}
    assert not setup.perform("status", {})["managed_installed"]
    assert not managed.exists()
    assert external.read_bytes() == b"external executable"


@pytest.mark.parametrize("connector_running", [True, False])
def test_uninstall_managed_binary_keeps_stopped_service_stopped(tmp_path, monkeypatch, connector_running):
    setup = web.CloudflareWebSetup(tmp_path)
    managed = setup._install_directory() / "versions" / "2026.11.2" / ("cloudflared.exe" if web.os.name == "nt" else "cloudflared")
    _executable(managed, b"managed executable")
    setup.configuration.configure_executable({"cloudflared_executable": str(managed)})

    def call(method, payload=None):
        if method == "status":
            assert payload == {"service": "cloudflare-tunnel"}
            return {"state": "stopped", "pid": None}
        if method == "cloudflare-management.status":
            return {"tunnels": [{"running": connector_running, "executable": str(managed)}]}
        pytest.fail(f"unexpected RPC while removing a stopped service's executable: {method}")

    monkeypatch.setattr(setup, "_call", call)
    if connector_running:
        with pytest.raises(web.TunnelError) as error:
            setup.perform("uninstall_binary", {"confirm": True})
        assert error.value.code == "executable_in_use"
        assert managed.exists()
    else:
        assert setup.perform("uninstall_binary", {"confirm": True}) == {"status": "uninstalled"}
        assert not managed.exists()


@pytest.mark.parametrize("selection_changed", [False, True])
def test_update_with_tunnel_stopped_resolves_supervisor_selection_without_starting_it(tmp_path, monkeypatch, selection_changed):
    setup = web.CloudflareWebSetup(tmp_path)
    name = "cloudflared.exe" if web.os.name == "nt" else "cloudflared"
    daemon_path = tmp_path / "daemon-path" / name
    web_path = tmp_path / "web-path" / name
    managed = setup._install_directory() / "versions" / "2026.11.2" / name
    _executable(daemon_path, b"daemon selection")
    _executable(web_path, b"web installation")
    _executable(managed, b"managed installation")
    monkeypatch.setattr(web, "_active_binary", lambda settings, root: str(web_path))
    runtime = {"resolved": str(daemon_path), "paths": [str(daemon_path)]}
    released = []

    def call(method, payload=None, **kwargs):
        if method == "ping":
            return {"state": "running"}
        if method == "status":
            return {"state": "stopped", "pid": None}
        if method == "cloudflare-tunnel.executable-inventory":
            return runtime
        if method == "cloudflare-management.release-executable":
            released.append(payload)
            return {"released": True}
        pytest.fail(f"unexpected RPC while updating a stopped service's executable: {method}")

    def update(installer, confirm, executable, *, before_replace):
        assert confirm and executable == str(daemon_path)
        if selection_changed:
            runtime["resolved"] = str(web_path)
        before_replace()
        daemon_path.write_bytes(b"updated daemon selection")
        return {"status": "updated", "executable": executable, "version": "2026.12.1"}

    monkeypatch.setattr(setup, "_call", call)
    monkeypatch.setattr(web.CloudflaredInstaller, "update_external", update)
    status = setup.perform("status", {})
    assert status["active_binary"] == str(daemon_path) and status["managed_installed"]
    payload = {"confirm": True, "binary_revision": status["active_binary_revision"]}

    if selection_changed:
        with pytest.raises(web.TunnelError) as error:
            setup.perform("update_binary", payload)
        assert error.value.code == "stale_binary_selection"
        assert not released and daemon_path.read_bytes() == b"daemon selection"
    else:
        assert setup.perform("update_binary", payload)["status"] == "updated"
        assert released == [{"confirm": True, "executable": str(daemon_path)}]
        assert daemon_path.read_bytes() == b"updated daemon selection"
    assert web_path.read_bytes() == b"web installation"
    assert managed.read_bytes() == b"managed installation"


def test_update_requires_confirmation_and_delegates_without_a_client_path(tmp_path, monkeypatch):
    setup = web.CloudflareWebSetup(tmp_path)
    payload = {"confirm": True, "binary_revision": "a" * 64}
    for bad_payload, code in [({"binary_revision": "a" * 64}, "confirmation_required"),
                              ({**payload, "path": str(tmp_path / "other")}, "invalid_arguments"),
                              ({**payload, "binary_revision": "wrong"}, "invalid_arguments")]:
        with pytest.raises(web.TunnelError) as error:
            setup.perform("update_binary", bad_payload)
        assert error.value.code == code

    monkeypatch.setattr(setup, "_update_service_status", lambda: {"state": "running"})

    def start(action, params):
        assert action == "update-active-cloudflared" and params == payload
        return {"state": "queued"}

    monkeypatch.setattr(setup, "_started_operation", start)
    assert setup.perform("update_binary", payload) == {"state": "queued"}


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
    monkeypatch.setattr(web, "probe_cloudflared", lambda path, **_: {"version": "2026.10.1", "executable": str(path)}
                        if path == system else pytest.fail("O inventário não deve executar versões com digest registrado ou desconhecidas."))

    inventory = setup.perform("inspect_binary", {"path": "", "online": False})
    assert inventory["path"] == ""
    current, prior, historical, installed = inventory["candidates"]
    assert current == {"executable": str(active), "source": "managed", "version": "2026.11.2", "verified": True,
                       "selectable": True, "active": True, "previous": False}
    assert prior["executable"] == str(previous) and prior["previous"] and prior["verified"]
    assert historical["executable"] == str(older) and historical["version"] == "2026.11.0" and historical["selectable"] and not historical["verified"]
    assert inventory["errors"] == []
    assert installed["executable"] == str(system) and installed["source"] == "system" and installed["version"] == "2026.10.1"
    status = setup.perform("status", {})
    assert [(item["executable"], item["version"]) for item in status["binary_candidates"]] == [(str(active), "2026.11.2"), (str(previous), "2026.11.1")]
    opening = setup.perform("status", {"inspect_versions": True})
    assert opening["binary_candidates"] == [current, prior, historical]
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
