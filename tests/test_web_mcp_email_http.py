"""Exercita o cadastro de e-mail pelo portal e sua persistência no MCP."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import tomllib

import pytest

from onmyoji_daemon.rpc import RpcServer
from onmyoji_daemon.state_layout import daemon_runtime_path
from onmyoji_daemon.mcp.configuration import McpConfiguration
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.test_web_conversations_http import panel
from tests.web_chromium import run_browser_check


ROOT = Path(__file__).resolve().parents[1]
EMAIL = "/?section=mcp-email"
JSON_HEADERS = {"Accept": "application/json"}


def revision_from(page: str) -> str:
    return re.search(r'name="revision" value="([a-f0-9]{64})"', page)[1]


def test_email_catalog_persists_changes_from_admin_forms(tmp_path: Path) -> None:
    """O fluxo preserva a credencial e rejeita revisão antiga e remoção sem confirmação."""
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon" / "src", tmp_path / "onmyoji-daemon" / "src",
                    ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8",
    )
    directory = tmp_path / "configs" / "mcp"
    directory.mkdir()
    vault = directory / "credentials.toml"
    credentials = '[profiles.operacional]\nvault = "interno"\n'
    vault.write_text(credentials, encoding="utf-8")
    configuration = directory / "email.toml"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    env = os.environ.copy()
    env.pop("ONMYOJI_WEBUI_PROXY_TOKEN", None)
    browser, _ = new_browser()
    base = f"http://{address}"
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
        try:
            sign_in(browser, base, server=server)
            anonymous, _ = new_browser()
            assert open_panel(anonymous, base, EMAIL, headers=JSON_HEADERS)[0] == 401
            status, _, page = open_panel(browser, base, EMAIL)
            assert status == 200 and "Adicionar conta" in page
            token = csrf_from(page)
            initial_revision = revision_from(page)

            def submit(action: str, revision: str, **fields):
                status, _, raw = open_panel(browser, base, EMAIL, {
                    "csrf": token, "revision": revision, "action": f"mcp-email:{action}", "name": "suporte", **fields,
                }, headers=JSON_HEADERS)
                return status, json.loads(raw)

            profile = {
                "address": "suporte@example.test", "display_name": "Suporte", "description": "Consultas de suporte",
                "incoming[protocol]": "pop3", "incoming[host]": "mail.example.test", "incoming[security]": "tls",
                "incoming[credential_profile]": "operacional", "incoming[credential_entry_path]": "Email/Suporte",
                "incoming[password]": "campo ignorado",
            }
            assert submit("create", initial_revision, **profile, csrf="invalid")[0] == 403
            assert not configuration.exists()
            status, result = submit("create", initial_revision, **profile)
            assert status == 200 and result["fragments"] == ["portal-view"]
            assert '<tr id="mcp-email-account-suporte">' in result["markup"]
            assert "#hosts-oauth" not in result["markup"]
            assert "POP3" in result["markup"] and "Inativa" in result["markup"]
            assert 'id="mcp-email-active-suporte" type="submit" role="switch"' in result["markup"]
            assert 'aria-checked="false" aria-label="Ativação da conta suporte"' in result["markup"]
            assert 'title="Ativar conta"' in result["markup"]
            assert 'class="activation-switch-icon" aria-hidden="true"' in result["markup"]
            account = tomllib.loads(configuration.read_text(encoding="utf-8"))["accounts"]["suporte"]
            assert account["incoming"]["port"] == 995 and "smtp" not in account
            assert "campo ignorado" not in configuration.read_text(encoding="utf-8")
            assert "campo ignorado" not in result["markup"]
            assert 'aria-label="Checagem automática · suporte"' in result["markup"]
            editor = EMAIL + "&monitor_editor=suporte"
            assert open_panel(anonymous, base, editor, headers=JSON_HEADERS)[0] == 401
            mode_status, _, mode_json = open_panel(browser, base, editor, headers=JSON_HEADERS)
            assert mode_status == 200 and json.loads(mode_json)["editor"]["account_enabled"] is False

            saved_revision = revision_from(result["markup"])
            assert submit("edit", initial_revision, **profile)[0] == 409
            assert submit("remove", saved_revision)[0] == 422
            assert configuration.is_file()
            profile.update({"incoming[protocol]": "imap", "incoming[security]": "starttls"})
            status, result = submit("edit", saved_revision, **profile)
            assert status == 200 and "IMAP" in result["markup"]
            assert tomllib.loads(configuration.read_text(encoding="utf-8"))["accounts"]["suporte"]["incoming"]["port"] == 143
            profile.update({
                "smtp[protocol]": "smtp", "smtp[host]": "mail.example.test", "smtp[security]": "tls",
                "smtp[credential_profile]": "operacional", "smtp[credential_entry_path]": "Email/Suporte",
            })
            assert submit("edit", revision_from(result["markup"]), **profile)[0] == 200
            legacy = configuration.read_text(encoding="utf-8").replace(
                "[accounts.suporte]\n", '[accounts.suporte]\nsmtp_copy_to = "arquivo@example.test"\n', 1,
            )
            configuration.write_text(legacy, encoding="utf-8")
            status, _, page = open_panel(browser, base, EMAIL)
            assert status == 200 and "arquivo@example.test</textarea>" in page
            smtp_revision = revision_from(page)
            for invalid_address in ("arquivo@", "a@example.test, inválido"):
                status, result = submit("edit", smtp_revision, **profile, smtp_copy_cc=invalid_address)
                assert status == 422 and result["errorCode"] == "invalid_smtp_copy"
                assert "em Cc" in result["message"]["text"]
            status, result = submit("edit", smtp_revision, **profile, smtp_copy_cc="a@example.test", smtp_copy_bcc="a@EXAMPLE.TEST")
            assert status == 422 and result["errorCode"] == "smtp_copy_conflict"
            status, result = submit("edit", smtp_revision, **profile, smtp_copy_cc="equipe@example.test, gestao@example.test\r\nequipe@EXAMPLE.TEST",
                                    smtp_copy_bcc="arquivo@example.test\nauditoria@example.test",
                                    allowed_senders="financeiro@example.test")
            assert status == 200
            assert '<textarea name="smtp_copy_cc"' in result["markup"] and '<textarea name="smtp_copy_bcc"' in result["markup"]
            assert "arquivo@example.test\nauditoria@example.test</textarea>" in result["markup"]
            account = tomllib.loads(configuration.read_text(encoding="utf-8"))["accounts"]["suporte"]
            assert account["smtp_copy_cc"] == ["equipe@example.test", "gestao@example.test"]
            assert account["smtp_copy_bcc"] == ["arquivo@example.test", "auditoria@example.test"]
            assert account["allowed_senders"] == ["financeiro@example.test"]
            assert "smtp_copy_to" not in account
            status, result = submit("edit", revision_from(result["markup"]), **profile, smtp_copy_cc="", smtp_copy_bcc="")
            assert status == 200
            account = tomllib.loads(configuration.read_text(encoding="utf-8"))["accounts"]["suporte"]
            assert "smtp_copy_cc" not in account and "smtp_copy_bcc" not in account
            status, result = submit("remove", revision_from(result["markup"]), confirm="1")
            assert status == 200 and '<tr id="mcp-email-account-suporte">' not in result["markup"]
            assert not tomllib.loads(configuration.read_text(encoding="utf-8")).get("accounts")
            assert vault.read_text(encoding="utf-8") == credentials
        finally:
            server.terminate()


def test_email_monitor_browser_edits_frequency_and_creates_reserved_schedule(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    shutil.copytree(ROOT / "onmyoji-daemon" / "src", tmp_path / "onmyoji-daemon" / "src",
                    ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, tmp_path)
    (tmp_path / "configs/web-ui/conversations.toml").write_text("enabled = true\n", encoding="utf-8")
    (tmp_path / "configs/onmyoji-system.toml").write_text(
        f'[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8",
    )
    config = McpConfiguration(tmp_path)
    document = config.email()
    document["accounts"]["suporte"] = {"address": "conta@example.test", "description": "Suporte", "display_name": "Suporte",
        "enabled": True, "allowed_senders": [], "readable_roots": [], "writable_roots": [], "folders": {}, "sent_copy": "server",
        "incoming": {"protocol": "imap", "host": "mail.example.test", "port": 993, "security": "tls", "username": "conta@example.test",
                     "auth": {"mode": "oauth2", "credential_profile": "vault", "credential_entry_path": "Email/Suporte",
                              "provider": "google", "client_id": "teste", "callback_mode": "remote",
                              "redirect_uri": "https://anterior.example.test/oauth/mcp/email/callback"}}}
    config.save_email(document)
    (tmp_path / "configs/mcp/credentials.toml").write_text('[profiles.vault]\nvault = "interno"\n', encoding="utf-8")
    runtime = daemon_runtime_path(tmp_path)
    runtime.mkdir(parents=True, exist_ok=True)
    stop, token = threading.Event(), secrets.token_urlsafe(32)
    requested_checks = []

    def rpc(method, params):
        if method == "callbacks.status":
            return {"http_ready": True, "publication": {"web_ready": True, "web_origin": "https://painel.example.test"}}
        if method == "task.check-now":
            requested_checks.append(params)
            return {"queued": 1, "existing": 0, "blocked": 0}
        if method == "status":
            return {"state": "stopped"}
        if method == "notification.status":
            return {"enabled": False}
        assert method == "notification.monitor-options"
        return {"defaults": {"model": "padrao"}, "models": [{"id": "teste", "reasoning_efforts": ["high"],
                "service_tiers": [{"id": "fast", "label": "Rápida"}]}]}

    server = RpcServer("127.0.0.1", 0, token, rpc)
    (runtime / "endpoint.json").write_text(json.dumps({"host": "127.0.0.1", "port": server.port, "token": token}), encoding="utf-8")
    worker = threading.Thread(target=server.serve_forever, args=(stop,), daemon=True)
    worker.start()
    browser, cookies = new_browser()
    try:
        with panel(php, tmp_path, monkeypatch) as (url, process):
            sign_in(browser, url, server=process)
            status, _, raw = open_panel(browser, url, EMAIL + "&monitor_editor=suporte", headers=JSON_HEADERS)
            assert status == 200 and json.loads(raw)["editor"]["models"][0]["id"] == "teste"
            run_browser_check(tmp_path, url, cookies, r"""
                const select = (css) => `document.querySelector(${JSON.stringify(css)})`;
                const form = '#mcp-email-monitor-form';
                const click = (css) => evaluate(`${select(css)}.click()`);
                const openMonitor = async () => {
                    await evaluate('new Promise(resolve => requestAnimationFrame(resolve))');
                    await click('[data-email-monitor-account="suporte"]');
                    try {
                        await waitFor(`${select('#mcp-email-monitor[open] [data-email-monitor-fields]:not([disabled])')}`, 'O diálogo deve carregar os campos.');
                    } catch (error) {
                        const state = await evaluate(`({open: ${select('#mcp-email-monitor')}?.open,
                            status: ${select('[data-email-monitor-status]')}?.textContent})`);
                        throw Error(`${error.message} ${JSON.stringify(state)}`);
                    }
                };
                const cancelMonitor = '#mcp-email-monitor [data-portal-close-dialog]';
                const confirmation = select('#portal-discard-changes');
                const change = (css, value) => evaluate(`(() => {
                    const field = ${select(`${form} ${css}`)};
                    field.value = ${JSON.stringify(value)};
                    field.dispatchEvent(new Event('change', {bubbles: true}));
                    if (field.value !== ${JSON.stringify(value)}) throw Error('Opção indisponível.');
                })()`);
                await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: false});
                await command('Page.navigate', {url: base + '/?section=mcp-email'});
                await waitFor(`document.readyState === 'complete' && ${select('[data-email-monitor-account="suporte"]')}`, 'A ação da conta deve aparecer.');
                if (await evaluate("document.documentElement.hasAttribute('data-settings-modal')")) await click('[data-settings-close]');
                if (await evaluate(`Boolean(${select('#mcp-email-check-now')})`)) throw Error('A ação depende de uma checagem ativa.');
                await openMonitor();
                const access = select(`${form} [name="turn_access"]`);
                if (!await evaluate(`${access}.value === 'restricted'`)) throw Error('A checagem deve começar em somente leitura.');
                await click(cancelMonitor);
                await waitFor(`!${select('#mcp-email-monitor')}.open && !${confirmation}.open`, 'Fechar sem alterações dispensa confirmação.');
                await openMonitor();
                if (!await evaluate(`${select('[data-email-monitor-status]')}.textContent.includes('agendador')`)) throw Error('O agendador parado deve aparecer.');
                await change('[name="channel_type"]', 'email');
                await click('[data-email-monitor-add]');
                const styles = await evaluate(`(() => {
                    const fields = [...${select(form)}.querySelectorAll('.form-field > :is(input, select, textarea)')]
                        .filter(field => field.getClientRects().length);
                    const keys = ['borderRadius', 'borderTopStyle', 'borderTopColor', 'minHeight', 'paddingLeft', 'backgroundColor'];
                    const appearance = field => keys.map(key => getComputedStyle(field)[key]).join('|');
                    const reference = ${select(`${form} [name="subject"]`)};
                    return {reference: appearance(reference), outliers: fields.filter(field => appearance(field) !== appearance(reference))
                        .map(field => field.name || field.type)};
                })()`);
                if (styles.reference.startsWith('0px') || styles.outliers.length) throw Error(`Campos fora do padrão: ${JSON.stringify(styles)}`);
                await change('[name="channel_type"]', 'telegram');
                if (!await evaluate(`getComputedStyle(${select(`${form} [data-email-monitor-channel="telegram"] input`)}).borderRadius ===
                    getComputedStyle(${select(`${form} [data-email-monitor-amount]`)}).borderRadius`)) throw Error('Campo Telegram fora do padrão.');
                await change('[name="instructions"]', 'Prompt ainda não salvo.');
                await change('[data-email-monitor-rule-field="name"]', 'Exceção em edição');
                await click(cancelMonitor);
                await waitFor(`${confirmation}.open && document.activeElement.value === 'keep'`, 'Cancelar uma edição deve priorizar continuar editando.');
                await click('#portal-discard-changes [value="keep"]');
                await waitFor(`!${confirmation}.open && ${select('#mcp-email-monitor')}.open &&
                    ${select(`${form} [name="instructions"]`)}.value === 'Prompt ainda não salvo.' &&
                    ${select('[data-email-monitor-rule-field="name"]')}.value === 'Exceção em edição'`, 'Continuar deve preservar o prompt e a regra.');
                await command('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
                await command('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
                await waitFor(`${confirmation}.open`, 'Escape também deve pedir confirmação.');
                await click('#portal-discard-changes [value="discard"]');
                await waitFor(`!${confirmation}.open && !${select('#mcp-email-monitor')}.open`, 'Descartar deve fechar o editor.');
                await openMonitor();
                if (!await evaluate(`${select(`${form} [name="instructions"]`)}.value === '' && !${select('[data-email-monitor-rule]')}`)) {
                    throw Error('Reabrir deve carregar a configuração salva.');
                }
                await change('[name="enabled"]', '1');
                await change('[data-email-monitor-amount]', '2');
                await change('[data-email-monitor-unit]', 'H');
                await change('[name="instructions"]', 'Avise sobre prazos.');
                await change('[name="model"]', 'teste');
                await change('[name="reasoning_effort"]', 'high');
                await change('[name="service_tier"]', 'fast');
                await change('[name="turn_access"]', 'full');
                await change('[name="retention_mode"]', 'after_days');
                await change('[name="retention_days"]', '30');
                await change('[name="channel_type"]', 'web_new');
                await change('[name="filter_default"]', 'block');
                await click('[data-email-monitor-add]');
                await change('[data-email-monitor-rule-field="name"]', 'Prazos');
                await change('[data-email-monitor-rule-field="subject_contains"]', 'Prazo');
                await click('button[form="mcp-email-monitor-form"]');
                await waitFor(`${select('#mcp-email-account-suporte')}?.textContent.includes('Checagem a cada 2 h')`, 'O catálogo deve mostrar a frequência salva.');
                const clock = select('[data-email-monitor-account="suporte"]');
                const check = select('#mcp-email-check-now');
                if (!await evaluate(`(() => {
                    const button = ${check};
                    const add = ${select('#mcp-email-add-button')};
                    const accountSwitch = ${select('#mcp-email-active-suporte .activation-switch-icon')};
                    return button?.classList.contains('secondary-button') && (button.compareDocumentPosition(add) & Node.DOCUMENT_POSITION_FOLLOWING) &&
                        getComputedStyle(${clock}.querySelector('svg')).color === getComputedStyle(accountSwitch).color;
                })()`)) throw Error('A checagem ativa precisa do relógio verde e do botão secundário antes de Adicionar conta.');
                await click('#mcp-email-check-now');
                await waitFor(`document.body.textContent.includes('Checagem solicitada ao agendador.')`, 'O botão deve solicitar a checagem.');
                await openMonitor();
                await waitFor(`${select(`${form} [name="retention_mode"]`)}?.value === 'after_days' &&
                    ${select(`${form} [name="retention_days"]`)}?.value === '30'`, 'A política e o prazo devem reabrir preenchidos.');
                await waitFor(`${select('[data-email-monitor-amount]')}?.value === '2' && ${select('[data-email-monitor-rule-field="name"]')}?.value === 'Prazos' && ${access}.value === 'full'`, 'A frequência, a regra e o acesso do turno devem reabrir preenchidos.');
                await click(cancelMonitor);
                await waitFor(`!${select('#mcp-email-monitor')}.open && !${confirmation}.open`, 'A checagem salva deve fechar sem confirmação adicional.');
                await click('[data-portal-show-dialog="mcp-email-edit-suporte"]');
                const account = '#mcp-email-edit-suporte';
                const description = select(`${account} [name="description"]`);
                const callback = select('#mcp-email-callback-incoming-suporte');
                if (!await evaluate(`(() => {
                    const field = ${callback};
                    const dialog = ${select(account)};
                    return field?.readOnly && !field.name && field.value === 'https://painel.example.test/oauth/mcp/email/callback' &&
                        dialog.querySelector('a[href="?section=hosts#hosts-oauth"]') && dialog.querySelector('[role="alert"]')?.textContent.includes('difere') &&
                        field.parentElement.scrollWidth <= field.parentElement.clientWidth;
                })()`)) throw Error('O editor deve indicar a troca do host OAuth sem alterar a conta.');
                await evaluate("Object.defineProperty(navigator, 'clipboard', {value: {writeText: async value => window.copied = value}})");
                await click('[data-oauth-copy="mcp-email-callback-incoming-suporte"]');
                await waitFor(`window.copied === ${callback}.value`, 'Copiar deve usar a URL de retorno atual.');
                await evaluate(`${description}.value = 'Descrição em edição'`);
                await click(`${account} [data-portal-close-dialog]`);
                await waitFor(`${confirmation}.open`, 'Editar a conta também deve proteger as mudanças.');
                await click('#portal-discard-changes [value="discard"]');
                await waitFor(`!${select(account)}.open && ${description}.value === 'Suporte'`, 'Confirmar descarte fecha a edição e restaura a descrição salva.');
                await click('[data-portal-show-dialog="mcp-email-edit-suporte"]');
                if (!await evaluate(`${description}.value === 'Suporte'`)) throw Error('A descrição salva deve ser preservada.');
            """)
    finally:
        stop.set()
        server.socket.close()
        worker.join(timeout=3)
    account = config.email()["accounts"]["suporte"]
    assert account["incoming"]["auth"] == document["accounts"]["suporte"]["incoming"]["auth"]
    saved = account["monitoring"]
    assert requested_checks == [{}]
    assert saved["execution"] == {"model": "teste", "reasoning_effort": "high", "service_tier": "fast"}
    assert saved["turn_access"] == "full"
    assert saved["retention"] == {"mode": "after_days", "days": 30}
    assert saved["filter"]["rules"][0]["subject_contains"] == "Prazo"
    schedule = tmp_path / "state/daemon/services/tasks/schedules/onmyoji-email-suporte.toml"
    assert tomllib.loads(schedule.read_text(encoding="utf-8"))["time"]["every_seconds"] == 7200
