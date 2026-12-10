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

import pytest

from onmyoji_daemon.cloudflare_tunnel.management.catalog import CloudflareManagementCatalog
from onmyoji_daemon.public_hosts.catalog import PublicHostCatalog
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def hosts_panel(tmp_path):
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
        for alias, hostname, kind in (
            ("akuma", "via.example.com", "instance"),
            ("painel-alternativo", "outro.example.com", "instance"),
            ("externo", "externo.example.com", "forward"),
            ("app-notas", "notas.example.com", "mini-app"),
        ):
            state["tunnels"][alias] = {"destination_type": kind, "hostname": hostname, "enabled": True,
                                      "configuration_pending": False, "tunnel_id": "fixture"}
            if kind == "mini-app":
                state["tunnels"][alias]["mini_app"] = "notas"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    env = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    browser, cookies = new_browser()
    base_url = "http://" + address
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(browser, base_url, server=server)
            yield browser, cookies, base_url
        finally:
            server.terminate()


def test_hosts_page_manages_catalog_through_authenticated_portal(tmp_path, hosts_panel):
    browser, _, base_url = hosts_panel
    page_path = "/?section=hosts"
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
    assert "Hosts da Web UI" in page and "Hosts das Mini Apps" in page
    assert "Vincular host ao Mini App" in page
    assert 'href="?section=cloudflare&amp;tab=tuneis#cloudflare-tunnel-record-akuma"' in page
    assert 'href="?section=cloudflare&amp;tab=tuneis#cloudflare-tunnel-record-app-notas"' in page
    assert "https://via.example.com" in page and "https://notas.example.com" in page
    assert "externo.example.com" not in page
    assert 'id="hosts-open-tunnel"' not in page
    assert 'id="hosts-open-delete-akuma"' not in page
    assert 'id="hosts-open-delete-app-notas"' not in page
    assert 'data-portal-pattern-max-length="64"' in page
    csrf = csrf_from(page)

    def post(action, revision="0", *, token=csrf, expected=200, **fields):
        code, _, body = open_panel(browser, base_url, page_path, {
            "action": "hosts:" + action, "revision": revision, "csrf": token, **fields,
        }, headers={"Accept": "application/json"})
        assert code == expected, body
        return json.loads(body)

    catalog = PublicHostCatalog(tmp_path)
    direct = {"alias": "painel", "origin": "https://direto.example.com"}
    denied = post("save", token="invalid", expected=403, **direct)
    assert not denied["ok"] and not catalog.path.exists()
    invalid = post("save", expected=422, **{**direct, "alias": "-akuma"})
    assert invalid["errorCode"] == "invalid_alias"
    too_long = post("save", expected=422, **{**direct, "alias": "a" * 65})
    assert too_long["errorCode"] == "invalid_alias_length"
    collision = post("save", expected=422, alias="duplicado", origin="https://VIA.example.com.:443/")
    assert collision["errorCode"] == "hostname_in_use"
    missing = post("save_mini_app", expected=422, **direct, mini_app="inexistente")
    assert missing["errorCode"] == "mini_app_unavailable"
    assert not catalog.path.exists()

    saved = post("save", **direct)
    assert saved["ok"] and saved["fragments"] == ["portal-view"]
    assert "https://direto.example.com" in saved["markup"]
    renamed = post("rename", "1", alias="painel", new_alias="meu-painel")
    assert renamed["ok"] and 'id="host-meu-painel"' in renamed["markup"]
    assert set(catalog.read()["hosts"]) == {"meu-painel"}
    deleted = post("delete", "2", alias="meu-painel")
    assert deleted["ok"] and 'id="host-meu-painel"' not in deleted["markup"]
    assert 'id="host-tunnel-akuma"' in deleted["markup"]
    assert catalog.read()["hosts"] == {}


