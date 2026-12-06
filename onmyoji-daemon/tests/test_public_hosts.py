"""Contratos locais do cadastro, resolução e importação de hosts."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import socket

import pytest

from onmyoji_daemon import cli
from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog
from onmyoji_daemon.public_hosts.exception import PublicHostError
from onmyoji_daemon.public_hosts.migration import apply_import, preview_import
from onmyoji_daemon.setup_initial import initial_installation_lock
from onmyoji_daemon.web_panel_hosts import panel_hosts_path


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _panel_tunnel(root: Path, *, hostname: str = "akuma.example.com", enabled: bool = True,
                  provisioned: bool = True) -> CloudflareManagementCatalog:
    tunnels = CloudflareManagementCatalog(root)
    with tunnels.transaction() as state:
        state["tunnels"]["akuma"] = {
            "hostname": hostname, "destination_type": "instance", "enabled": enabled,
            "configuration_pending": not provisioned, "tunnel_id": "fixture-tunnel" if provisioned else "",
        }
    return tunnels


@pytest.mark.parametrize(("entered", "origin"), [
    ("https://AKUMA.example.com.:443/", "https://akuma.example.com"),
    ("https://192.0.2.10:8443", "https://192.0.2.10:8443"),
    ("https://[2001:0db8::1]:443", "https://[2001:db8::1]"),
])
def test_direct_addresses_resolve_without_cloudflare(tmp_path, entered, origin):
    catalog = PublicHostCatalog(tmp_path)
    cloudflare = CloudflareManagementCatalog(tmp_path).path
    cloudflare.parent.mkdir(parents=True)
    cloudflare.write_text("{", encoding="utf-8")

    assert catalog.read() == {"schema_version": 1, "revision": 0, "hosts": {}, "bindings": {}}
    assert catalog.resolve("mini-apps")["state"] == "unbound"
    assert catalog.save("painel", 0, origin=entered)["origin"] == origin
    assert catalog.inspect("painel") == {
        "alias": "painel", "origin": origin, "access": {"type": "direct"},
        "revision": 1, "state": "configured", "reachability": "unverified",
    }
    assert catalog.save("painel", 1, origin=origin)["revision"] == 1
    with pytest.raises(PublicHostError, match="já está cadastrado no host painel") as duplicate:
        catalog.save("duplicado", 1, origin=entered)
    assert duplicate.value.code == "duplicate_origin"
    with pytest.raises(PublicHostError) as changed:
        catalog.save("painel", 1, origin="https://outro.example.com")
    assert changed.value.code == "origin_changed"
    assert catalog.read()["revision"] == 1


@pytest.mark.parametrize("origin", [
    "", "http://akuma.example.com", "https://user:password@akuma.example.com",
    "https://akuma.example.com/oauth", "https://akuma.example.com:0", "https://akuma.example.com:65536",
    "https://[fe80::1%25eth0]", "https://akuma.example.com#fragment", "https://akuma.example.com?query",
    "https://painel inválido.example.com", "https://-painel.example.com",
])
def test_invalid_direct_address_is_rejected_before_writing(tmp_path, origin):
    catalog = PublicHostCatalog(tmp_path)
    with pytest.raises(PublicHostError) as error:
        catalog.save("painel", 0, origin=origin)
    assert error.value.code == "invalid_origin"
    assert not catalog.path.exists()


def test_default_and_item_override_are_independent_per_service(tmp_path):
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("padrao", 0, origin="https://akuma.example.com")
    _panel_tunnel(tmp_path, hostname="apps.example.com", enabled=False, provisioned=False)
    catalog.save("akuma", 1, tunnel="akuma")
    catalog.bind("mini-apps", 2, host="padrao")
    catalog.bind("callbacks", 3, host="akuma")
    catalog.bind("mini-apps", 4, host="akuma", item="financeiro")

    selected = catalog.resolve("mini-apps", "financeiro")
    assert (selected["alias"], selected["selection"], selected["reason_code"]) == ("akuma", "override", "tunnel_disabled")
    assert catalog.resolve("mini-apps", "agenda")["alias"] == "padrao"
    assert catalog.resolve("callbacks")["alias"] == "akuma"
    assert catalog.resolve("webhooks")["state"] == "unbound"

    assert catalog.bind("mini-apps", 5, host=None, item="financeiro")["revision"] == 6
    assert catalog.resolve("mini-apps", "financeiro")["selection"] == "default"
    assert catalog.bind("mini-apps", 6, host=None)["revision"] == 7
    assert catalog.bind("mini-apps", 7, host=None)["revision"] == 7
    assert catalog.resolve("mini-apps")["state"] == "unbound"
    assert catalog.resolve("callbacks")["selection"] == "default"


def test_tunnel_route_change_preserves_the_approved_origin(tmp_path):
    tunnels = _panel_tunnel(tmp_path, provisioned=False)
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("akuma", 0, tunnel="akuma", route="AKUMA.EXAMPLE.COM.")
    assert catalog.inspect("akuma")["reason_code"] == "tunnel_not_provisioned"
    with tunnels.transaction() as state:
        state["tunnels"]["akuma"].update(tunnel_id="configured", configuration_pending=False)
    assert catalog.inspect("akuma")["state"] == "configured"
    with tunnels.transaction() as state:
        state["tunnels"]["akuma"]["hostname"] = "novo.example.com"
    inspection = catalog.inspect("akuma")
    assert inspection["origin"] == "https://akuma.example.com"
    assert inspection["reason_code"] == "tunnel_route_changed"
    with tunnels.transaction() as state:
        state["tunnels"]["akuma"].pop("hostname")
    assert catalog.inspect("akuma")["reason_code"] == "tunnel_route_missing"
    with tunnels.transaction() as state:
        state["tunnels"].clear()
    assert catalog.inspect("akuma")["reason_code"] == "tunnel_not_found"
    tunnels.path.write_text("{", encoding="utf-8")
    assert catalog.inspect("akuma")["reason_code"] == "tunnel_catalog_unavailable"


def test_renaming_direct_host_keeps_origin_and_every_service_reference(tmp_path):
    catalog = PublicHostCatalog(tmp_path)
    host = catalog.save("antigo", 0, origin="https://akuma.example.com")
    catalog.save("reservado", 1, origin="https://outro.example.com")
    with catalog.transaction(2) as state:
        state["bindings"] = {
            "web-ui": {"hosts": ["reservado", "antigo"]},
            "mini-apps": {"preferred_host": "antigo", "overrides": {"agenda": "reservado", "financeiro": "antigo"}},
        }
    before = catalog.read()
    for current, new, revision, code in (
        ("antigo", None, 3, "invalid_alias"),
        ("antigo", "a" * 65, 3, "invalid_alias_length"),
        ("antigo", "reservado", 3, "duplicate_alias"),
        ("antigo", "novo", 2, "stale_revision"),
        ("ausente", "novo", 3, "host_not_found"),
    ):
        with pytest.raises(PublicHostError) as error:
            catalog.rename(current, new, revision)
        assert error.value.code == code
    assert catalog.read() == before
    assert catalog.rename("antigo", "antigo", 3)["revision"] == 3

    assert catalog.rename("antigo", "novo", 3) == {**host, "alias": "novo", "revision": 4}
    assert catalog.resolve("mini-apps")["alias"] == "novo"
    assert catalog.resolve("mini-apps", "financeiro")["alias"] == "novo"
    assert catalog.resolve("mini-apps", "agenda")["alias"] == "reservado"
    assert catalog.read()["bindings"]["web-ui"]["hosts"] == ["reservado", "novo"]
    assert set(catalog.read()["hosts"]) == {"novo", "reservado"}


def test_tunnel_link_requires_its_own_alias_and_rejects_a_second_legacy_link(tmp_path):
    _panel_tunnel(tmp_path, hostname="novo.example.com")
    catalog = PublicHostCatalog(tmp_path)
    with pytest.raises(PublicHostError, match=r"próprio túnel \(akuma\)") as mismatch:
        catalog.save("outro-alias", 0, tunnel="akuma")
    assert mismatch.value.code == "tunnel_alias_mismatch"
    assert not catalog.path.exists()

    _write_json(catalog.path, {"schema_version": 1, "revision": 8, "bindings": {}, "hosts": {"legado": {
        "origin": "https://antigo.example.com",
        "access": {"type": "tunnel", "tunnel_alias": "akuma", "route": "antigo.example.com"},
    }}})
    before = catalog.read()
    with pytest.raises(PublicHostError, match="já está vinculado ao host legado") as duplicate:
        catalog.save("akuma", 8, tunnel="akuma")
    assert duplicate.value.code == "duplicate_tunnel"
    with pytest.raises(PublicHostError, match="não pode ser editado") as read_only:
        catalog.rename("legado", "outro-alias", 8)
    assert read_only.value.code == "tunnel_alias_read_only"
    assert catalog.read() == before


def test_deleting_host_checks_service_references_and_keeps_tunnel(tmp_path):
    tunnels = _panel_tunnel(tmp_path)
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("akuma", 0, tunnel="akuma")
    with catalog.transaction(1) as state:
        state["bindings"] = {
            "web-ui": {"hosts": ["akuma"]}, "callbacks": {"preferred_host": "akuma"},
            "mini-apps": {"overrides": {"agenda": "akuma"}},
        }
    with pytest.raises(PublicHostError, match="Callbacks, Mini Apps, Interface web") as in_use:
        catalog.delete("akuma", 2)
    assert in_use.value.code == "host_in_use"
    assert catalog.read()["revision"] == 2
    with catalog.transaction(2) as state:
        state["bindings"].clear()
    with pytest.raises(PublicHostError) as stale:
        catalog.delete("akuma", 2)
    assert stale.value.code == "stale_revision"

    tunnel_before = tunnels.read()
    assert catalog.delete("akuma", 3) == {"alias": "akuma", "revision": 4}
    with pytest.raises(PublicHostError) as missing:
        catalog.delete("akuma", 4)
    assert missing.value.code == "host_not_found"
    assert catalog.read()["hosts"] == {}
    assert tunnels.read() == tunnel_before
    assert catalog.accepts_origin("https://akuma.example.com")


def test_legacy_tunnel_with_multiple_routes_requires_a_hostname(tmp_path):
    tunnels = CloudflareManagementCatalog(tmp_path)
    with tunnels.transaction() as state:
        state["tunnels"]["acesso"] = {"enabled": True, "tunnel_id": "legacy"}
        state["routes"]["apps.example.com"] = {"tunnel": "acesso"}
        state["routes"]["oauth.example.com"] = {"tunnel": "acesso"}
    catalog = PublicHostCatalog(tmp_path)
    with pytest.raises(PublicHostError) as ambiguous:
        catalog.save("acesso", 0, tunnel="acesso")
    assert ambiguous.value.code == "ambiguous_tunnel_route"
    assert catalog.save("acesso", 0, tunnel="acesso", route="apps.example.com")["origin"] == "https://apps.example.com"
    assert catalog.inspect("acesso")["reachability"] == "unverified"


def test_stale_revision_and_concurrent_writer_preserve_configuration(tmp_path):
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("painel", 0, origin="https://akuma.example.com")
    before = catalog.path.read_bytes()
    with pytest.raises(PublicHostError) as stale:
        catalog.bind("mini-apps", 0, host="painel")
    assert stale.value.code == "stale_revision"
    with initial_installation_lock(tmp_path, filename="public-hosts.lock"):
        with pytest.raises(PublicHostError) as busy:
            catalog.bind("mini-apps", 1, host="painel")
    assert busy.value.code == "operation_in_progress"
    assert catalog.path.read_bytes() == before


def test_catalog_rejects_invalid_alias_access_and_bindings(tmp_path):
    catalog = PublicHostCatalog(tmp_path)
    attempts = (
        ("invalid_alias", lambda: catalog.save("Painel", 0, origin="https://akuma.example.com")),
        ("invalid_access", lambda: catalog.save("painel", 0, origin="https://akuma.example.com", tunnel="akuma")),
        ("invalid_access", lambda: catalog.save("painel", 0, origin="https://akuma.example.com", route="akuma.example.com")),
        ("unknown_service", lambda: catalog.resolve("unknown")),
        ("invalid_item", lambda: catalog.resolve("mini-apps", " ")),
        ("invalid_item", lambda: catalog.bind("mini-apps", 0, host=None, item="\n")),
        ("host_not_found", lambda: catalog.bind("mini-apps", 0, host="painel")),
        ("host_not_found", lambda: catalog.inspect("painel")),
    )
    for code, attempt in attempts:
        with pytest.raises(PublicHostError) as error:
            attempt()
        assert error.value.code == code
    assert not catalog.path.exists()


def test_invalid_tunnel_routes_do_not_appear_in_inventory(tmp_path):
    tunnels = _panel_tunnel(tmp_path)
    catalog = PublicHostCatalog(tmp_path)
    with pytest.raises(PublicHostError) as invalid:
        catalog.save("akuma", 0, tunnel="akuma", route="https://akuma.example.com")
    assert invalid.value.code == "invalid_tunnel_route"
    with tunnels.transaction() as state:
        state["tunnels"]["akuma"]["hostname"] = "invalid!"
    with pytest.raises(PublicHostError) as missing:
        catalog.save("akuma", 0, tunnel="akuma")
    assert missing.value.code == "tunnel_route_missing"


def test_size_limits_and_failed_atomic_write_do_not_publish_changes(tmp_path, monkeypatch):
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("painel", 0, origin="https://akuma.example.com")
    before = catalog.path.read_bytes()
    module = "onmyoji_daemon.public_hosts.catalog"
    monkeypatch.setattr(f"{module}.MAX_BYTES", len(before))
    with pytest.raises(PublicHostError) as too_large:
        catalog.bind("mini-apps", 1, host="painel")
    assert too_large.value.code == "catalog_size"
    assert catalog.path.read_bytes() == before
    monkeypatch.setattr(f"{module}.MAX_BYTES", len(before) - 1)
    with pytest.raises(PublicHostError) as invalid:
        catalog.read()
    assert invalid.value.code == "invalid_catalog"

    def denied(*_args):
        raise PermissionError("dados privados do sistema")

    monkeypatch.setattr(f"{module}.MAX_BYTES", 2 * len(before))
    monkeypatch.setattr(f"{module}.write_instance_text", denied)
    with pytest.raises(PublicHostError) as write_error:
        catalog.bind("mini-apps", 1, host="painel")
    assert write_error.value.code == "catalog_write_failed"
    assert "dados privados" not in str(write_error.value)
    assert catalog.path.read_bytes() == before


@pytest.mark.parametrize("contents", [
    b"{", b"[]", b'{"schema_version":true,"revision":0,"hosts":{},"bindings":{}}',
    b'{"schema_version":1,"revision":0,"hosts":{},"bindings":{"mini-apps":{"preferred_host":"missing"}}}',
    b'{"schema_version":1,"revision":0,"hosts":{"bad":{"origin":"https://ok.example.com","access":null}},"bindings":{}}',
])
def test_invalid_catalog_is_preserved(tmp_path, contents):
    catalog = PublicHostCatalog(tmp_path)
    catalog.path.parent.mkdir()
    catalog.path.write_bytes(contents)
    with pytest.raises(PublicHostError) as error:
        catalog.save("painel", 0, origin="https://akuma.example.com")
    assert error.value.code == "invalid_catalog"
    assert catalog.path.read_bytes() == contents


@pytest.mark.parametrize(("hosts", "bindings"), [
    ({"INVALID": {"origin": "https://example.com", "access": {"type": "direct"}}}, {}),
    ({"incompleto": {"origin": "https://example.com"}}, {}),
    ({"redirect": {"origin": "https://example.com:443/", "access": {"type": "direct"}}}, {}),
    ({key: {"origin": "https://example.com", "access": {"type": "direct"}} for key in ("a", "b")}, {}),
    ({}, {"unknown": {}}),
    ({}, {"web-ui": {"hosts": ["missing"]}}),
    ({}, {"mini-apps": {"overrides": {"app": "missing"}}}),
])
def test_import_preserves_manually_invalid_configurations(tmp_path, hosts, bindings):
    catalog = PublicHostCatalog(tmp_path)
    _write_json(catalog.path, {"schema_version": 1, "revision": 9, "hosts": hosts, "bindings": bindings})
    with pytest.raises(PublicHostError) as invalid:
        preview_import(catalog)
    assert invalid.value.code == "invalid_catalog"


def test_import_projects_tunnel_and_direct_hosts_and_preserves_existing_default(tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "create_connection", lambda *_args, **_kwargs: pytest.fail("unexpected network access"))
    root = tmp_path
    tunnels = _panel_tunnel(root)
    source = panel_hosts_path(root)
    _write_json(source, {"origins": ["https://akuma.example.com", "https://[2001:db8::4]:8443"],
                         "oauth_origin": "https://akuma.example.com"})
    legacy = {path: path.read_bytes() for path in (source, tunnels.path)}
    catalog = PublicHostCatalog(root)
    catalog.save("direto", 0, origin="https://[2001:db8::4]:8443")
    catalog.bind("callbacks", 1, host="direto")

    preview = preview_import(catalog)
    by_origin = {candidate["origin"]: candidate for candidate in preview["candidates"]}
    assert by_origin["https://[2001:db8::4]:8443"]["alias"] == "direto"
    tunnel = by_origin["https://akuma.example.com"]
    assert tunnel["alias"] == "akuma"
    assert tunnel["access"] == {"type": "tunnel", "tunnel_alias": "akuma", "route": "akuma.example.com"}
    assert preview["bindings"]["callbacks"]["preferred_host"] == "direto"
    with pytest.raises(PublicHostError) as confirm:
        apply_import(catalog, preview["preview_id"])
    assert confirm.value.code == "confirmation_required"

    result = apply_import(catalog, preview["preview_id"], confirm=True)
    assert result["revision"] == 3 and result["changed"]
    assert set(catalog.read()["bindings"]["web-ui"]["hosts"]) == {"direto", tunnel["alias"]}
    assert catalog.resolve("callbacks")["alias"] == "direto"
    again = preview_import(catalog)
    repeated = apply_import(catalog, again["preview_id"], confirm=True)
    assert repeated["revision"] == 3 and not repeated["changed"]
    assert {path: path.read_bytes() for path in legacy} == legacy


@pytest.mark.parametrize("modified", ["panel", "tunnels", "target"])
def test_import_refuses_a_changed_preview(tmp_path, modified):
    source = panel_hosts_path(tmp_path)
    _write_json(source, {"origins": ["https://akuma.example.com"]})
    tunnels = _panel_tunnel(tmp_path)
    catalog = PublicHostCatalog(tmp_path)
    preview = preview_import(catalog)
    if modified == "panel":
        _write_json(source, {"origins": ["https://novo.example.com"]})
    elif modified == "tunnels":
        with tunnels.transaction() as state:
            state["tunnels"]["akuma"]["enabled"] = False
    else:
        catalog.save("manual", 0, origin="https://manual.example.com")
    before = catalog.read()
    with pytest.raises(PublicHostError) as stale:
        apply_import(catalog, preview["preview_id"], confirm=True)
    assert stale.value.code == "stale_preview"
    assert catalog.read() == before


def test_preview_keeps_ambiguous_oauth_selection_as_pending(tmp_path):
    _write_json(panel_hosts_path(tmp_path), {"origins": ["https://a.example.com", "https://b.example.com"]})
    catalog = PublicHostCatalog(tmp_path)
    preview = preview_import(catalog)
    assert not catalog.path.exists()
    assert "callbacks" not in preview["bindings"]
    assert preview["warnings"][0]["code"] == "oauth_host_ambiguous"
    apply_import(catalog, preview["preview_id"], confirm=True)
    assert catalog.resolve("callbacks")["state"] == "unbound"
    assert len(catalog.read()["bindings"]["web-ui"]["hosts"]) == 2


def test_preview_sanitizes_unavailable_source_catalogs(tmp_path):
    catalog = PublicHostCatalog(tmp_path)
    tunnels = _panel_tunnel(tmp_path)
    tunnels.path.write_text("{", encoding="utf-8")
    gateway = tmp_path / "configs/daemon/services/cloudflare-tunnel/tunnel.toml"
    gateway.parent.mkdir(parents=True, exist_ok=True)
    gateway.write_text('senha = "segredo"\n[', encoding="utf-8")
    source = panel_hosts_path(tmp_path)
    _write_json(source, {"origins": ["https://akuma.example.com"]})
    preview = preview_import(catalog)
    assert preview["candidates"][0]["access"] == {"type": "direct"}
    assert [warning["code"] for warning in preview["warnings"]] == [
        "tunnel_catalog_unavailable",
    ]
    assert "segredo" not in json.dumps(preview)
    with pytest.raises(PublicHostError) as invalid_id:
        apply_import(catalog, "invalid", confirm=True)
    assert invalid_id.value.code == "invalid_preview"
    _write_json(source, {"origins": [], "oauth_origin": "https://fora.example.com"})
    with pytest.raises(PublicHostError) as invalid_source:
        preview_import(catalog)
    assert invalid_source.value.code == "invalid_panel_hosts"


def test_import_requires_another_alias_when_generated_aliases_are_taken(tmp_path):
    origin = "https://akuma.example.com"
    _write_json(panel_hosts_path(tmp_path), {"origins": [origin]})
    catalog = PublicHostCatalog(tmp_path)
    first = preview_import(catalog)["candidates"][0]["alias"]
    second = first.rsplit("-", 1)[0] + "-" + sha256(origin.encode()).hexdigest()[:24]
    catalog.save(first, 0, origin="https://manual.example.com")
    assert preview_import(catalog)["candidates"][0]["alias"] == second
    catalog.save(second, 1, origin="https://outro.example.com")
    with pytest.raises(PublicHostError) as collision:
        preview_import(catalog)
    assert collision.value.code == "import_alias_conflict"


def test_import_does_not_replace_a_tunnel_alias_already_used_by_another_host(tmp_path):
    _panel_tunnel(tmp_path)
    _write_json(panel_hosts_path(tmp_path), {"origins": ["https://akuma.example.com"]})
    catalog = PublicHostCatalog(tmp_path)
    catalog.save("akuma", 0, origin="https://outro.example.com")
    with pytest.raises(PublicHostError, match="alias akuma do túnel") as collision:
        preview_import(catalog)
    assert collision.value.code == "import_alias_conflict"
    assert catalog.read()["hosts"]["akuma"]["origin"] == "https://outro.example.com"


def test_cli_supports_local_cadastro_and_import_without_daemon(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "endpoint", lambda _root: pytest.fail("unexpected connection to daemon"))
    _write_json(panel_hosts_path(tmp_path), {"origins": ["https://akuma.example.com"]})
    _panel_tunnel(tmp_path)
    command = ["--onmyoji-root", str(tmp_path), "public-hosts"]

    def run(*args: str, status: int = 0) -> dict:
        assert cli.main([*command, *args]) == status
        captured = capsys.readouterr()
        return json.loads(captured.out if status == 0 else captured.err)

    assert run("tunnel-routes")["routes"][0]["hostname"] == "akuma.example.com"
    assert run("list")["revision"] == 0
    preview = run("preview-import")
    imported = run("apply-import", "--preview-id", preview["preview_id"], "--confirm")
    alias = imported["candidates"][0]["alias"]
    assert run("inspect", alias)["state"] == "configured"
    assert run("resolve", "callbacks")["alias"] == alias
    assert run("save", "direto", "--origin", "https://direto.example.com", "--revision", "1")["revision"] == 2
    run("set-default", "mini-apps", "--host", alias, "--revision", "2")
    run("set-override", "mini-apps", "relatorio", "--host", "direto", "--revision", "3")
    assert run("resolve", "mini-apps", "--item", "relatorio")["alias"] == "direto"
    run("set-override", "mini-apps", "relatorio", "--clear", "--revision", "4")
    assert run("resolve", "mini-apps", "--item", "relatorio")["alias"] == alias
    assert run("save", "obsoleto", "--origin", "https://other.example.com", "--revision", "2",
               status=2)["error"]["code"] == "stale_revision"
