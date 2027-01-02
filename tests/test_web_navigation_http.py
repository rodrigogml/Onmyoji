"""Verifica a navegação compartilhada nas páginas servidas pelo PHP."""
from __future__ import annotations

from html import escape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import urllib.parse
from urllib.request import Request

import pytest

from tests.web_admin_http import create_admin, new_browser, sign_in


ROOT = Path(__file__).resolve().parents[1]
MAIN_SECTIONS = (
    "conversas", "tarefas", "notas", "visao-geral", "projetos", "apps", "keepass-access",
    "aplicativos", "daemon", "agendamentos",
)
SETTINGS_SECTIONS = (
    "skin", "android", "anexos", "audio", "keepass", "codex", "execucao", "notificacoes", "especialistas",
    "developer-instructions", "cloudflare", "hosts", "skills", "python", "git", "telegram", "mcp-email", "mcp-ssh",
    "mcp-browser", "mcp-memory", "mcp-pdf", "mcp-ocr", "mcp-excel", "mcp-data-tables", "mcp-todoist",
    "mcp-forward-email", "mcp-omie", "mcp-notion", "eccovox", "mcp-mysql", "mcp-aws", "mcp-bis2cmd",
    "mcp-bis10cmd", "mcp-google", "mcp-spotify", "mcp-vintem", "mcp-nfse",
)
SECTIONS = MAIN_SECTIONS + SETTINGS_SECTIONS


