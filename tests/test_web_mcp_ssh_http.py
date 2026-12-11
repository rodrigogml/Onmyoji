"""Fluxo administrativo de SSH pelo portal com cofre descartável."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys
import tomllib

import pytest

from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


ROOT = Path(__file__).resolve().parents[1]
PAGE = "/?menu=settings&section=mcp-ssh"
HEADERS = {"Accept": "application/json"}
VAULT_PASSWORD = "senha descartável do teste"
FORM = {"name": "servidor", "description": "Servidor de teste", "host": "servidor.example.test", "port": "2222",
        "username": "operador", "auth_mode": "key", "credential_profile": "operacional",
        "credential_entry_path": "SSH/servidor", "key_attachment": "id_ed25519", "certificate_attachment": "id_ed25519-cert.pub",
        "passphrase_field": "password", "readable_roots": "C:/Dados/A\nC:/Dados/B"}


@pytest.fixture
def ssh_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    pykeepass = pytest.importorskip("pykeepass")
    paramiko = pytest.importorskip("paramiko")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon" / "src", tmp_path / "onmyoji-daemon" / "src")
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 1\n[python]\nmode = "global"\nexecutable = {json.dumps(Path(sys.executable).as_posix())}\n', encoding="utf-8",
    )
    directory = tmp_path / "configs/mcp"
    directory.mkdir()
    database = tmp_path / "ssh-fixture.kdbx"
    pykeepass.create_database(database, password=VAULT_PASSWORD)
    location = json.dumps(database.as_posix())
    (directory / "credentials.toml").write_text(
        f'schema_version = 1\n[vaults.test.database]\nwindows = {location}\nlinux = {location}\n'
        '[vaults.test]\ncli_command = ["keepassxc-cli-ssh-fixture"]\n[profiles.operacional]\nvault = "test"\n', encoding="utf-8",
    )
    keyfile = tmp_path / "server-key"
    paramiko.RSAKey.generate(1024).write_private_key_file(str(keyfile))
    source = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/mcp"
    with (source / "credentials/keepass.py").open("a", encoding="utf-8") as output:
        output.write(f"\nKeePassCredentialResolver._master_password = lambda self, profile: {VAULT_PASSWORD!r}\n")
    with (source / "ssh/service.py").open("a", encoding="utf-8") as output:
        output.write(f"""
def fixture_key(host, port):
    import paramiko
    key = paramiko.RSAKey.from_private_key_file({str(keyfile)!r})
    return key, host_key_fingerprint(key)

def fixture_test(self, profile, defaults, **kwargs):
    if profile['username'] == 'recusado':
        raise SshError('ssh_authentication', 'O servidor SSH recusou a autenticação.')

