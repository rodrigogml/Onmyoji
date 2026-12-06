"""Exercita a tela de hosts com PHP, CLI Python e catálogo reais."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from urllib.parse import urlsplit

import pytest

from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.public_hosts import proof
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in


ROOT = Path(__file__).resolve().parents[1]


def test_hosts_page_manages_catalog_through_authenticated_portal(tmp_path):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI indisponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui", ignore=shutil.ignore_patterns("node_modules", "__pycache__"))
    shutil.copytree(ROOT / "onmyoji-daemon/src", tmp_path / "onmyoji-daemon/src", ignore=shutil.ignore_patterns("__pycache__"))
    folder = tmp_path / "configs"
    folder.mkdir()
    (folder / "onmyoji-system.toml").write_text(
        f'schema_version = 2\n[shikigami]\nidentity = "Instância de teste"\ninstalled = true\n'
        f'[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8",
    )
    (tmp_path / "tmp/web-ui").mkdir(parents=True)
    create_admin(php, tmp_path)
    with CloudflareManagementCatalog(tmp_path).transaction() as state:
        state["tunnels"]["akuma"] = {"destination_type": "instance", "hostname": "via.example.com", "enabled": True,
                                     "configuration_pending": False, "tunnel_id": "fixture"}
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    env = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    browser, _ = new_browser()
    base_url = "http://" + address
    page_path = "/?section=hosts"
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(browser, base_url, server=server)
            status, _, page = open_panel(browser, base_url, page_path)
            assert status == 200 and '<h1>Hosts da aplicação</h1>' in page
            assert '<title>Instância de teste</title>' in page

            def navigation_icon(section, label):
                link = re.search(
                    rf'<a class="section-link" href="\?section={section}"[^>]*>\s*(<svg\b.*?</svg>)\s*'
                    rf'<span>{re.escape(label)}</span>', page, re.S,
                )
                assert link is not None
                return link[1]

            host_icon = navigation_icon("hosts", "Hosts da aplicação")
            assert host_icon != navigation_icon("cloudflare", "Cloudflare")
            assert re.search(rf'{re.escape(host_icon)}\s*<h1>Hosts da aplicação</h1>', page)
            assert "via.example.com · akuma" in page
            alias_format = (
                "Use de 1 a 64 caracteres, começando por uma letra minúscula (a–z) ou um número (0–9). "
                "Depois, também são permitidos hífens (-) e sublinhados (_). Um exemplo válido é akuma-web."
            )
            assert page.count(f'data-portal-pattern-message="{alias_format}"') == 2
            csrf = csrf_from(page)

            def post(action, revision="0", *, token=csrf, expected=200, **fields):
                code, _, body = open_panel(browser, base_url, page_path, {
                    "action": "hosts:" + action, "revision": revision, "csrf": token, **fields,
                }, headers={"Accept": "application/json"})
                assert code == expected, body
                return json.loads(body)

            denied = post("save", token="invalid", expected=403, alias="indevido", source="direct", origin="https://no.example.com")
            assert not denied["ok"] and not PublicHostCatalog(tmp_path).path.exists()
            invalid = post("save", expected=422, alias="-akuma", source="direct", origin="https://direto.example.com")
            assert invalid["errorCode"] == "invalid_alias" and alias_format in str(invalid)
            assert not PublicHostCatalog(tmp_path).path.exists()
            saved = post("save", alias="direto", source="direct", origin="https://direto.example.com")
            assert saved["ok"] and saved["fragments"] == ["portal-view"]
            assert "https://direto.example.com" in saved["markup"]
            tunnel = post("save", "1", alias="via", source="tunnel", tunnel_route="akuma|via.example.com",
                          origin="https://ignored.example.com")
            assert tunnel["ok"] and "https://via.example.com" in tunnel["markup"] and "ignored.example.com" not in tunnel["markup"]
            default = post("set_default", "2", service="mini-apps", host="via")
            assert default["ok"]
            assert PublicHostCatalog(tmp_path).resolve("mini-apps")["alias"] == "via"

            attempt = post("start_external", "3", alias="direto", service="web-ui")
            link = re.search(r'href="(https://direto\.example\.com/\.well-known/onmyoji-host-proof/([a-f0-9]{48}))"', attempt["markup"])
            assert link is not None
            confirmation = {"alias": "direto", "service": "web-ui", "nonce": link[2], "confirm": "1"}
            waiting = post("confirm_external", "3", expected=422, **confirmation)
            assert waiting["errorCode"] == "probe_waiting"
            assert proof.receive(tmp_path, "web-ui", urlsplit(link[1]).path, "GET", "direto.example.com")
            completed = post("confirm_external", "3", **confirmation)
            assert completed["ok"] and "Navegador externo" in completed["markup"]
            assert link[2] not in completed["markup"]
        finally:
            server.terminate()
