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
        ):
            state["tunnels"][alias] = {"destination_type": kind, "hostname": hostname, "enabled": True,
                                      "configuration_pending": False, "tunnel_id": "fixture"}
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
    assert "via.example.com · akuma" in page
    assert "outro.example.com · painel-alternativo" in page
    assert "externo.example.com" not in page
    assert page.count('name="alias"') == 1
    assert '<h2 id="hosts-direct-title">Cadastrar host</h2>' in page
    assert 'Cadastrar host direto' not in page
    assert 'data-portal-pattern-max-length="64"' in page
    assert "Um exemplo válido é akuma-web." in page
    assert all(f'id="hosts-{panel}"' not in page for panel in ("defaults", "validation", "import"))
    csrf = csrf_from(page)

    def post(action, revision="0", *, token=csrf, expected=200, **fields):
        code, _, body = open_panel(browser, base_url, page_path, {
            "action": "hosts:" + action, "revision": revision, "csrf": token, **fields,
        }, headers={"Accept": "application/json"})
        assert code == expected, body
        return json.loads(body)

    catalog = PublicHostCatalog(tmp_path)
    direct = {"alias": "akuma", "origin": "https://via.example.com"}
    denied = post("save", token="invalid", expected=403, **direct)
    assert not denied["ok"] and not catalog.path.exists()
    invalid = post("save", expected=422, **{**direct, "alias": "-akuma"})
    assert invalid["errorCode"] == "invalid_alias" and "Comece o alias" in invalid["message"]["text"]
    too_long = post("save", expected=422, **{**direct, "alias": "a" * 65})
    assert too_long["errorCode"] == "invalid_alias_length" and "Você digitou 65" in too_long["message"]["text"]
    assert not catalog.path.exists()

    saved = post("save", **direct)
    assert saved["ok"] and saved["fragments"] == ["portal-view"]
    assert "https://via.example.com" in saved["markup"]
    before = catalog.read()
    collision = post("link_tunnel", "1", expected=422, tunnel_route="akuma|via.example.com")
    assert collision["errorCode"] == "duplicate_alias" and collision["fragments"] == []
    assert "Já existe um host cadastrado com o alias akuma." in collision["message"]["text"]
    rejected = post("link_tunnel", "1", expected=422, tunnel_route="externo|externo.example.com")
    assert rejected["errorCode"] == "invalid_tunnel_destination"
    assert catalog.read() == before

    invalid_rename = post("rename", "1", expected=422, alias="akuma", new_alias="Akuma")
    assert invalid_rename["errorCode"] == "invalid_alias"
    renamed = post("rename", "1", alias="akuma", new_alias="meu-painel")
    assert renamed["ok"] and 'id="host-meu-painel"' in renamed["markup"]
    same_url = post("link_tunnel", "2", expected=422, tunnel_route="akuma|via.example.com")
    assert same_url["errorCode"] == "duplicate_origin" and "https://via.example.com" in same_url["message"]["text"]
    assert "host meu-painel" in same_url["message"]["text"]

    tunnel_route = "painel-alternativo|outro.example.com"
    tunnel = post("link_tunnel", "2", tunnel_route=tunnel_route, alias="ignorado")
    assert tunnel["ok"] and "https://outro.example.com" in tunnel["markup"]
    assert 'id="hosts-open-edit-meu-painel"' in tunnel["markup"]
    assert 'id="hosts-open-edit-painel-alternativo"' not in tunnel["markup"]
    assert 'id="hosts-edit-painel-alternativo"' not in tunnel["markup"]
    hosts = catalog.read()["hosts"]
    assert set(hosts) == {"meu-painel", "painel-alternativo"}
    assert hosts["meu-painel"]["access"] == {"type": "direct"}
    assert hosts["painel-alternativo"]["access"] == {
        "type": "tunnel", "tunnel_alias": "painel-alternativo", "route": "outro.example.com",
    }
    repeat = post("link_tunnel", "3", expected=422, tunnel_route=tunnel_route)
    assert repeat["errorCode"] == "duplicate_alias"
    same_url = post("save", "3", expected=422, alias="outro", origin="https://OUTRO.example.com.:443/")
    assert same_url["errorCode"] == "duplicate_origin" and "host painel-alternativo" in same_url["message"]["text"]
    read_only = post("rename", "3", expected=422, alias="painel-alternativo", new_alias="outro")
    assert read_only["errorCode"] == "tunnel_alias_read_only"
    duplicate = post("rename", "3", expected=422, alias="meu-painel", new_alias="painel-alternativo")
    assert duplicate["errorCode"] == "duplicate_alias"
    assert catalog.read()["hosts"] == hosts
    catalog.bind("mini-apps", 3, host="painel-alternativo")
    refused = post("delete", "4", expected=422, alias="painel-alternativo")
    assert refused["errorCode"] == "host_in_use" and "Mini Apps" in refused["message"]["text"]
    catalog.bind("mini-apps", 4, host=None)
    deleted = post("delete", "5", alias="painel-alternativo")
    assert deleted["ok"] and 'id="host-painel-alternativo"' not in deleted["markup"]
    assert set(catalog.read()["hosts"]) == {"meu-painel"}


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
        const tunnel = '#hosts-tunnel-dialog';
        const alias = direct + ' input[name=alias]';
        const route = tunnel + ' select[name=tunnel_route]';

        await resize(1366);
        await command('Page.navigate', {url: base + '/?section=hosts'});
        await waitFor("document.readyState === 'complete' && document.querySelector('#hosts-open-direct')", 'O catálogo não abriu.');
        await click('#hosts-open-direct');
        await waitFor('document.activeElement === ' + element(alias), 'O alias não recebeu o foco.');
        await write(direct + ' input[name=origin]', 'https://via.example.com');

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
        await click('#hosts-open-tunnel');
        await waitFor("document.querySelector('#hosts-tunnel-dialog').open", 'O diálogo de túnel não abriu.');
        if (!await evaluate("(() => { const dialog = document.querySelector('#hosts-tunnel-dialog').getBoundingClientRect(); "
            + "const button = document.querySelector('#hosts-open-direct').getBoundingClientRect(); "
            + "return [dialog, button].every(({left, right}) => left >= 0 && right <= innerWidth); })()")) {
            throw Error('O diálogo ou a ação ultrapassou a tela de 320 px.');
        }
        await write(route, 'akuma|via.example.com');
        await submit(tunnel);
        await waitFor(errorIncludes(tunnel, 'Já existe um host cadastrado com o alias akuma'),
            'A colisão de alias não apareceu no diálogo.');
        await write(route, 'painel-alternativo|outro.example.com');
        await submit(tunnel);
        await waitFor("!document.querySelector('#hosts-tunnel-dialog').open && document.querySelector('#host-painel-alternativo')",
            'O vínculo não atualizou a tabela com o alias do túnel.');

        if (await evaluate('Boolean(' + element('#hosts-open-edit-painel-alternativo') + ')')) {
            throw Error('O host vinculado a um túnel ofereceu edição.');
        }
        await click('#hosts-open-direct');
        await write(alias, 'outro');
        await write(direct + ' input[name=origin]', 'https://OUTRO.example.com.:443/');
        await submit(direct);
        await waitFor(errorIncludes(direct, 'já está cadastrado no host painel-alternativo'), 'A URL duplicada não foi rejeitada no diálogo.');
        await click(direct + ' [data-portal-close-dialog]');

        const edit = '#hosts-edit-akuma';
        await click('#hosts-open-edit-akuma');
        await waitFor(element(edit + ' input[name=new_alias]') + "?.value === 'akuma'", 'O alias direto não veio preenchido.');
        await write(edit + ' input[name=new_alias]', 'painel');
        await submit(edit);
        await waitFor(element('#host-painel') + "?.textContent.includes('https://via.example.com')",
            'O novo alias direto não preservou a URL.');

        const remove = '#hosts-delete-painel-alternativo';
        await click('#hosts-open-delete-painel-alternativo');
        await waitFor('document.activeElement === ' + element(remove + ' [data-portal-close-dialog]'), 'O foco deve começar em Cancelar.');
        await click(remove + ' [data-portal-close-dialog]');
        await waitFor('document.activeElement === ' + element('#hosts-open-delete-painel-alternativo'), 'Cancelar não devolveu o foco.');
        await click('#hosts-open-delete-painel-alternativo');
        await submit(remove);
        await waitFor('!' + element('#host-painel-alternativo') + ' && document.activeElement === ' + element('#hosts-open-direct'),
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
