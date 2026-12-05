"""Exercita a publicação gerenciada pelo HTTPS real de Mini Apps."""
from __future__ import annotations

import http.client
import json
import ssl
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from onmyoji_daemon.miniapps import MiniAppsGateway


def catalog(gateway, action, **params):
    return gateway.rpc("mini-apps.catalog." + action, params)


@pytest.fixture()
def gateway(tmp_path):
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    workspace.mkdir()
    configs = root / "configs"
    configs.mkdir(parents=True)
    (configs / "onmyoji-system.toml").write_text(
        "[codex]\nproject_directory = " + json.dumps(str(workspace)) + "\n", encoding="utf-8",
    )
    value = MiniAppsGateway(root, configs / "daemon/services/mini-apps", "rpc-token", 0)
    value.start_http()
    try:
        yield value, workspace
    finally:
        value.stop_http()
        value.db.close()


def request(gateway, method, path, *, headers=None, body=None):
    context = ssl.create_default_context(cafile=gateway.data_dir / "tls/ca.pem")
    connection = http.client.HTTPSConnection("127.0.0.1", gateway.http_port, context=context, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.headers, response.read()
    finally:
        connection.close()


def test_private_release_and_external_visibility_are_independent(gateway):
    """Releases preservam snapshots e o túnel exige adesão explícita por app."""
    service, workspace = gateway
    source = workspace / "report"
    output = source / "public"
    output.mkdir(parents=True)
    (output / "index.html").write_text("<h1>Versão inicial</h1>", encoding="utf-8")
    (output / "script.js").write_text("void 0;", encoding="utf-8")
    catalog(service, "create", slug="relatorio", title="Relatório", root_path=str(source), confirm=True)
    published = catalog(service, "publish", slug="relatorio", confirm=True)
    assert published["private_path"] == "/apps/relatorio"
    assert published["external_url"] is None
    assert "root_path" not in catalog(service, "list")["apps"][0]

    ticket = catalog(service, "open", slug="relatorio")["path"]
    status, headers, html = request(service, "GET", ticket)
    assert status == 200
    assert "sandbox allow-scripts allow-forms" in headers["Content-Security-Policy"]
    assert "allow-same-origin" not in headers["Content-Security-Policy"]
    assert headers["Referrer-Policy"] == "no-referrer"
    assert "Versão inicial" in html.decode()
    assert request(service, "GET", ticket.replace("/_/", "/_/" + "0"))[0] == 404
    status, headers, _ = request(service, "GET", ticket + "script.js", headers={"Origin": "null"})
    assert status == 200
    assert headers["Content-Type"] == "text/javascript"
    assert headers["Access-Control-Allow-Origin"] == "null"

    host = {"Host": "apps.example.test"}
    public_path = "/a/catalog/relatorio/"
    service.rpc("mini-apps.publication.update", {
        "public_origin": "https://apps.example.test", "public_ready": True,
        "listeners": [{"path_prefix": "a", "enabled": True, "ready": True}],
    })
    assert request(service, "GET", public_path, headers=host)[0] == 404
    live = catalog(service, "set-external", slug="relatorio", enabled=True, confirm=True)
    assert live["external_available"]
    assert urlsplit(live["external_url"]).path == public_path
    assert request(service, "GET", public_path, headers={"Host": "other.example.test"})[0] == 404
    assert request(service, "GET", public_path, headers=host)[0] == 200
    catalog(service, "set-external", slug="relatorio", enabled=False, confirm=True)
    assert request(service, "GET", public_path, headers=host)[0] == 404
    assert request(service, "GET", ticket)[0] == 200

    (output / "index.html").write_text("<h1>Segunda versão</h1>", encoding="utf-8")
    assert "Versão inicial" in request(service, "GET", ticket)[2].decode()
    catalog(service, "publish", slug="relatorio", confirm=True)
    assert request(service, "GET", ticket)[0] == 404
    current = catalog(service, "open", slug="relatorio")["path"]
    assert "Segunda versão" in request(service, "GET", current)[2].decode()
    catalog(service, "rollback", slug="relatorio", confirm=True)
    assert request(service, "GET", ticket)[0] == 404
    assert request(service, "GET", current)[0] == 404
    restored = catalog(service, "open", slug="relatorio")["path"]
    assert "Versão inicial" in request(service, "GET", restored)[2].decode()


def test_backend_requests_are_scoped_and_do_not_inherit_webui_credentials(gateway, monkeypatch):
    """Formulários e APIs recebem só o caminho do app e cabeçalhos aprovados."""
    service, workspace = gateway
    source = workspace / "form"
    source.mkdir()
    (source / "server.py").write_text("# Backend da fixture.\n", encoding="utf-8")
    image_id = "sha256:" + "a" * 64
    monkeypatch.setattr(service.catalog.store, "authorize_image", lambda alias: image_id)
    catalog(service, "create", slug="form", title="Form", kind="backend", image="python",
            command=["python3", "server.py"], root_path=str(source), confirm=True)
    catalog(service, "publish", slug="form", confirm=True)
    ticket = catalog(service, "open", slug="form")["path"]
    captured = []

    def backend(app_id, revision, directory, image, command, method, target, headers, body, *, expected_image):
        captured.append((directory, image, method, target, headers, body, expected_image))
        return SimpleNamespace(status=303, body=b"", headers=[
            ("Location", "/saved?success=yes"), ("Set-Cookie", "backend=private; Path=/"),
            ("Access-Control-Allow-Credentials", "true"),
        ])

    monkeypatch.setattr(service.catalog.runtime, "request", backend)
    preflight, preflight_headers, _ = request(service, "OPTIONS", ticket + "entries", headers={"Origin": "null"})
    assert preflight == 204
    assert preflight_headers["Access-Control-Allow-Origin"] == "null"
    assert "POST" in preflight_headers["Access-Control-Allow-Methods"]
    assert not captured

    status, headers, _ = request(service, "POST", ticket + "entries?sort=name", body=b'{"item":1}', headers={
        "Cookie": "webui=private", "Authorization": "Bearer admin-secret",
        "X-Onmyoji-Token": "private", "Origin": "null", "Content-Type": "application/json",
    })
    assert status == 303
    assert headers["Location"] == ticket + "saved?success=yes"
    assert "Set-Cookie" not in headers
    assert "Access-Control-Allow-Credentials" not in headers
    directory, image, method, target, forwarded, body, expected_image = captured.pop()
    assert (image, method, target, body) == ("python", "POST", "/entries?sort=name", b'{"item":1}')
    assert (directory / "server.py").is_file()
    assert expected_image == image_id
    assert {key.lower() for key in forwarded} == {"content-type", "x-forwarded-prefix"}
