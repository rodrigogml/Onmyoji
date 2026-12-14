"""Fluxo administrativo de SSH pelo portal com cofre descartável."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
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
        "username": "operador", "auth_mode": "certificate", "credential_profile": "operacional",
        "customize_credential_entry_path": "1", "credential_entry_path": "SSH/servidor",
        "key_attachment": "id_ed25519", "certificate_attachment": "id_ed25519-cert.pub",
        "passphrase_field": "password", "readable_roots": "C:/Dados/A\nC:/Dados/B"}
SERVER = {key: FORM[key] for key in ("name", "host", "port")}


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
    status, refused = submit("create", initial, **FORM, confirmed_fingerprint="valor-forjado")
    assert status == 422 and refused["errorCode"] == "host_confirmation_required"
    status, preview = submit("probe_host", initial, **SERVER, editor_action="create")
    assert status == 200 and preview["sshHostPreview"]["fingerprint"].startswith("SHA256:"), preview
    assert not config.exists() and not known_hosts.exists()
    ticket = preview["sshHostPreview"]["ticket"]
    assert submit("create", initial, **FORM, host_ticket="invalido")[0] == 409
    status, saved = submit("create", initial, **FORM, host_ticket=ticket)
    assert status == 200 and 'id="mcp-ssh-profile-servidor"' in saved["markup"]
    assert 'aria-checked="false" aria-label="Ativação do perfil servidor"' in saved["markup"]
    assert known_hosts.read_text(encoding="utf-8").startswith("[servidor.example.test]:2222 ssh-rsa ")
    profile = tomllib.loads(config.read_text(encoding="utf-8"))["profiles"]["servidor"]
    assert profile["certificate_attachment"] == FORM["certificate_attachment"]
    assert profile["passphrase_field"] == "password" and profile["readable_roots"] == ["C:/Dados/A", "C:/Dados/B"]
    current = revision(saved["markup"])
    assert submit("create", current, **FORM, host_ticket=ticket)[0] == 409
    assert submit("test", current, name="servidor")[0] == 200
    status, active = submit("enable", current, name="servidor")
    assert status == 200 and 'aria-checked="true" aria-label="Ativação do perfil servidor"' in active["markup"]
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
        return json.loads(payload)

    initial = revision(page)
    ticket = submit("probe_host", initial, **SERVER, editor_action="create")["sshHostPreview"]["ticket"]
    password = "  senha de teste com espaços  "
    values = {**FORM, "auth_mode": "password", "password_field": "password", "customize_credential_entry_path": "0"}
    saved = submit("create", initial, **values, host_ticket=ticket, password=password)["markup"]
    assert password not in saved and password.strip() not in (directory / "ssh.toml").read_text(encoding="utf-8")
    assert "mcp-ssh-password-editor" not in saved and "MCP/SSH/servidor" in saved
    vault = PyKeePass(database, password=VAULT_PASSWORD)
    entry = vault.find_entries(title="servidor", first=True)
    assert entry.password == password
    updated = submit("edit", revision(saved), **values, password="outra senha", replace_credentials="1")
    assert "outra senha" not in updated["markup"]
    vault.reload()
    assert vault.find_entries(title="servidor", first=True).password == "outra senha"


def test_ssh_browser_displays_confirmation_and_profile(ssh_panel, tmp_path):
    from pykeepass import PyKeePass

    ssh_keygen = shutil.which("ssh-keygen")
    if not ssh_keygen:
        pytest.skip("ssh-keygen indisponível para gerar o certificado de teste.")
    base, _, cookies, directory, database = ssh_panel
    key, ca = tmp_path / "test-user-key", tmp_path / "test-ca"
    passphrase = "passphrase de teste"
    for path, secret in ((key, passphrase), (ca, "")):
        subprocess.run([ssh_keygen, "-q", "-t", "ed25519", "-N", secret, "-f", str(path)], check=True)
    subprocess.run([ssh_keygen, "-q", "-s", str(ca), "-I", "fixture", "-n", "operador", str(key) + ".pub"], check=True)
    certificate = tmp_path / "test-user-key-cert.pub"
    renewal = tmp_path / "renewed.pub"
    shutil.copyfile(str(key) + ".pub", renewal)
    subprocess.run([ssh_keygen, "-q", "-s", str(ca), "-I", "renewal", "-n", "operador", str(renewal)], check=True)
    renewed_certificate = tmp_path / "renewed-cert.pub"
    files = json.dumps([str(key), str(certificate), str(renewed_certificate)])
    run_browser_check(tmp_path, base, cookies, f"const files = {files};\n" + r"""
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
             host: 'servidor.example.test', username: 'operador', credential_profile: 'operacional', passphrase: 'passphrase de teste'})) {
            form.elements[key].value = value;
        }
        form.elements.name.dispatchEvent(new Event('input', {bubbles: true}));
        const entry = form.elements.credential_entry_path;
        const personalize = form.elements.customize_credential_entry_path;
        if (!entry.disabled || entry.value !== 'MCP/SSH/servidor') throw new Error('O caminho padrão precisa acompanhar o nome.');
        personalize.click();
        if (entry.disabled) throw new Error('Personalizar precisa liberar a edição do caminho.');
        entry.value = 'SSH/Certificados/servidor';
        form.elements.auth_mode.value = 'certificate';
        form.elements.auth_mode.dispatchEvent(new Event('change', {bubbles: true}));
        if (form.elements.password.getClientRects().length) throw new Error('O modo certificado não pode exibir a senha SSH.');
    }`);
    const doc = await command('DOM.getDocument');
    for (const [field, file] of [['private_key_file', files[0]], ['certificate_file', files[1]]]) {
        const {nodeId} = await command('DOM.querySelector', {nodeId: doc.root.nodeId, selector: `[data-portal-json-file="${field}"]`});
        await command('DOM.setFileInputFiles', {nodeId, files: [file]});
    }
    await evaluate(`document.getElementById('mcp-ssh-create-form').requestSubmit()`);
    await waitFor(`document.querySelector('#mcp-ssh-create[open] [data-mcp-ssh-fingerprint]')?.textContent.startsWith('SHA256:')`,
        'A impressão digital precisa aparecer antes da gravação.');
    await evaluate(`{
        const form = document.getElementById('mcp-ssh-create-form');
        if (form.querySelector('[data-portal-json-file="certificate_file"]').files.length !== 1) throw new Error('O certificado precisa permanecer selecionado.');
        form.querySelector('[data-mcp-ssh-accept]').click();
        form.requestSubmit();
    }`);
    await waitFor(`document.querySelector('#mcp-ssh-profile-servidor') && !document.querySelector('dialog[open]')`, 'O perfil não apareceu no catálogo.');
    await command('Emulation.setDeviceMetricsOverride', {width: 320, height: 800, deviceScaleFactor: 1, mobile: true});
    const catalogLayout = `(() => {
        const row = document.querySelector('#mcp-ssh-profile-servidor');
        const table = row.closest('table');
        const profile = row.querySelector('th').getBoundingClientRect();
        const actionCell = row.querySelector('td').getBoundingClientRect();
        const actions = row.querySelector('.catalog-row-actions').getBoundingClientRect();
        const buttons = Array.from(row.querySelectorAll('.catalog-row-actions button'), button => button.getBoundingClientRect());
        return {
            columns: Array.from(table.querySelectorAll('thead th'), heading => heading.textContent.trim()).join(', '),
            stacked: actionCell.top >= profile.bottom && Math.abs(actionCell.width - profile.width) < 1,
            wrapped: buttons.at(-1).top > buttons[0].top,
            aligned: Math.abs(buttons.at(-1).right - actions.right) < 1,
            fits: buttons.length === 5 && buttons.every(button => button.left >= actions.left - 1 && button.right <= actions.right + 1)
                && table.getBoundingClientRect().right <= innerWidth,
        };
    })()`;
    const mobile = await evaluate(catalogLayout);
    if (mobile.columns !== 'Perfil, Ações' || !mobile.stacked || !mobile.aligned || !mobile.fits) {
        throw new Error('Catálogo de SSH apertado no celular: ' + JSON.stringify(mobile));
    }
    await command('Emulation.setDeviceMetricsOverride', {width: 1280, height: 900, deviceScaleFactor: 1, mobile: false});
    const desktop = await evaluate(catalogLayout);
    if (desktop.stacked || !desktop.aligned || !desktop.fits) throw new Error('Colunas do catálogo de SSH desalinhadas: ' + JSON.stringify(desktop));
    await evaluate(`document.getElementById('mcp-ssh-profiles').style.maxInlineSize = '15rem'`);
    const narrow = await evaluate(catalogLayout);
    if (!narrow.stacked || !narrow.wrapped || !narrow.aligned || !narrow.fits) {
        throw new Error('Os botões precisam se ajustar à largura do painel: ' + JSON.stringify(narrow));
    }
    await evaluate(`document.getElementById('mcp-ssh-profiles').style.removeProperty('max-inline-size')`);
    await evaluate(`document.querySelector('#mcp-ssh-edit-servidor').click()`);
    await waitFor(`document.querySelector('#mcp-ssh-editor-servidor[open] input[name="host"]')?.value === 'servidor.example.test'`,
        'A edição precisa usar a configuração salva.');
    if (!await evaluate(`document.getElementById('mcp-ssh-editor-servidor-form').elements.customize_credential_entry_path.checked`)) {
        throw new Error('A edição precisa preservar o caminho KeePass personalizado.');
    }
    const editor = '#mcp-ssh-editor-servidor-form';
    const editDocument = await command('DOM.getDocument');
    const {nodeId} = await command('DOM.querySelector', {nodeId: editDocument.root.nodeId,
        selector: editor + ' [data-portal-json-file="certificate_file"]'});
    await command('DOM.setFileInputFiles', {nodeId, files: [files[2]]});
    await evaluate(`{
        const form = document.querySelector('${editor}');
        form.elements.replace_credentials.click();
        form.requestSubmit();
    }`);
    await waitFor(`!document.querySelector('dialog[open]')`, 'A edição precisa salvar o certificado renovado.');
    """)
    vault = PyKeePass(database, password=VAULT_PASSWORD)
    entry = vault.find_entries(title="servidor", first=True)
    assert entry.path == ["SSH", "Certificados", "servidor"] and entry.password == passphrase
    assert {attachment.filename: attachment.data for attachment in entry.attachments} == {
        "id_ssh": key.read_bytes(), "id_ssh-cert.pub": renewed_certificate.read_bytes()
    }
    profile = tomllib.loads((directory / "ssh.toml").read_text(encoding="utf-8"))["profiles"]["servidor"]
    assert profile["certificate_attachment"] == "id_ssh-cert.pub" and profile["passphrase_field"] == "password"
