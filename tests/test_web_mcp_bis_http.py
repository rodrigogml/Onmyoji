"""Exercita os perfis BIS no portal com cofres descartáveis e clientes Java simulados."""
from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from onmyoji_daemon.mcp.configuration import McpConfiguration
from tests.test_web_mcp_profile_catalog_http import HEADERS, PASSWORD, profile_panel, revision
from tests.web_admin_http import csrf_from, new_browser, open_panel
from tests.web_chromium import run_browser_check


WILDFLY = ("login-wildfly-teste", "senha-wildfly-teste")
BIS10 = ("login-financeiro-teste", "senha-financeiro-teste")


def _seed_client(root: Path, integration: str) -> None:
    """Simula uma instalação já configurada no terminal e um perfil legado."""
    directory = root / integration
    directory.mkdir()
    jar = directory / "cliente.jar"
    jar.touch()
    config = McpConfiguration(root)
    document = getattr(config, integration)()
    document["defaults"]["timeout_seconds"] = 57
    profile = {
        "description": "Perfil existente com um nome longo para testar a exibição em telas pequenas.",
        "enabled": False, "host": "localhost", "port": 8080, "jar_path": str(jar), "working_dir": str(directory),
    }
    if integration == "bis2cmd":
        profile.update(credential_profile="operacional", credential_entry_path="Legado/WildFly",
                       username_field="username", password_field="password", java_options="-Xmx256m",
                       readable_roots=[], writable_roots=[])
    else:
        (directory / "libs").mkdir()
        profile.update(locale="pt-BR", jndi_credential_profile="operacional", jndi_credential_entry_path="Legado/JNDI",
                       bis_credential_profile="operacional", bis_credential_entry_path="Legado/BIS10",
                       jndi_username_field="username", jndi_password_field="password",
                       bis_username_field="username", bis_password_field="password")
    document["profiles"]["legado"] = profile
    getattr(config, "save_" + integration)(document)


