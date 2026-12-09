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
                     "auth": {"mode": "password", "credential_profile": "vault", "credential_entry_path": "Email/Suporte"}}}
    config.save_email(document)
    runtime = daemon_runtime_path(tmp_path)
    runtime.mkdir(parents=True, exist_ok=True)
    stop, token = threading.Event(), secrets.token_urlsafe(32)

    def rpc(method, params):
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
                const change = (css, value) => evaluate(`(() => {
                    const field = ${select(`${form} ${css}`)};
                    field.value = ${JSON.stringify(value)};
                    field.dispatchEvent(new Event('change', {bubbles: true}));
                    if (field.value !== ${JSON.stringify(value)}) throw Error('Opção indisponível.');
                })()`);
                await command('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 1, mobile: false});
                await command('Page.navigate', {url: base + '/?section=mcp-email'});
                await waitFor(`document.readyState === 'complete' && ${select('[data-email-monitor-account="suporte"]')}`, 'A ação da conta deve aparecer.');
                await click('[data-email-monitor-account="suporte"]');
                try {
                    await waitFor(`${select('#mcp-email-monitor[open] [data-email-monitor-fields]:not([disabled])')}`, 'O diálogo deve carregar os campos.');
                } catch (error) {
                    throw Error(`${error.message} ${JSON.stringify(await evaluate(`({open: ${select('#mcp-email-monitor')}?.open,
                        status: ${select('[data-email-monitor-status]')}?.textContent})`))}`);
                }
                if (!await evaluate(`${select('[data-email-monitor-status]')}.textContent.includes('agendador')`)) throw Error('O agendador parado deve aparecer.');
                await change('[name="enabled"]', '1');
                await change('[data-email-monitor-amount]', '2');
                await change('[data-email-monitor-unit]', 'H');
                await change('[name="instructions"]', 'Avise sobre prazos.');
                await change('[name="model"]', 'teste');
                await change('[name="reasoning_effort"]', 'high');
                await change('[name="service_tier"]', 'fast');
                await change('[name="channel_type"]', 'web_new');
                await change('[name="filter_default"]', 'block');
                await click('[data-email-monitor-add]');
                await change('[data-email-monitor-rule-field="name"]', 'Prazos');
                await change('[data-email-monitor-rule-field="subject_contains"]', 'Prazo');
                await click('button[form="mcp-email-monitor-form"]');
                await waitFor(`${select('#mcp-email-account-suporte')}?.textContent.includes('Checagem a cada 2 h')`, 'O catálogo deve mostrar a frequência salva.');
                await click('[data-email-monitor-account="suporte"]');
                await waitFor(`${select('[data-email-monitor-amount]')}?.value === '2' && ${select('[data-email-monitor-rule-field="name"]')}?.value === 'Prazos'`, 'A frequência e a regra devem reabrir preenchidas.');
            """)
    finally:
        stop.set()
        server.socket.close()
        worker.join(timeout=3)
    saved = config.email()["accounts"]["suporte"]["monitoring"]
    assert saved["execution"] == {"model": "teste", "reasoning_effort": "high", "service_tier": "fast"}
    assert saved["filter"]["rules"][0]["subject_contains"] == "Prazo"
    schedule = tmp_path / "configs/daemon/services/task-scheduler/schedules/onmyoji-email-suporte.toml"
    assert tomllib.loads(schedule.read_text(encoding="utf-8"))["time"]["every_seconds"] == 7200