def test_hosts_dialogs_validate_and_refresh_at_desktop_and_mobile_widths(tmp_path, hosts_panel):
    _, cookies, base_url = hosts_panel
    run_browser_check(tmp_path, base_url, cookies, r'''
        const element = selector => 'document.querySelector(' + JSON.stringify(selector) + ')';
        const click = selector => evaluate(element(selector) + '.click()');
        const resize = width => command('Emulation.setDeviceMetricsOverride',
            {width, height: 720, deviceScaleFactor: 1, mobile: false});
        const errorIncludes = (dialog, part) => element(dialog + ' [data-portal-notification=error]')
            + '?.textContent.includes(' + JSON.stringify(part) + ')';
        const submit = dialog => click(dialog + ' button[type=submit]');
        const write = (selector, value) => evaluate(element(selector) + '.value = ' + JSON.stringify(value));
        const direct = '#hosts-direct-dialog';
        const miniApp = '#hosts-mini-app-dialog';
        const alias = direct + ' input[name=alias]';

        await resize(1366);
        await command('Page.navigate', {url: base + '/?section=hosts'});
        await waitFor("document.readyState === 'complete' && document.querySelector('#hosts-open-direct')", 'O catálogo não abriu.');
        await click('#hosts-open-direct');
        await waitFor('document.activeElement === ' + element(alias), 'O alias não recebeu o foco.');
        await write(direct + ' input[name=origin]', 'https://direto.example.com');

        await write(alias, '-akuma');
        await submit(direct);
        await waitFor(errorIncludes(direct, 'Comece o alias'), 'A validação de formato não apareceu no diálogo.');
        await write(alias, 'a'.repeat(65));
        await submit(direct);
        await waitFor(errorIncludes(direct, 'Você digitou 65'), 'A validação de tamanho não informou a quantidade digitada.');
        await write(alias, 'akuma');
        await submit(direct);
        await waitFor("!document.querySelector('#hosts-direct-dialog').open && document.querySelector('#host-akuma')",
            'O cadastro direto não atualizou a tabela e fechou o diálogo.');

        await resize(320);
        await click('#hosts-open-mini-app');
        await waitFor(element(miniApp) + '.open', 'O vínculo de Mini App não abriu.');
        if (!await evaluate(element(miniApp + ' select[name=mini_app]') + '.required')) {
            throw Error('O vínculo deve pedir a Mini App.');
        }
        await click(miniApp + ' [data-portal-close-dialog]');
        if (await evaluate("Boolean(document.querySelector('#hosts-open-edit-painel-alternativo'))")) {
            throw Error('O host de túnel ofereceu edição.');
        }
        await click('#hosts-open-direct');
        await write(alias, 'outro');
        await write(direct + ' input[name=origin]', 'https://OUTRO.example.com.:443/');
        await submit(direct);
        await waitFor(errorIncludes(direct, 'já pertence a um túnel'), 'O hostname do túnel não foi protegido.');
        await click(direct + ' [data-portal-close-dialog]');

        const edit = '#hosts-edit-akuma';
        await click('#hosts-open-edit-akuma');
        await waitFor(element(edit + ' input[name=new_alias]') + "?.value === 'akuma'", 'O alias direto não veio preenchido.');
        await write(edit + ' input[name=new_alias]', 'painel');
        await submit(edit);
        await waitFor(element('#host-painel') + "?.textContent.includes('https://direto.example.com')",
            'O novo alias direto não preservou a URL.');

        const remove = '#hosts-delete-painel';
        await click('#hosts-open-delete-painel');
        await waitFor('document.activeElement === ' + element(remove + ' [data-portal-close-dialog]'), 'O foco deve começar em Cancelar.');
        await click(remove + ' [data-portal-close-dialog]');
        await waitFor('document.activeElement === ' + element('#hosts-open-delete-painel'), 'Cancelar não devolveu o foco.');
        await click('#hosts-open-delete-painel');
        await submit(remove);
        await waitFor('!' + element('#host-painel') + ' && document.activeElement === ' + element('#hosts-open-direct'),
            'A exclusão não atualizou a tabela ou não devolveu o foco ao catálogo.');
    ''')


