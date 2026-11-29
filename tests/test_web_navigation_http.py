"""Verifica a navegação compartilhada nas páginas servidas pelo PHP."""
from __future__ import annotations

from html.parser import HTMLParser
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest


ROOT = Path(__file__).resolve().parents[1]
SECTIONS = (
    "conversas", "visao-geral", "codex", "skills", "keepass", "cloudflare", "mcp",
    "daemon", "telegram", "mini-apps", "agendamentos", "python", "git",
)


class Navigation(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.drawers = 0
        self.toggles: list[tuple[str, bool, str | None]] = []
        self.links: list[tuple[str, str | None]] = []
        self.has_legacy_menu = False
        self.in_drawer = False
        self.in_navigation = False
        self.feed(html)

    def handle_starttag(self, tag: str, attributes: list[tuple[str, str | None]]) -> None:
        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()
        if tag == "aside" and attrs.get("id") == "settings-drawer":
            self.drawers += 1
            self.in_drawer = True
        elif tag == "nav" and self.in_drawer:
            self.in_navigation = True
        elif tag == "a" and self.in_navigation:
            href = urllib.parse.urlsplit(attrs.get("href") or "")
            section = dict(urllib.parse.parse_qsl(href.query)).get("section")
            if section and not href.netloc and not href.scheme:
                self.links.append((section, attrs.get("aria-current")))

        if "data-settings-toggle" in attrs:
            self.toggles.append((tag, "brand" in classes, attrs.get("aria-controls")))
        if "app-rail" in classes or (self.in_drawer and attrs.get("role") == "tablist") or (tag == "details" and "mobile-navigation" in classes):
            self.has_legacy_menu = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "nav":
            self.in_navigation = False
        elif tag == "aside":
            self.in_drawer = False


def test_all_sections_share_one_navigation_drawer(tmp_path: Path) -> None:
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    environment = os.environ.copy()
    environment.pop("ONMYOJI_WEBUI_PASSWORD", None)

    def read_section(section: str) -> Navigation:
        with urllib.request.urlopen(f"http://{address}/?section={section}", timeout=5) as response:
            return Navigation(response.read().decode("utf-8"))

    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            for _ in range(40):
                try:
                    conversations = read_section("conversas")
                    break
                except urllib.error.URLError as error:
                    if isinstance(error, urllib.error.HTTPError) or server.poll() is not None:
                        raise
                    time.sleep(0.05)
            else:
                pytest.fail("O servidor PHP não iniciou")

            expected_routes = [section for section, _ in conversations.links]
            assert expected_routes == list(SECTIONS)
            for section in SECTIONS:
                navigation = conversations if section == "conversas" else read_section(section)
                assert navigation.drawers == 1, section
                assert navigation.toggles == [("button", True, "settings-drawer")], section
                assert not navigation.has_legacy_menu, section
                assert [route for route, _ in navigation.links] == expected_routes, section
                active = [(route, current) for route, current in navigation.links if current not in (None, "false")]
                assert active == [(section, "page")]
            assert [(route, current) for route, current in read_section("publicacao").links if current == "page"] == [("mini-apps", "page")]
        finally:
            server.terminate()