fetch_host_key = fixture_key
SshService.test_profile = fixture_test
""")
    with panel(php, tmp_path, monkeypatch) as (base, server):
        browser, cookies = new_browser()
        sign_in(browser, base, server=server)
        yield base, browser, cookies, directory, database


def revision(markup):
    return re.search(r'name="revision" value="([a-f0-9]{64})"', markup)[1]


def test_ssh_catalog_confirms_host_and_preserves_last_valid_profile(ssh_panel):
    base, browser, _, directory, _ = ssh_panel
    config = directory / "ssh.toml"
    known_hosts = directory / "ssh/known_hosts"
    anonymous, _ = new_browser()
    assert open_panel(anonymous, base, PAGE, headers=HEADERS)[0] == 401
    _, _, page = open_panel(browser, base, PAGE)

    def submit(action, current, **fields):
        form = {"action": f"mcp-ssh:{action}", "csrf": csrf_from(page), "revision": current, **fields}
        status, _, payload = open_panel(browser, base, PAGE, form, headers=HEADERS)
        return status, json.loads(payload)

    initial = revision(page)
    assert submit("create", initial, **FORM, csrf="invalido")[0] == 403
    status, preview = submit("create", initial, **FORM, confirmed_fingerprint="valor-forjado")
    assert status == 200 and "SHA256:" in preview["markup"], preview
    assert not config.exists() and not known_hosts.exists()
    ticket = re.search(r'name="ticket" value="([a-f0-9]{64})"', preview["markup"])[1]
    assert submit("confirm_host", initial, ticket="invalido")[0] == 409
    status, saved = submit("confirm_host", initial, ticket=ticket)
    assert status == 200 and 'id="mcp-ssh-profile-servidor"' in saved["markup"]
    assert "Inativo" in saved["markup"]
    assert known_hosts.read_text(encoding="utf-8").startswith("[servidor.example.test]:2222 ssh-rsa ")
    profile = tomllib.loads(config.read_text(encoding="utf-8"))["profiles"]["servidor"]
    assert profile["certificate_attachment"] == FORM["certificate_attachment"]
    assert profile["passphrase_field"] == "password" and profile["readable_roots"] == ["C:/Dados/A", "C:/Dados/B"]
    current = revision(saved["markup"])
    assert submit("confirm_host", current, ticket=ticket)[0] == 409
    assert submit("test", current, name="servidor")[0] == 200
    status, active = submit("enable", current, name="servidor")
    assert status == 200 and "Ativo" in active["markup"]
    current = revision(active["markup"])
    assert submit("disable", initial, name="servidor")[0] == 409
    before = config.read_bytes()
    rejected, payload = submit("edit", current, **{**FORM, "username": "recusado"})
    assert rejected == 422 and payload["errorCode"] == "ssh_authentication"
    assert config.read_bytes() == before
    assert submit("remove", current, name="servidor", confirm="1")[0] == 200
    assert tomllib.loads(config.read_text(encoding="utf-8")).get("profiles", {}) == {}
    assert known_hosts.exists()


def test_ssh_password_is_stored_only_in_keepass(ssh_panel):
    from pykeepass import PyKeePass

    base, browser, _, directory, database = ssh_panel
    _, _, page = open_panel(browser, base, PAGE)

    def submit(action, current, **fields):
        status, _, payload = open_panel(browser, base, PAGE, {"action": f"mcp-ssh:{action}", "csrf": csrf_from(page),
            "revision": current, **fields}, headers=HEADERS)
        assert status == 200, payload
        return json.loads(payload)["markup"]

    initial = revision(page)
    preview = submit("create", initial, **{**FORM, "auth_mode": "password", "password_field": "password"})
    ticket = re.search(r'name="ticket" value="([a-f0-9]{64})"', preview)[1]
    current = revision(submit("confirm_host", initial, ticket=ticket))
    editor = submit("password_check", current, name="servidor")
    ticket = re.search(r'name="password_ticket" value="([a-f0-9]{64})"', editor)[1]
    password = "  senha de teste com espaços  "
    saved = submit("password_save", current, name="servidor", password_ticket=ticket, password=password)
    assert password not in saved and password.strip() not in (directory / "ssh.toml").read_text(encoding="utf-8")
    entry = PyKeePass(database, password=VAULT_PASSWORD).find_entries(title="servidor", first=True)
    assert entry.password == password


def test_ssh_browser_displays_confirmation_and_profile(ssh_panel, tmp_path):
    base, _, cookies, _directory, _database = ssh_panel
    run_browser_check(tmp_path, base, cookies, r"""
    await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 800, deviceScaleFactor: 1, mobile: true});
    await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-email'});
    await waitFor(`document.querySelector('a[href="?section=mcp-ssh"]')?.closest('.navigation-group')
        ?.querySelector('p')?.textContent.trim() === 'MCP: Ferramentas'`, 'SSH precisa estar em MCP: Ferramentas.');
    await evaluate(`document.querySelector('a[href="?section=mcp-ssh"]').click()`);
    await waitFor(`document.readyState === 'complete' && document.querySelector('#mcp-ssh-add')`, 'Cadastro de SSH indisponível.');
    await evaluate(`document.querySelector('#mcp-ssh-add').click()`);
    await waitFor(`document.querySelector('#mcp-ssh-create[open]')`, 'O diálogo de cadastro não abriu.');
    await evaluate(`{
        const dialog = document.getElementById('mcp-ssh-create');
        if (dialog.getBoundingClientRect().width > window.innerWidth) throw new Error('Diálogo excede a viewport.');
        const form = document.getElementById('mcp-ssh-create-form');
        for (const [key, value] of Object.entries({name: 'servidor', description: 'Servidor de teste',
             host: 'servidor.example.test', username: 'operador', credential_entry_path: 'SSH/servidor'})) {
            form.elements[key].value = value;
        }
        form.requestSubmit();
    }`);
    await waitFor(`document.querySelector('#mcp-ssh-confirm-host[open] code')?.textContent.startsWith('SHA256:')`,
        'A impressão digital precisa aparecer antes da gravação.');
    await evaluate(`document.querySelector('#mcp-ssh-confirm-host-form').requestSubmit()`);
    await waitFor(`document.querySelector('#mcp-ssh-profile-servidor') && !document.querySelector('dialog[open]')`, 'O perfil não apareceu no catálogo.');
    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
    await evaluate(`document.querySelector('#mcp-ssh-edit-servidor').click()`);
    await waitFor(`document.querySelector('#mcp-ssh-editor-servidor[open] input[name="host"]')?.value === 'servidor.example.test'`,
        'A edição precisa usar a configuração salva.');
    """)