@pytest.mark.parametrize("integration", ["bis2cmd", "bis10cmd"])
def test_bis_profiles_authenticate_without_exposing_or_modifying_vaults(profile_panel, tmp_path, integration):
    from pykeepass import PyKeePass, create_database

    base, browser, _, database = profile_panel
    path = f"/?menu=settings&section=mcp-{integration}"
    anonymous, _ = new_browser()
    assert open_panel(anonymous, base, path, headers=HEADERS)[0] == 401
    status, _, empty = open_panel(browser, base, path)
    assert status == 200 and re.search(fr'id="mcp-{integration}-add-button"[^>]+disabled', empty)
    assert 'name="installation_id"' not in empty
    status, _, empty = open_panel(browser, base, path)
    assert status == 200 and "Instalações para a WebUI" in empty
    assert f"setupMcp.py --action install-{integration}" in empty
    assert f'id="mcp-{integration}-add-form"' not in empty
    _seed_client(tmp_path, integration)
    config = McpConfiguration(tmp_path)
    load = getattr(config, integration)
    legacy = load()["profiles"]["legado"]
    vault = PyKeePass(database, password=PASSWORD)
    group = vault.add_group(vault.add_group(vault.root_group, "Instância de teste"), "MCP")
    label = integration.upper()
    suffix = "Credentials" if integration == "bis2cmd" else "JNDI"
    vault.add_entry(group, f"{label}:empresa:{suffix}", *WILDFLY)
    vault.save()
    vaults = [database]
    if integration == "bis10cmd":
        finance = tmp_path / "financeiro.kdbx"
        vaults.append(finance)
        second = create_database(finance, password=PASSWORD)
        second.add_entry(second.root_group, "Conta ERP", BIS10[0], "", notes=BIS10[1])
        second.save()
        location = json.dumps(finance.as_posix())
        with (tmp_path / "configs/mcp/credentials.toml").open("a", encoding="utf-8") as output:
            output.write(f'[vaults.erp.database]\nwindows = {location}\nlinux = {location}\n'
                         '[vaults.erp]\ncli_command = ["keepassxc-cli-fixture"]\n[profiles.financeiro]\nvault = "erp"\n')
    snapshots = [item.read_bytes() for item in vaults]

    service = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/mcp" / integration / "service.py"
    with service.open("a", encoding="utf-8") as output:
        output.write(f"""
from types import SimpleNamespace

def fixture_java(command, **options):
    env = options['env']
    assert options['timeout'] == 57 and options['cwd'] == {legacy["working_dir"]!r}
    assert command[0] == 'java' and command[-3] == {legacy["jar_path"]!r}
    assert env['BISCMD_PORT'] == '8180'
    refused = int(env['BISCMD_HOST'] != 'erp.test')
    if command[-2:] == ['-facade', '-companiesList']:
        assert (env['BISCMD_USER'], env['BISCMD_PASSWORD']) == {WILDFLY!r}
        return SimpleNamespace(returncode=refused, stdout=b'BISJSON {{"id":2}}', stderr=b'{WILDFLY[1]}')
    assert command[-2:] == ['-connect', '-ping'] and env['BISCMD_LOCALE'] == 'en-US'
    assert (env['BISCMD_JNDI_USER'], env['BISCMD_JNDI_PASSWORD']) == {WILDFLY!r}
    assert (env['BISCMD_BIS_USER'], env['BISCMD_BIS_PASSWORD']) == {BIS10!r}
    return SimpleNamespace(returncode=refused, stdout='pong', stderr='{BIS10[1]}')

subprocess = SimpleNamespace(run=fixture_java)
""")
    status, _, page = open_panel(browser, base, path)
    assert status == 200 and f"Perfis {label}" in page
    assert all(value not in page for value in (*WILDFLY, *BIS10, "-Xmx256m"))
    assert 'name="java_options"' not in page and 'name="jar_path"' not in page
    assert ('id="mcp-bis2cmd-rename-legado"' in page) == (integration == "bis2cmd")
    assert 'id="mcp-bis10cmd-rename-legado"' not in page
    csrf = csrf_from(page)
    installation = re.search(r'<select[^>]+name="installation_id"[^>]*>\s*<option[^>]+value="([^"]+)"', page)[1]
    form = {"name": "empresa", "host": "erp.test", "port": "8180", "description": "Empresa de teste",
            "installation_id": installation}
    if integration == "bis2cmd":
        (tmp_path / "entrada").mkdir()
        (tmp_path / "saida").mkdir()
        form.update(credential_profile="operacional", username_field="username", password_field="password",
                    readable_roots=str(tmp_path / "entrada"), writable_roots=str(tmp_path / "saida"))
        kinds = ("wildfly",)
    else:
        form.update(locale="en-US", jndi_credential_profile="operacional", jndi_username_field="username",
                    jndi_password_field="password", bis_credential_profile="financeiro", bis_username_field="username",
                    bis_password_field="notes", bis_customize_credential_entry_path="1", bis_credential_entry_path="Conta ERP")
        kinds = ("jndi", "bis")

    def submit(action, current, **values):
        body = {"action": f"mcp-{integration}:{action}", "csrf": csrf, "revision": current, "name": "empresa", **values}
        status, _, raw = open_panel(browser, base, path, body, headers=HEADERS)
        assert all(value not in raw for value in (*WILDFLY, *BIS10, "-Xmx256m"))
        return status, json.loads(raw)

    initial = revision(page)
    assert submit("create", initial, **form, csrf="inválido")[0] == 403
    assert submit("create", initial, **(form | {"installation_id": "inexistente"}))[0] == 422
    assert submit("create", initial, **(form | {"port": "65536"}))[0] == 422
    for kind in kinds:
        status, inspected = submit("inspect", initial, **form, editor_action="create", credential_kind=kind)
        assert status == 200 and inspected["profileEntry"]["state"] == "saved"
    status, created = submit("create", initial, **form, jar_path="outro.jar", working_dir="outro", java_options="-Xmx1g")
    assert status == 200 and created["fragments"] == ["portal-view"]
    profile = load()["profiles"]["empresa"]
    assert profile["enabled"] is False
    assert profile["jar_path"] == legacy["jar_path"] and profile["working_dir"] == legacy["working_dir"]
    if integration == "bis2cmd":
        assert profile["credential_entry_path"] == "Instância de teste/MCP/BIS2CMD:empresa:Credentials"
        assert profile["readable_roots"] == [form["readable_roots"]] and profile["writable_roots"] == [form["writable_roots"]]
        assert profile["java_options"] != "-Xmx1g"
    else:
        assert profile["jndi_credential_entry_path"] == "Instância de teste/MCP/BIS10CMD:empresa:JNDI"
        assert profile["bis_credential_entry_path"] == "Conta ERP" and profile["bis_credential_profile"] == "financeiro"
    current = revision(created["markup"])
    assert submit("test", current)[0] == 200 and not load()["profiles"]["empresa"]["enabled"]
    assert submit("enable", initial)[0] == 409
    status, enabled = submit("enable", current)
    assert status == 200 and load()["profiles"]["empresa"]["enabled"]
    current = revision(enabled["markup"])
    status, refused = submit("edit", current, **(form | {"host": "recusado.test"}))
    assert status == 422 and refused["errorCode"] == "connection_failed"
    assert load()["profiles"]["empresa"] == profile | {"enabled": True}
    status, disabled = submit("disable", current)
    assert status == 200 and load()["profiles"]["empresa"] == profile
    current = revision(disabled["markup"])
    name = "empresa"
    if integration == "bis2cmd":
        assert submit("rename", current, new_name="legado", confirm="1")[0] == 422
        assert submit("rename", current, new_name="renomeado")[0] == 422
        status, renamed = submit("rename", current, new_name="renomeado", confirm="1")
        assert status == 200 and load()["profiles"]["renomeado"] == profile and "empresa" not in load()["profiles"]
        current = revision(renamed["markup"])
        name = "renomeado"
    assert submit("remove", current, name=name, confirm="1")[0] == 422
    assert submit("remove", current, name=name, confirm="REMOVER")[0] == 200
    assert load()["profiles"] == {"legado": legacy}
    assert [item.read_bytes() for item in vaults] == snapshots