def test_host_form_fits_visible_viewport_when_mobile_keyboard_opens(tmp_path, hosts_panel):
    _, cookies, base_url = hosts_panel
    run_browser_check(tmp_path, base_url, cookies, r'''
        await command('Emulation.setDeviceMetricsOverride', {width:320, height:720, deviceScaleFactor:1, mobile:true});
        await command('Page.enable');
        await command('Page.addScriptToEvaluateOnNewDocument', {source: `
            const viewport = Object.assign(new EventTarget(), {width: 320, height: 720, offsetLeft: 0, offsetTop: 0, scale: 1});
            Object.defineProperty(window, 'visualViewport', {value: viewport});
        `});
        const visible = (height, offsetTop, event) => evaluate(`Object.assign(visualViewport, {height: ${height}, offsetTop: ${offsetTop}});
            visualViewport.dispatchEvent(new Event('${event}'))`);
        const check = (selector) => `(() => {
            const dialog = document.querySelector('#hosts-direct-dialog');
            const input = dialog.querySelector('${selector}');
            const body = dialog.querySelector('.portal-dialog-body').getBoundingClientRect();
            const bounds = dialog.getBoundingClientRect();
            const control = input.getBoundingClientRect();
            const footer = dialog.querySelector('.form-footer').getBoundingClientRect();
            return bounds.top >= visualViewport.offsetTop && bounds.left >= 0 && bounds.right <= innerWidth
                && bounds.bottom <= visualViewport.offsetTop + visualViewport.height
                && control.top >= body.top - 1 && control.bottom <= body.bottom + 1 && footer.bottom <= bounds.bottom;
        })()`;
        const assertFits = async (selector, message) => {
            try { await waitFor(check(selector), message); }
            catch (error) {
                const layout = await evaluate(`JSON.stringify([...document.querySelectorAll(
                    '#hosts-direct-dialog, #hosts-direct-dialog .portal-dialog-body, #hosts-direct-dialog .form-footer, ${selector}'
                )].map(element => [element.className, element.getBoundingClientRect().toJSON(), element.style.cssText,
                    element.scrollTop, element.scrollHeight, document.activeElement.id]))`);
                throw Error(error.message + '\n' + layout);
            }
        };

        await command('Page.navigate', {url: base + '/?section=hosts'});
        await waitFor("document.readyState === 'complete' && document.querySelector('#hosts-open-direct')", 'O catálogo não abriu.');
        await evaluate("document.querySelector('#hosts-open-direct').click()");
        await evaluate("document.querySelector('#hosts-direct-alias').focus({preventScroll: true})");
        await visible(220, 0, 'resize');
        await assertFits('#hosts-direct-alias', 'O teclado cobriu o alias, o diálogo ou o rodapé no celular.');

        await evaluate("document.querySelector('#hosts-direct-origin').focus({preventScroll: true})");
        await visible(225, 95, 'scroll');
        await assertFits('#hosts-direct-origin', 'O diálogo não acompanhou o teclado nem trouxe a URL para a área rolável.');
        const styled = await evaluate(`(() => {
            const alias = getComputedStyle(document.querySelector('#hosts-direct-alias'));
            const url = getComputedStyle(document.querySelector('#hosts-direct-origin'));
            return alias.backgroundColor === url.backgroundColor && alias.borderRadius === url.borderRadius
                && parseFloat(url.borderRadius) > 0 && parseFloat(url.fontSize) >= 16;
        })()`);
        if (!styled) throw Error('Os campos do modal não compartilham o estilo do portal.');

        await command('Emulation.setDeviceMetricsOverride', {width:820, height:720, deviceScaleFactor:1, mobile:true});
        await visible(320, 0, 'resize');
        await assertFits('#hosts-direct-origin', 'O diálogo ficou atrás do teclado no tablet.');
        await visible(720, 0, 'resize');
        await assertFits('#hosts-direct-origin', 'Fechar o teclado não restaurou a área do diálogo.');
    ''')
