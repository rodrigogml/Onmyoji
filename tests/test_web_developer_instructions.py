"""Verifica o catálogo, a prévia e a edição Markdown pela sessão administrativa."""

import json
import shutil
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request

from tests.test_web_skills_http import ROOT, skill_panel
from tests.web_admin_http import new_browser
from tests.web_chromium import run_browser_check


def _prepare(root):
    shutil.copytree(ROOT / "onmyoji-daemon/resources/instructions", root / "onmyoji-daemon/resources/instructions")
    shutil.copytree(ROOT / "shikigami-template", root / "shikigami-template")


def _request(browser, base, action, *, payload=None, csrf=None, **fields):
    url = base + "/?" + urlencode({"section": "developer-instructions", "api": action, **fields})
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        headers.update({"Content-Type": "application/json", "X-CSRF-Token": csrf or ""})
        data = json.dumps(payload).encode()
    try:
        response = browser.open(Request(url, data=data, headers=headers), timeout=20)
    except HTTPError as error:
        response = error
    with response:
        return response.code, json.load(response)


def test_instruction_files_are_restricted_and_preview_reads_saved_text(tmp_path):
    with skill_panel(tmp_path) as (root, _source, _catalog, base, browser, csrf, _cookies):
        _prepare(root)
        anonymous, _ = new_browser()
        assert _request(anonymous, base, "preview")[0] == 401
        assert _request(browser, base, "file", file="../AGENTS.md")[0] == 404
        status, missing = _request(browser, base, "file", file="shikigami")
        assert status == 200 and missing["data"]["exists"] is False
        assert "Instância de teste" in missing["data"]["text"]
        payload = {"file": "shikigami", "revision": missing["data"]["revision"], "text": "# Regras\nUse café.\n"}
        assert _request(browser, base, "save", payload=payload)[0] == 403
        invalid, _ = _request(browser, base, "save", payload={**payload, "text": "\n"}, csrf=csrf)
        assert invalid == 422 and not (root / "instructions.md").exists()
        status, saved = _request(browser, base, "save", payload=payload, csrf=csrf)
        assert status == 200, saved
        assert (root / "instructions.md").read_bytes() == payload["text"].encode()
        assert _request(browser, base, "save", payload=payload, csrf=csrf)[0] == 409
        status, preview = _request(browser, base, "preview", channel="web")
        assert status == 200, preview
        result = preview["data"]
        assert "[SHIKIGAMI — INSTRUÇÕES PARTICULARES]\n# Regras\nUse café." in result["text"]
        blocks = {block["id"]: block for block in result["blocks"]}
        assert blocks["telegram-mcp"]["text"] is None
        assert [route for route, enabled, _condition in blocks["workflows-mcp"]["checks"] if enabled] == ["miniapps-operations"]
        services = root / "configs/daemon/services.json"
        services.parent.mkdir(parents=True, exist_ok=True)
        services.write_text('{"telegram":{"enabled":true}}', encoding="utf-8")
        telegram_mcp = root / "onmyoji-daemon/resources/instructions/telegram-mcp.md"
        telegram_mcp.write_bytes(b"[ONMYOJI TEST]\r\nOriginal\r\n")
        _, document = _request(browser, base, "file", file="telegram-mcp")
        changed = {"file": "telegram-mcp", "revision": document["data"]["revision"], "text": "[ONMYOJI TEST]\nEditado.\n"}
        status, saved = _request(browser, base, "save", payload=changed, csrf=csrf)
        assert status == 200, saved
        assert telegram_mcp.read_bytes() == b"[ONMYOJI TEST]\r\nEditado.\r\n"
        _, preview = _request(browser, base, "preview", channel="web")
        block = next(block for block in preview["data"]["blocks"] if block["id"] == "telegram-mcp")
        assert block["text"] == "[ONMYOJI TEST]\nEditado." and block["text"] in preview["data"]["text"]


