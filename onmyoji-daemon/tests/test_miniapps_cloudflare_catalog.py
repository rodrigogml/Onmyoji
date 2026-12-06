"""Vínculo das Mini Apps com os recursos Cloudflare autorizados pela instância."""
import io
import json
from types import SimpleNamespace

from aiohttp import web as aiohttp_web
from multidict import CIMultiDict
import pytest

from onmyoji_daemon.cloudflare_tunnel.client import CloudflareClient
from onmyoji_daemon.cloudflare_tunnel.configuration import TunnelDefinition
from onmyoji_daemon.cloudflare_tunnel.exception import TunnelError
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog, cloudflare_keepass_entry_path
from onmyoji_daemon.cloudflare_tunnel.service import TunnelService
from onmyoji_daemon.cloudflare_tunnel.web import CloudflareWebSetup
from onmyoji_daemon.gateway.service import PublicGateway
from onmyoji_daemon.mcp.credentials import CredentialError


@pytest.fixture
def publication(tmp_path, monkeypatch):
    catalog = CloudflareManagementCatalog(tmp_path)
    catalog.save("account", {"alias": "empresa", "account_id": "a" * 32, "credential_profile": "conta",
                             "credential_entry_path": "Shikigami/Serviço/Cloudflare:Conta:empresa", "confirm": True})
    catalog.save("zone", {"alias": "portal", "account": "empresa", "zone_id": "b" * 32, "domain": "example.com",
                          "credential_profile": "zona", "credential_entry_path": "Shikigami/MCP/Cloudflare:Zona:portal", "confirm": True})
    catalog.save("hostname", {"hostname": "apps.example.com", "zone": "portal", "confirm": True})
    catalog.save("hostname", {"hostname": "new.example.com", "zone": "portal", "confirm": True})
    setup = CloudflareWebSetup(tmp_path)
    checked = []
    monkeypatch.setattr(setup.configuration.credentials, "password_exists", lambda profile, entry: checked.append((profile, entry)) or True)
    return setup, checked


@pytest.mark.parametrize("status_action", ["status", "miniapps_status"])
def test_link_catalog_hostname_preserves_separate_vault_references(publication, status_action):
    setup, checked = publication
    status = setup.perform(status_action, {})
    assert status["miniapps_zones"] == [{"alias": "portal", "account": "empresa", "domain": "example.com"}]
    assert status["miniapps_hostnames"][0] == {"hostname": "apps.example.com", "zone": "portal"}

    setup.perform("miniapps_bind", {"zone_alias": "portal", "hostname": "apps.example.com", "revision": status["revision"], "confirm": True})

    actual = setup.configuration.settings()
    assert actual["account_id"] == "a" * 32
    assert actual["zone_id"] == "b" * 32
    assert actual["hostname"] == "apps.example.com"
    assert actual["catalog_zone_alias"] == "portal"
    assert actual["publication_scope"] == "mini-apps"
    assert actual["credential_profile"] == "conta"
    assert actual["dns_credential_profile"] == "zona"
    assert checked == [("conta", "Shikigami/Serviço/Cloudflare:Conta:empresa"), ("zona", "Shikigami/MCP/Cloudflare:Zona:portal")]


@pytest.mark.parametrize("legacy", [False, True])
def test_link_and_runtime_use_the_account_token_with_its_current_catalog_reference(publication, monkeypatch, legacy):
    setup, checked = publication
    catalog = CloudflareManagementCatalog(setup.root)
    account_entry = "Shikigami/Serviço/Cloudflare:Conta:empresa"
    default_zone_entry = cloudflare_keepass_entry_path(setup.root, "Zona", "example.com")
    source = ({"credential_profile": "zona", "credential_entry_path": default_zone_entry} if legacy
              else {"credential_source": "account"})
    catalog.save("zone", {"alias": "portal", "account": "empresa", "zone_id": "b" * 32,
                          "domain": "example.com", "confirm": True, **source})
    lookups = []

    def resolve(profile, entry, field, *, diagnose_missing_entry=False):
        assert field == "password"
        lookups.append((profile, entry))
        if entry == default_zone_entry:
            assert diagnose_missing_entry
            raise CredentialError("entry_not_found", "Entrada legada ausente.")
        return "new-token" if profile == "conta-nova" else "initial-token"

    monkeypatch.setattr(setup.configuration.credentials, "resolve", resolve)
    status = setup.perform("miniapps_status", {})
    setup.perform("miniapps_bind", {"zone_alias": "portal", "hostname": "apps.example.com",
                                  "revision": status["revision"], "confirm": True})
    assert checked == [("conta", account_entry)]
    assert lookups == ([("zona", default_zone_entry), ("conta", account_entry)] if legacy else [])

    with catalog.transaction() as state:
        state["accounts"]["empresa"].update(credential_profile="conta-nova", credential_entry_path="Outros/Empresa")
    service = TunnelService(setup.root, setup.configuration.path.parent, setup.configuration.credentials)
    try:
        actual = setup.configuration.settings()
        assert actual["dns_credential_entry_path"] == (default_zone_entry if legacy else account_entry)
        client = service._client(actual)
        assert (client.token, client.dns_token) == ("new-token", "new-token")
        expected = [("conta-nova", "Outros/Empresa")]
        if legacy:
            expected.append(("zona", default_zone_entry))
        assert lookups[-len(expected):] == expected
    finally:
        service.close()