class Navigation(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.drawers = 0
        self.view: str | None = None
        self.toggles: list[tuple[str, bool, str | None]] = []
        self.links: dict[str | None, list[tuple[str, str | None]]] = {}
        self.hidden: dict[str | None, bool] = {}
        self.labels: dict[str | None, str | None] = {}
        self.menu_links: dict[str, dict[str, str]] = {}
        self.footer_hidden: bool | None = None
        self.footer_actions: list[str] = []
        self.settings_groups: list[str] = []
        self.has_legacy_menu = False
        self.in_drawer = False
        self.navigation: str | None = None
        self.reading_settings_group = False
        self.feed(html)

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()
        if tag == "aside" and attrs.get("id") == "settings-drawer":
            self.drawers += 1
            self.in_drawer = True
            self.view = attrs.get("data-settings-view")
        elif tag == "nav" and self.in_drawer:
            self.navigation = attrs.get("data-drawer-view")
            self.links[self.navigation] = []
            self.hidden[self.navigation] = "hidden" in attrs
            self.labels[self.navigation] = attrs.get("aria-label")
        elif tag == "a" and self.navigation is not None:
            href = urllib.parse.urlsplit(attrs.get("href") or "")
            section = dict(urllib.parse.parse_qsl(href.query)).get("section")
            if section and not href.netloc and not href.scheme:
                self.links[self.navigation].append((section, attrs.get("aria-current")))
        elif tag == "p" and self.navigation == "settings":
            self.reading_settings_group = True
            self.settings_groups.append("")

        if self.in_drawer and "sidebar-footer" in classes:
            self.footer_hidden = "hidden" in attrs
        if self.in_drawer and tag == "form" and "admin-logout" in classes:
            self.footer_actions.append("logout")
        if self.in_drawer and tag == "a":
            for direction in ("next", "back"):
                if "data-settings-" + direction in attrs:
                    query = urllib.parse.urlsplit(attrs.get("href") or "").query
                    self.menu_links[direction] = dict(urllib.parse.parse_qsl(query))
                    if direction == "next":
                        self.footer_actions.append(direction)

        if "data-settings-toggle" in attrs:
            self.toggles.append((tag, "brand" in classes, attrs.get("aria-controls")))
        if "app-rail" in classes or (self.in_drawer and attrs.get("role") == "tablist") or (tag == "details" and "mobile-navigation" in classes):
            self.has_legacy_menu = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "nav":
            self.navigation = None
        elif tag == "aside":
            self.in_drawer = False
        elif tag == "p":
            self.reading_settings_group = False

    def handle_data(self, data: str) -> None:
        if self.reading_settings_group:
            self.settings_groups[-1] += data

    def active_routes(self) -> list[tuple[str, str | None]]:
        return [(route, current) for links in self.links.values() for route, current in links if current not in (None, "false")]


def test_all_sections_share_one_navigation_drawer(tmp_path: Path) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    create_admin(php, tmp_path)
    name = "Akari & Companhia"
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f"schema_version = 2\n[shikigami]\nidentity = {json.dumps(name, ensure_ascii=False)}\ninstalled = true\n",
        encoding="utf-8",
    )

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    environment = os.environ.copy()
    environment.pop("ONMYOJI_WEBUI_PROXY_TOKEN", None)
    browser, _ = new_browser()

    def read_section(section: str, menu: str | None = None) -> Navigation:
        query = {"section": section}
        if menu is not None:
            query["menu"] = menu
        with browser.open(f"http://{address}/?{urllib.parse.urlencode(query)}", timeout=5) as response:
            page = response.read().decode("utf-8")
            assert f"<title>{escape(name)}</title>" in page, section
            return Navigation(page)

    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(browser, f"http://{address}", server=server)
            conversations = read_section("conversas")
            assert conversations.view == "main"
            assert conversations.hidden == {"main": False, "settings": True}
            assert conversations.footer_hidden is False
            assert conversations.footer_actions == ["next", "logout"]
            assert conversations.menu_links["next"]["menu"] == "settings"

            settings = read_section("conversas", "settings")
            assert settings.view == "settings"
            assert settings.hidden == {"main": True, "settings": False}
            assert settings.footer_hidden is True
            assert settings.menu_links["back"]["menu"] == "main"

            for section in SECTIONS:
                navigation = conversations if section == "conversas" else read_section(section)
                assert navigation.drawers == 1, section
                assert navigation.toggles == [("button", True, "settings-drawer")], section
                assert not navigation.has_legacy_menu, section
                assert navigation.labels == {"main": "Navegação principal", "settings": "Configurações"}, section
                assert [group.strip() for group in navigation.settings_groups] == [
                    "Geral", "Canais de comunicação", "MCP: Ferramentas", "MCP: Integrações",
                ], section
                assert [route for route, _ in navigation.links["main"]] == list(MAIN_SECTIONS), section
                assert [route for route, _ in navigation.links["settings"]] == list(SETTINGS_SECTIONS), section
                assert navigation.active_routes() == [(section, "page")], section
                if section == "python":
                    assert navigation.view == "settings"
                    assert navigation.hidden == {"main": True, "settings": False}
            request = Request(f"http://{address}/?section=keepass-access", headers={"Accept": "application/json"})
            with browser.open(request, timeout=5) as response:
                result = json.load(response)
            assert result["navigation"] is True and result["section"] == "keepass-access"
            assert result["fragments"] == ["portal-view"]
            assert 'id="keepass-access-panel"' in result["markup"]
            assert "<h1>Cofre &amp; 2FA</h1>" in result["markup"]
            assert "Configure as senhas de acesso antes de abrir um cofre." in result["markup"]
            assert 'name="password"' not in result["markup"]
            request = Request(f"http://{address}/?section=mcp-email", headers={"Accept": "application/json"})
            with browser.open(request, timeout=5) as response:
                result = json.load(response)
            assert result["navigation"] is True and result["section"] == "mcp-email"
            assert result["fragments"] == ["portal-view"]
            assert "<h1>E-mail</h1>" in result["markup"]
            assert 'id="mcp-email-accounts"' in result["markup"]
            request = Request(f"http://{address}/?section=python&tab=bibliotecas", headers={"Accept": "application/json"})
            with browser.open(request, timeout=5) as response:
                result = json.load(response)
            assert result["navigation"] is True and result["section"] == "python"
            assert result["fragments"] == ["portal-view"]
            assert "<h1>Python e bibliotecas</h1>" in result["markup"]
            for tab in ("ambiente", "bibliotecas", "diagnostico"):
                assert f'data-portal-tab="{tab}"' in result["markup"]
                assert f'data-portal-panel="{tab}"' in result["markup"]
            assert 'aria-controls="python-panel-bibliotecas" aria-selected="true"' in " ".join(result["markup"].split())
            assert read_section("tuneis").active_routes() == [("cloudflare", "page")]
            with browser.open(f"http://{address}/?section=publicacao", timeout=5) as response:
                assert urllib.parse.urlsplit(response.url).query == "section=mini-apps"
                assert 'data-portal-view="mini-apps"' in response.read().decode("utf-8")
        finally:
            server.terminate()
