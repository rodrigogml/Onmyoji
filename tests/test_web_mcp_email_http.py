"""Exercita o cadastro de e-mail pelo portal e sua persistência no MCP."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tomllib

import pytest

from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in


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