def test_bis_responsive_catalogs_and_independent_entry_paths(profile_panel, tmp_path):
    base, _, cookies, _ = profile_panel
    _seed_client(tmp_path, "bis2cmd")
    _seed_client(tmp_path, "bis10cmd")
    run_browser_check(tmp_path, base, cookies, r"""
    const resize = width => command('Emulation.setDeviceMetricsOverride',
        {width, height: 800, deviceScaleFactor: 1, mobile: width <= 768});
    await resize(320);
    await command('Page.navigate', {url: base + '/?menu=settings&section=mcp-mysql'});
    await waitFor(`document.readyState === 'complete' && document.querySelector('#mcp-mysql-profiles')`, 'Menu indisponível.');
    for (const section of ['mcp-bis2cmd', 'mcp-bis10cmd']) {
        await evaluate(`{
            const item = document.querySelector('a[href="?section=${section}"]');
            if (item.closest('.navigation-group').querySelector('p').textContent.trim() !== 'MCP: Integrações') {
                throw new Error('Grupo de configurações incorreto para ${section}.');
            }
            item.click();
        }`);
        await waitFor(`document.querySelector('#${section}-add-button')`, 'Catálogo ausente · ' + section);
        await evaluate(`document.querySelector('[data-settings-close]:not([hidden])')?.click()`);
        await waitFor(`!document.querySelector('#main-content').inert`, 'Menu sobre o catálogo.');
        for (const width of [1440, 768, 320]) {
            await resize(width);
            await evaluate(`{
                const row = document.querySelector('#${section}-profile-legado');
                const content = row.querySelector('th').getBoundingClientRect();
                const actions = row.querySelector('.catalog-row-actions').getBoundingClientRect();
                const last = row.querySelector('.catalog-row-actions > button:last-child').getBoundingClientRect();
                if ((actions.top >= content.bottom) !== ${width <= 768} || Math.abs(last.right - actions.right) > 1
                        || row.getBoundingClientRect().right > innerWidth) {
                    throw new Error('Ações fora do layout de ${section} em ${width} px.');
                }
            }`);
        }
        await evaluate(`document.querySelector('#${section}-add-button').click()`);
        await waitFor(`document.querySelector('#${section}-add:modal')`, 'Cadastro indisponível.');
        await evaluate(`{
            const dialog = document.querySelector('#${section}-add');
            const form = dialog.querySelector('form');
            const fields = form.elements;
            fields.name.value = 'empresa';
            fields.name.dispatchEvent(new Event('input', {bubbles:true}));
            fields.description.value = 'Homologação';
            if ('${section}' === 'mcp-bis2cmd') {
                fields.credential_profile.value = 'operacional';
                if (fields.credential_entry_path.value !== 'Instância de teste/MCP/BIS2CMD:empresa:Credentials') {
                    throw new Error('Entrada WildFly incorreta.');
                }
            } else {
                fields.jndi_credential_profile.value = fields.bis_credential_profile.value = 'operacional';
                if (fields.jndi_credential_entry_path.value !== 'Instância de teste/MCP/BIS10CMD:empresa:JNDI'
                        || fields.bis_credential_entry_path.value !== 'Instância de teste/MCP/BIS10CMD:empresa:BIS10') {
                    throw new Error('As duas entradas precisam acompanhar o nome.');
                }
                fields.bis_customize_credential_entry_path.click();
                fields.bis_credential_entry_path.value = 'ERP/conta';
                if (!fields.jndi_credential_entry_path.disabled || fields.bis_credential_entry_path.disabled) {
                    throw new Error('A personalização da entrada BIS10 não pode afetar JNDI.');
                }
            }
            if (dialog.getBoundingClientRect().right > innerWidth || dialog.scrollWidth > dialog.clientWidth) {
                throw new Error('Cadastro maior que a área visível.');
            }
            for (const button of form.querySelectorAll('[data-mcp-profile-inspect]')) button.click();
        }`);
        await waitFor(`[...document.querySelectorAll('#${section}-add [data-mcp-profile-status]')]
            .every(el => el.textContent.includes('não existe'))`, 'Verificações KeePass incompletas · ' + section);
        await evaluate(`document.querySelector('#${section}-add-form').requestSubmit()`);
        await waitFor(`document.querySelector('#${section}-active-empresa')?.getAttribute('aria-checked') === 'false'`,
            'O cadastro precisa salvar como inativo mesmo antes de preencher a entrada KeePass · ' + section);
    }
    """)
    config = McpConfiguration(tmp_path)
    profile = config.bis10cmd()["profiles"]["empresa"]
    assert profile["bis_credential_entry_path"] == "ERP/conta"
    assert profile["jndi_credential_entry_path"] == "Instância de teste/MCP/BIS10CMD:empresa:JNDI"