def test_instructions_panels_on_desktop_and_mobile(tmp_path):
    with skill_panel(tmp_path) as (root, _source, _catalog, base, _browser, _csrf, cookies):
        _prepare(root)
        run_browser_check(tmp_path, base, cookies, r"""
            await command('Emulation.setDeviceMetricsOverride', {width:1280,height:900,deviceScaleFactor:1,mobile:false});
            await command('Page.navigate', {url:base + '/?section=developer-instructions'});
            await waitFor('document.querySelectorAll(".instructions-table tbody tr").length >= 8', 'Tabela indisponível');
            if (!await evaluate(`document.querySelector('[aria-current=page]').textContent.includes('Developer Instructions')`)) throw new Error('Menu incorreto');
            if (!await evaluate(`[...document.querySelectorAll('[data-instructions-field]')].every(field => getComputedStyle(field).display === 'none')`)) throw new Error('Campos sem contexto apareceram');
            await evaluate(`document.querySelector('[aria-label="Ver detalhes de Workflows MCP"]').click()`);
            await waitFor(`document.querySelector('dialog[open] [data-instructions-raw]')?.textContent.includes('miniapps-operations')`, 'Detalhes indisponíveis');
            await evaluate(`document.querySelector('dialog[open] [data-portal-close-dialog]').click()`);
            await evaluate(`{ const channel = document.querySelector('[name=channel]'); channel.value = 'event'; channel.dispatchEvent(new Event('change', { bubbles:true })); }`);
            await waitFor(`getComputedStyle(document.querySelector('[data-instructions-field=scenario]')).display !== 'none' && !document.querySelector('[data-instructions-preview]').disabled`, 'Cenários de eventos indisponíveis');
            await evaluate(`{ const channel = document.querySelector('[name=channel]'); channel.value = 'web'; channel.dispatchEvent(new Event('change', { bubbles:true })); }`);
            await waitFor(`!document.querySelector('[data-instructions-preview]').disabled`, 'Retorno ao canal Web indisponível');
            await evaluate(`document.querySelector('[data-instructions-preview]').click()`);
            await waitFor(`document.querySelector('dialog[open] [data-instructions-raw]')?.textContent.includes('[WEB — CONVERSA]')`, 'Prévia completa indisponível');
            await evaluate(`document.querySelector('dialog[open] [data-portal-close-dialog]').click()`);
            await command('Emulation.setDeviceMetricsOverride', {width:390,height:780,deviceScaleFactor:1,mobile:true});
            await waitFor(`getComputedStyle(document.querySelector('.instructions-table tbody tr')).display === 'grid'`, 'Tabela móvel ausente');
            if (!await evaluate(`document.documentElement.scrollWidth === innerWidth`)) throw new Error('A tabela excedeu a largura móvel');
            await evaluate(`document.querySelector('[data-instructions-preview]').click()`);
            if (!await evaluate(`document.querySelector('dialog[open]').getBoundingClientRect().width < innerWidth`)) throw new Error('A prévia excedeu a largura móvel');
            await evaluate(`document.querySelector('dialog[open] [data-portal-close-dialog]').click()`);
            await evaluate(`document.querySelector('.instructions-table a[href*="file=shikigami"]').click()`);
            await waitFor(`Boolean(document.querySelector('.cm-content[contenteditable=true]'))`, 'Editor compartilhado indisponível');
            if (!await evaluate(`document.documentElement.scrollWidth === innerWidth`)) throw new Error('O editor excedeu a largura móvel');
            await evaluate(`document.querySelector('[data-instructions-mode=raw]').click()`);
            await waitFor(`document.querySelector('[data-instructions-mode=raw]').getAttribute('aria-pressed') === 'true'`, 'Modo bruto indisponível');
            await evaluate(`document.querySelector('[data-instructions-save]').click()`);
            await waitFor(`Boolean(document.querySelector('.file-diff-confirmation'))`, 'Comparação ausente');
            await evaluate(`[...document.querySelectorAll('dialog[open] button')].find(button => button.textContent === 'Confirmar e salvar').click()`);
            await waitFor(`document.querySelector('[data-instructions-status]').textContent.includes('Arquivo salvo')`, 'Arquivo não gravado');
            await evaluate(`document.querySelector('#instructions-editor footer a').click()`);
            await waitFor(`Boolean(document.querySelector('.instructions-table tbody tr'))`, 'Retorno à composição indisponível');
            await evaluate(`document.querySelector('[data-instructions-preview]').click()`);
            await waitFor(`document.querySelector('dialog[open] [data-instructions-raw]')?.textContent.includes('INSTRUÇÕES PARTICULARES')`, 'Prévia não refletiu a gravação');
        """)
        assert (root / "instructions.md").is_file()
