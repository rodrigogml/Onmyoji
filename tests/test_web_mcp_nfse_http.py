"""Exercita o cadastro do A1 e o diagnóstico do ADN pelo portal autenticado."""

from __future__ import annotations

from base64 import b64encode
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import ssl
import sys
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, Request

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID, ObjectIdentifier

from tests.test_web_conversations_http import panel
from tests.test_web_keepass_http import configured_passwords, post_keepass
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in, tls_certificate
from tests.web_chromium import run_browser_check
from webui import start


ROOT = Path(__file__).resolve().parents[1]
NFSE = "/?section=mcp-nfse"
HEADERS = {"Accept": "application/json"}
CNPJ = "12345678000195"
SUBJECT = "Empresa de Teste"
IDENTITY = "EnsaioNFSe"
CUSTOM_ENTRY = "Certificados de teste/Filiais/Autenticação A1"
VAULT_PASSWORD = "senha-mestra-descartavel-da-fixture"
PFX_PASSWORD = " senha do pacote de teste ç "
ADN_PRIVATE_OUTPUT = "conteudo-fiscal-privado-da-fixture"


@pytest.fixture(scope="module")
def certificate_a1():
    """Gera a estrutura de um e-CNPJ para testes locais, com ou sem senha."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, SUBJECT)])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([
            x509.OtherName(ObjectIdentifier("2.16.76.1.3.3"), b"\x04\x0e" + CNPJ.encode("ascii")),
        ]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=True, key_encipherment=False, data_encipherment=False,
            key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False,
        ), critical=True)
        .add_extension(x509.CertificatePolicies([
            x509.PolicyInformation(ObjectIdentifier("2.16.76.1.2.1.9999"), None),
        ]), critical=False)
        .sign(key, hashes.SHA256())
    )

    def package(password: str) -> bytes:
        encryption = (serialization.BestAvailableEncryption(password.encode("utf-8"))
                      if password else serialization.NoEncryption())
        return pkcs12.serialize_key_and_certificates(b"nfse-fixture", key, certificate, None, encryption)

    return package


@pytest.fixture
def nfse_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")
    pykeepass = pytest.importorskip("pykeepass")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    source = Path("onmyoji-daemon/src/onmyoji_daemon")
    shutil.copytree(ROOT / source, tmp_path / source, ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 1\n[python]\nmode = "global"\nexecutable = {json.dumps(Path(sys.executable).as_posix())}\n'
        f'[shikigami]\nidentity = "{IDENTITY}"\n',
        encoding="utf-8",
    )
    directory = tmp_path / "configs" / "mcp"
    directory.mkdir()
    database = directory / "fiscal-fixture.kdbx"
    alternate = directory / "alternativo-fixture.kdbx"
    pykeepass.create_database(database, password=VAULT_PASSWORD)
    pykeepass.create_database(alternate, password=VAULT_PASSWORD)
    database_location = json.dumps(database.as_posix())
    alternate_location = json.dumps(alternate.as_posix())
    (directory / "credentials.toml").write_text(
        f'schema_version = 1\n[vaults.test.database]\nwindows = {database_location}\nlinux = {database_location}\n'
        '[vaults.test]\ncli_command = ["keepassxc-cli-fixture"]\n'
        f'[vaults.alternate.database]\nwindows = {alternate_location}\nlinux = {alternate_location}\n'
        '[vaults.alternate]\ncli_command = ["keepassxc-cli-fixture"]\n'
        '[profiles.fiscal]\nvault = "test"\n'
        '[profiles.restrito]\nvault = "test"\nallowed_entry_roots = ["Outro grupo"]\n'
        '[profiles.alternativo]\nvault = "alternate"\nallowed_entry_roots = ["Certificados de teste"]\n',
        encoding="utf-8",
    )
    with (tmp_path / source / "mcp/credentials/keepass.py").open("a", encoding="utf-8") as fixture:
        fixture.write(f"\nKeePassCredentialResolver._master_password = lambda self, profile: {VAULT_PASSWORD!r}\n")

    # O cofre e o PKCS#12 são lidos pelo backend real. A resposta do ADN é simulada.
    with (tmp_path / source / "mcp/nfse/client.py").open("a", encoding="utf-8") as fixture:
        fixture.write(
            '\ndef test_connection(a1, root):\n'
            '    return {"status": "no_documents", "raw_response": ' + repr(ADN_PRIVATE_OUTPUT) + '}\n'
        )
    cert, key = tls_certificate(tmp_path)
    trust = ssl.create_default_context(cafile=str(cert))
    with panel(php, tmp_path, monkeypatch, tls_context=start._tls_context(cert, key)) as (base, server):
        browser, cookies = new_browser(HTTPSHandler(context=trust))
        csrf = csrf_from(sign_in(browser, base, server=server))
        yield base, browser, csrf, database, trust, cookies


def private_response(body):
    assert all(value.strip() not in body for value in (VAULT_PASSWORD, PFX_PASSWORD, ADN_PRIVATE_OUTPUT))


def post_json(browser, base, fields):
    req = Request(base + NFSE, data=json.dumps(fields).encode("utf-8"),
                  headers={"Accept": "application/json", "Content-Type": "application/json"})
    try:
        response = browser.open(req, timeout=20)
    except HTTPError as error:
        response = error
    with response:
        body = response.read().decode("utf-8")
        private_response(body)
        assert response.headers.get_content_type() == "application/json"
        assert "no-store" in response.headers.get("Cache-Control", "")
        result = json.loads(body)
        private_response(json.dumps(result, ensure_ascii=False))
        return response.status, result


def open_nfse(browser, base):
    status, _, page = open_panel(browser, base, NFSE + "&vault_profile=fiscal")
    assert status == 200
    private_response(page)
    assert 'id="mcp-nfse-profiles"' in page
    assert 'id="mcp-nfse-unlock"' not in page
    assert 'data-keepass-scope=' not in page and 'name="grant"' not in page
    return page


def post_diagnosis(browser, base, csrf):
    status, headers, body = open_panel(browser, base, NFSE, {
        "action": "mcp-nfse:test", "csrf": csrf, "revision": "", "profile": "matriz", "vault_profile": "fiscal",
    }, headers=HEADERS)
    private_response(body)
    assert headers.get_content_type() == "application/json"
    return status, json.loads(body)


def test_a1_upload_requires_admin_csrf_and_an_allowed_valid_certificate(nfse_panel, certificate_a1):
    """As recusas de upload não modificam o KDBX."""
    base, browser, csrf, database, trust, _ = nfse_panel
    initial = database.read_bytes()
    alternate = database.with_name("alternativo-fixture.kdbx")
    alternate_initial = alternate.read_bytes()
    pfx = b64encode(certificate_a1(PFX_PASSWORD)).decode("ascii")
    fields = {
        "action": "mcp-nfse:save", "csrf": csrf, "revision": "", "profile": "matriz",
        "cnpj": CNPJ, "vault_profile": "fiscal", "pfx": pfx, "password": PFX_PASSWORD,
    }
    anonymous, _ = new_browser(HTTPSHandler(context=trust))
    assert open_panel(anonymous, base, NFSE, headers=HEADERS)[0] == 401
    assert post_json(anonymous, base, fields)[0] == 401
    assert post_json(browser, base, fields | {"csrf": "incorreto"})[0] == 403
    assert post_diagnosis(anonymous, base, csrf)[0] == 401
    assert post_diagnosis(browser, base, "incorreto")[0] == 403

    assert post_json(browser, base, fields | {"pfx": "caractere inv\u00e1lido !"})[0] in {400, 422}
    assert post_json(browser, base, fields | {"pfx": b64encode(b"0" * 65_537).decode("ascii")})[0] in {400, 413, 422}
    assert post_json(browser, base, fields | {"password": "incompatível"})[0] == 422
    assert post_json(browser, base, fields | {"vault_profile": "restrito"})[0] in {403, 422}
    status, rejected = post_json(browser, base, fields | {
        "vault_profile": "alternativo", "customize_credential_entry_path": "1",
        "credential_entry_path": "Outro grupo/A1",
    })
    assert status in {403, 422} and rejected["errorCode"] == "entry_denied"
    assert database.read_bytes() == initial
    assert alternate.read_bytes() == alternate_initial


@pytest.mark.parametrize(
    ("password", "keepass_screens_configured"),
    [(PFX_PASSWORD, True), ("", False)],
    ids=["arquivo-com-senha-telas-bloqueadas", "arquivo-sem-senha-telas-sem-configuracao"],
)
def test_a1_is_saved_in_keepass_and_used_for_read_only_diagnosis(
    nfse_panel, certificate_a1, password, keepass_screens_configured,
):
    """O cadastro e o diagnóstico usam o perfil configurado sem autorização da tela KeePass."""
    from pykeepass import PyKeePass

    base, browser, csrf, database, _, _ = nfse_panel
    if keepass_screens_configured:
        post_keepass(browser, base, csrf, "", "configure", namespace="keepass-access", **configured_passwords())
        for section, action in (("keepass", "keepass-settings:unlock"), ("keepass-access", "keepass-access:unlock")):
            status, _, page = open_panel(browser, base, f"/?section={section}")
            assert status == 200 and f'value="{action}"' in page
    assert 'id="mcp-nfse-add-button"' in open_nfse(browser, base)
    pfx = certificate_a1(password)
    encoded = b64encode(pfx).decode("ascii")
    fields = {
        "action": "mcp-nfse:save", "csrf": csrf, "revision": "", "profile": "matriz",
        "cnpj": "12.345.678/0001-95", "vault_profile": "fiscal", "pfx": encoded, "password": password,
    }
    status, saved = post_json(browser, base, fields)
    assert status == 200 and saved["ok"]
    assert encoded not in json.dumps(saved)

    keeper = PyKeePass(database, password=VAULT_PASSWORD)
    entry, = [entry for entry in keeper.entries if entry.attachments]
    assert entry.path == [IDENTITY, "MCP", "NFSe:matriz:CertificadoA1"]
    attachment, = entry.attachments
    assert attachment.data == pfx and (entry.password or "") == password
    persisted = database.read_bytes()
    assert pfx not in persisted and PFX_PASSWORD.encode("utf-8") not in persisted
    status, duplicate = post_json(browser, base, fields)
    assert status == 409 and duplicate["errorCode"] == "profile_exists"
    assert database.read_bytes() == persisted

    page = open_nfse(browser, base)
    assert "NFS-e Nacional" in page and f"{IDENTITY}/MCP/NFSe:matriz:CertificadoA1" in page
    assert SUBJECT in page and "matriz" in page
    status, result = post_diagnosis(browser, base, csrf)
    assert status == 200 and result["ok"]
    assert "ADN de Produção Restrita" in result["message"]["text"]
    assert "document" in result["message"]["text"].lower()
    assert database.read_bytes() == persisted

    entry.password = "senha incorreta salva no cofre"
    keeper.save()
    status, result = post_diagnosis(browser, base, csrf)
    assert status == 422 and not result["ok"]


def test_browser_uploads_a1_and_tests_the_saved_profile(nfse_panel, certificate_a1, tmp_path):
    """Personaliza a entrada, grava no cofre selecionado e testa o perfil pelo navegador."""
    from pykeepass import PyKeePass

    base, _, _, database, _, cookies = nfse_panel
    initial = database.read_bytes()
    fixture_path = tmp_path / "a1-sintetico.p12"
    fixture_path.write_bytes(certificate_a1(PFX_PASSWORD))
    run_browser_check(tmp_path, base, cookies, """
    const autoPath = (profile) => """ + json.dumps(f"{IDENTITY}/MCP/NFSe:") + """ + profile + ':CertificadoA1';
    const customEntry = """ + json.dumps(CUSTOM_ENTRY) + """;
    await command('Security.setIgnoreCertificateErrors', {ignore: true});
    await command('Network.enable');
    await command('Network.setBlockedURLs', {urls: ['*keepass-entry-path.js*']});
    await command('Page.navigate', {url: base + '/?section=visao-geral'});
    await waitFor("document.readyState === 'complete' && document.querySelector('[data-portal-view=visao-geral]')",
                  'Página inicial indisponível.');
    await evaluate(`{
        document.documentElement.dataset.previousShell = 'true';
        const link = document.createElement('a');
        link.href = '?section=mcp-nfse&vault_profile=fiscal';
        document.body.append(link);
        link.click();
    }`);
    await waitFor("document.querySelector('#keepass-entry-reload a')", 'Uma aba sem o script deve oferecer recarregamento.');
    await evaluate(`{
        if (document.querySelector('#mcp-nfse-add-button')) throw new Error('A aba desatualizada apresentou um formulário inutilizável.');
    }`);
    await command('Network.setBlockedURLs', {urls: []});
    await evaluate("document.querySelector('#keepass-entry-reload a').click()");
    await waitFor("document.readyState === 'complete' && document.querySelector('#mcp-nfse-add-button')",
                  'Cadastro do A1 indisponível.');
    await evaluate(`{
        if (document.documentElement.dataset.previousShell || document.documentElement.dataset.keepassEntryPathReady !== '1') {
            throw new Error('O recarregamento precisa inicializar os controles.');
        }
        document.documentElement.dataset.reloadedShell = 'true';
        document.querySelector('a.section-link[href="?section=visao-geral"]').click();
    }`);
    await waitFor("document.querySelector('[data-portal-view=visao-geral]')", 'Visão geral indisponível após recarregar.');
    await evaluate(`{
        const link = document.createElement('a');
        link.href = '?section=mcp-nfse&vault_profile=fiscal';
        document.body.append(link);
        link.click();
    }`);
    await waitFor("document.querySelector('#mcp-nfse-add-button')", 'A navegação com os scripts atuais deve abrir o cadastro.');
    await evaluate(`{
        if (!document.documentElement.dataset.reloadedShell) throw new Error('A navegação atual deve manter a página carregada.');
        const panel = document.querySelector('#mcp-nfse-profiles');
        const title = panel.querySelector('h2')?.textContent ?? '';
        if (!title.includes('Perfis') || title.includes('Produção Restrita') || !panel.innerText.includes('Nenhum perfil')) {
            throw new Error('A tela deve apresentar o cadastro de perfis.');
        }
    }`);
    await evaluate("document.querySelector('#mcp-nfse-add-button').click()");
    await waitFor("document.querySelector('#mcp-nfse-add[open]')", 'Formulário do A1 indisponível.');
    await evaluate(`((expectedDefault, expectedNamedPath, chosenPath) => {
        const form = document.querySelector('#mcp-nfse-form');
        if (form.elements.grant || !form.querySelector('input[data-portal-secret="password"]')) {
            throw new Error('O formulário deve pedir apenas a senha do arquivo A1.');
        }
        const entry = form.elements.credential_entry_path;
        const customize = form.elements.customize_credential_entry_path;
        const vault = form.elements.vault_profile;
        const hint = form.querySelector('#mcp-nfse-entry-hint');
        if (form.elements.profile.value !== 'default' || !entry.disabled || entry.value !== expectedDefault || customize.checked) {
            throw new Error('O nome default deve preencher a entrada automática desabilitada.');
        }
        const disabledBackground = getComputedStyle(entry).backgroundColor;
        if (!hint.checkVisibility()) throw new Error('A descrição do caminho automático deve ser visível.');
        form.elements.profile.value = 'matriz';
        form.elements.profile.dispatchEvent(new Event('input', {bubbles: true}));
        if (!entry.disabled || entry.value !== expectedNamedPath || new FormData(form).has('credential_entry_path')) {
            throw new Error('O caminho padrão deve acompanhar o nome e ficar fora dos dados editáveis.');
        }
        customize.click();
        if (entry.disabled) throw new Error('A opção de personalização deve habilitar a entrada.');
        if (hint.checkVisibility()) throw new Error('O aviso de caminho automático deve sumir no modo personalizado.');
        if (getComputedStyle(entry).backgroundColor === disabledBackground) {
            throw new Error('A aparência da entrada deve distinguir os estados desabilitado e editável.');
        }
        entry.value = chosenPath;
        entry.dispatchEvent(new Event('input', {bubbles: true}));
        customize.click();
        if (!entry.disabled || entry.value !== expectedNamedPath) throw new Error('O padrão deve ser restaurado.');
        customize.click();
        entry.value = chosenPath;
        if (vault.tagName !== 'SELECT') throw new Error('O perfil KeePass deve ser selecionável.');
        vault.value = 'alternativo';
        vault.dispatchEvent(new Event('change', {bubbles: true}));
        if (vault.value !== 'alternativo') throw new Error('O seletor KeePass deve incluir os outros cofres configurados.');
        form.elements.cnpj.value = '12.345.678/0001-95';
    })(${JSON.stringify(autoPath('default'))}, ${JSON.stringify(autoPath('matriz'))}, ${JSON.stringify(customEntry)})`);
    const {root} = await command('DOM.getDocument');
    const {nodeId} = await command('DOM.querySelector', {nodeId: root.nodeId, selector: '#mcp-nfse-certificate'});
    await command('DOM.setFileInputFiles', {nodeId, files: [""" + json.dumps(str(fixture_path)) + """]});
    const errors = await evaluate(`[...document.querySelector('#mcp-nfse-form').elements]
        .filter(field => !field.validity.valid)
        .map(field => field.name + ': ' + field.validationMessage).join(', ')`);
    if (errors) throw new Error(errors);
    const packagePassword = """ + json.dumps(PFX_PASSWORD) + """;
    await evaluate(`{
        const form = document.querySelector('#mcp-nfse-form');
        const secret = form.querySelector('[data-portal-secret="password"]');
        if (secret.type !== 'text' || secret.autocomplete !== 'off' || secret.hasAttribute('name')
            || !secret.checkVisibility() || getComputedStyle(secret).getPropertyValue('-webkit-text-security') !== 'disc'
            || form.querySelector('input[type="password"]')) {
            throw new Error('A senha do arquivo deve usar um campo mascarado fora dos controles de login.');
        }
        secret.value = ${JSON.stringify(packagePassword)};
        if (new FormData(form).has('password')) throw new Error('O envio nativo não deve levar a senha.');
        document.querySelector('#mcp-nfse-save').click();
        if (secret.value !== '') throw new Error('O portal deve limpar a senha no envio.');
    }`);
    try {
        await waitFor(`document.querySelector('#mcp-nfse-profile-matriz')?.innerText.includes(${JSON.stringify(customEntry)})`,
                      'Perfil ou entrada KeePass ausente após o cadastro.');
    } catch (error) {
        throw new Error(error.message + ' ' + await evaluate('document.body.innerText'));
    }
    await waitFor("new URL(location.href).searchParams.get('vault_profile') === 'alternativo'",
                  'O cofre selecionado precisa permanecer no endereço da lista.');
    await evaluate("document.querySelector('#mcp-nfse-test-matriz').click()");
    await waitFor("document.body.innerText.includes('Conexão com o ADN de Produção Restrita confirmada')",
                  'Diagnóstico do ADN ausente.');
    """)
    assert database.read_bytes() == initial
    alternate = database.with_name("alternativo-fixture.kdbx")
    entry, = PyKeePass(alternate, password=VAULT_PASSWORD).entries
    assert entry.path == CUSTOM_ENTRY.split("/")
    assert entry.password == PFX_PASSWORD
    assert entry.attachments[0].data == fixture_path.read_bytes()