def test_link_cannot_change_existing_publication_url(publication):
    setup, _ = publication
    setup.configuration.configure({"account_id": "a" * 32, "zone_id": "b" * 32, "hostname": "apps.example.com",
                                   "credential_profile": "legado", "credential_entry_path": "legacy",
                                   "tunnel_id": "4dd04348-065d-40fb-81e2-38e2677abe19"})
    status = setup.perform("miniapps_status", {})

    with pytest.raises(TunnelError) as error:
        setup.perform("miniapps_bind", {"zone_alias": "portal", "hostname": "new.example.com", "revision": status["revision"], "confirm": True})
    assert error.value.code == "publication_migration_required"

    setup.perform("miniapps_bind", {"zone_alias": "portal", "hostname": "apps.example.com", "revision": status["revision"], "confirm": True})
    saved = setup.configuration.settings()
    assert saved["hostname"] == "apps.example.com"
    assert saved["publication_scope"] == "gateway"
    assert saved["tunnel_id"] == "4dd04348-065d-40fb-81e2-38e2677abe19"
    with pytest.raises(TunnelError):
        setup.configuration.configure({"hostname": "new.example.com"})


def test_miniapps_can_register_hostname_with_current_revision(publication):
    setup, _ = publication
    catalog = CloudflareManagementCatalog(setup.root)
    values = {"zone_alias": "portal", "hostname": "another.example.com", "confirm": True, "register_hostname": True}
    with pytest.raises(TunnelError) as error:
        setup.perform("miniapps_bind", {**values, "revision": "0" * 64})
    assert error.value.code == "stale_config"
    assert "another.example.com" not in catalog.read()["hostnames"]

    setup.perform("miniapps_bind", {**values, "revision": setup.perform("miniapps_status", {})["revision"]})
    assert catalog.read()["hostnames"]["another.example.com"]["zone"] == "portal"
    assert setup.configuration.settings()["hostname"] == "another.example.com"


def test_link_refuses_hostname_already_used_by_external_route(publication):
    setup, _ = publication
    catalog = CloudflareManagementCatalog(setup.root)
    with catalog.transaction() as state:
        state["routes"]["apps.example.com"] = {"hostname": "apps.example.com", "zone": "portal", "tunnel": "externo"}
    status = setup.perform("miniapps_status", {})
    assert [item["hostname"] for item in status["miniapps_hostnames"]] == ["new.example.com"]

    with pytest.raises(TunnelError) as failure:
        setup.perform("miniapps_bind", {"zone_alias": "portal", "hostname": "apps.example.com", "revision": status["revision"], "confirm": True})
    assert failure.value.code == "hostname_in_use"
    assert not setup.configuration.path.exists()


def test_link_refuses_hostname_reserved_by_a_locally_registered_tunnel(publication):
    setup, checked = publication
    catalog = CloudflareManagementCatalog(setup.root)
    catalog.register_tunnel({"hostname_label": "apps", "zone": "portal", "destination_type": "instance",
                             "revision": catalog.read()["revision"], "confirm": True})
    status = setup.perform("miniapps_status", {})
    assert [item["hostname"] for item in status["miniapps_hostnames"]] == ["new.example.com"]
    with pytest.raises(TunnelError) as failure:
        setup.perform("miniapps_bind", {"zone_alias": "portal", "hostname": "apps.example.com", "revision": status["revision"], "confirm": True})
    assert failure.value.code == "hostname_in_use"
    assert not setup.configuration.path.exists() and not checked


def test_gateway_scope_enforces_host_and_prefix_without_forwarded_headers(tmp_path):
    gateway = PublicGateway(tmp_path, tmp_path / "configs" / "daemon" / "services" / "gateway", "private", http_port=39390)
    try:
        gateway.context({"public_origin": "https://apps.example.com", "tunnel": {"publication_scope": "mini-apps"}})

        def request(host):
            return SimpleNamespace(headers=CIMultiDict({"Host": host, "X-Forwarded-Host": "apps.example.com"}))

        for host in ("apps.example.com", "APPS.Example.com:443", "localhost:39390"):
            for prefix in ("a", "oauth"):
                gateway._authorize_publication(request(host), prefix)
        with pytest.raises(aiohttp_web.HTTPNotFound):
            gateway._authorize_publication(request("external.example.com"), "a")
        with pytest.raises(aiohttp_web.HTTPNotFound):
            gateway._authorize_publication(request("apps.example.com"), "events")
        with pytest.raises(aiohttp_web.HTTPNotFound):
            gateway._authorize_publication(request("localhost:39390"), "events")

        gateway.context({"public_origin": "https://apps.example.com", "tunnel": {}})
        gateway._authorize_publication(request("localhost:39390"), "events")
    finally:
        gateway.close()


def test_split_client_routes_credentials_and_verifies_zone_account(monkeypatch):
    headers = []

    def response(request, timeout):
        headers.append(request.get_header("Authorization"))
        value = {"name": "example.com", "account": {"id": "wrong"}} if "/zones/" in request.full_url else []
        return io.BytesIO(json.dumps({"success": True, "result": value}).encode())

    monkeypatch.setattr("urllib.request.urlopen", response)
    client = CloudflareClient("tunnel-admin", dns_token="zone-admin")
    definition = TunnelDefinition("expected", "zone", "apps.example.com")

    with pytest.raises(TunnelError) as error:
        client.validate_zone_hostname(definition)
    assert error.value.code == "zone_account_mismatch"
    assert client.named_tunnels(definition) == []
    assert headers == ["Bearer zone-admin", "Bearer tunnel-admin"]
