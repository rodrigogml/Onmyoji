"""Valida atualizações locais pela Web UI em um navegador Chromium isolado."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

import pytest

from tests.web_admin_http import create_admin, new_browser, sign_in


ROOT = Path(__file__).resolve().parents[1]
PYTHON_BRIDGE = """
import json
from pathlib import Path
import sys
import time

root = Path(sys.argv[2])
action = sys.argv[3]
data = json.load(sys.stdin)
directory = root / 'tmp'
active_file = directory / 'active-version'
active = active_file.read_text(encoding='utf-8') if active_file.exists() else '2026.10.0'
paths = {version: str(directory / version / 'cloudflared.exe') for version in ('2026.9.1', '2026.10.0', '2026.11.0')}
if action == 'status':
    result = {'settings': {'managed_version': active}, 'revision': 'a' * 64, 'vault_profiles': ['local'],
              'install_directory': str(directory), 'active_binary': paths[active], 'active_binary_version': active,
              'active_binary_available': True, 'active_binary_source': 'managed', 'management': {'revision': 3},
              'tunnel': {'cloudflared_available': True}, 'daemon_running': True}
elif action == 'diagnose_executable':
    result = {'checks': [{'label': f'Plataforma {index}', 'state': 'ok', 'detail': 'cloudflared fixture'}
                         for index in range(1, 31)]}
elif action == 'inspect_binary':
    result = {'path': data.get('path', ''), 'latest_version': '2026.11.0', 'update_available': True,
              'candidates': [{'executable': paths[version], 'version': version, 'source': 'managed',
                              'selectable': True, 'previous': version == '2026.9.1', 'active': version == active}
                             for version in ('2026.10.0', '2026.9.1')]}
elif action == 'use_binary':
    assert data['confirm'] is True and data['path'] == paths['2026.9.1']
    result = {'operation_id': 'b' * 32, 'state': 'queued', 'progress': 'Selecionando a versão anterior'}
elif action == 'install_binary':
    assert data['confirm'] is True
    time.sleep(1)
    result = {'operation_id': 'c' * 32, 'state': 'queued', 'progress': 'Instalação em andamento'}
elif action == 'operation_status':
    identifier = data['operation_id']
    assert identifier in {'b' * 32, 'c' * 32}
    active = '2026.9.1' if identifier == 'b' * 32 else '2026.11.0'
    active_file.write_text(active, encoding='utf-8')
    result = {'operation_id': identifier, 'state': 'succeeded', 'result': {'version': active}}
else:
    raise AssertionError(action)
print(json.dumps({'ok': True, 'data': result}))
"""
PORTAL_CHECK = r"""
const [debugPort, base] = process.argv.slice(1);
let cookies = '';
for await (const chunk of process.stdin) cookies += chunk;
const tabs = await (await fetch('http://127.0.0.1:' + debugPort + '/json/list')).json();
const socket = new WebSocket(tabs.find(tab => tab.type === 'page').webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once:true});
    socket.addEventListener('error', reject, {once:true});
});
let sequence = 0;
const pending = new Map();
socket.addEventListener('message', ({data}) => {
    const message = JSON.parse(data);
    const waiter = pending.get(message.id);
    if (!waiter) return;
    pending.delete(message.id);
    if (message.error) waiter.reject(new Error(message.error.message));
    else waiter.resolve(message.result);
});
const command = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++sequence;
    pending.set(id, {resolve, reject});
    socket.send(JSON.stringify({id, method, params}));
});
const evaluate = async (expression) => {
    const result = await command('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
};
const waitFor = async (expression, detail) => {
    const deadline = Date.now() + 12000;
    while (Date.now() < deadline) {
        if (await evaluate(expression)) return;
        await new Promise(resolve => setTimeout(resolve, 60));
    }
    throw new Error(detail);
};
try {
    for (const [name, value] of JSON.parse(cookies)) await command('Network.setCookie', {name, value, url: base});
    await command('Emulation.setDeviceMetricsOverride', {width: 1024, height: 560, deviceScaleFactor: 1, mobile: false});
    await command('Page.navigate', {url: base + '/?section=cloudflare&tab=executavel'});
    await waitFor("document.readyState === 'complete' && document.querySelector('#cloudflare-run-executable-diagnostic')", 'A aba Executável não foi aberta.');
    await evaluate("window.testPageInstance = 'portal'; window.originalDialog = document.querySelector('#cloudflare-executable-dialog'); document.querySelector('#cloudflare-run-executable-diagnostic').click()");
    await waitFor("document.querySelector('#cloudflare-executable-dialog[open]')?.textContent.includes('cloudflared fixture')", 'O resultado de diagnóstico não apareceu no diálogo.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDialog.isConnected")) throw new Error('O diagnóstico recarregou a página ou recriou o diálogo.');
    const scroll = await evaluate(`(() => {
        const body = window.originalDialog.querySelector('.portal-dialog-body');
        const {x,y,width,height} = body.getBoundingClientRect();
        const labels = [...body.querySelectorAll('dt')].map(item => item.getBoundingClientRect().left);
        const values = [...body.querySelectorAll('dd')].map(item => item.getBoundingClientRect().left);
        return {x:x+width/2, y:y+Math.min(height/2,40), overflow:body.scrollHeight > body.clientHeight,
                background:document.scrollingElement.scrollTop, aligned:labels.length === 30
                    && Math.max(...labels)-Math.min(...labels) < 1 && Math.max(...values)-Math.min(...values) < 1};
    })()`);
    if (!scroll.overflow || !scroll.aligned) throw new Error('O conteúdo longo precisa rolar com os diagnósticos alinhados.');
    await command('Input.dispatchMouseEvent', {type:'mouseWheel', x:scroll.x, y:scroll.y, deltaX:0, deltaY:480});
    await waitFor("window.originalDialog.querySelector('.portal-dialog-body').scrollTop > 0", 'O conteúdo do diálogo não rolou.');
    await command('Input.dispatchMouseEvent', {type:'mouseWheel', x:5, y:50, deltaX:0, deltaY:480});
    await new Promise(resolve => setTimeout(resolve, 250));
    if (await evaluate("document.scrollingElement.scrollTop") !== scroll.background) throw new Error('O scroll escapou do diálogo e moveu a página.');

    await evaluate("window.originalDialog.close(); document.querySelector('#cloudflare-discover-binary').requestSubmit()");
    await waitFor("[...document.querySelectorAll('#cloudflare-select-binary option')].some(option => option.label.includes('Versão anterior'))", 'A lista de executáveis não incluiu a versão anterior.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDialog.isSameNode(document.querySelector('#cloudflare-executable-dialog'))")) {
        throw new Error('A verificação de executáveis substituiu o diálogo independente ou recarregou a página.');
    }
    await evaluate(`(() => {
        const form = document.querySelector('#cloudflare-select-binary');
        form.elements.path.value = [...form.elements.path.options].find(item => item.label.includes('Versão anterior')).value;
        form.requestSubmit();
    })()`);
    await waitFor("document.querySelector('#cloudflare-executable-current')?.textContent.includes('2026.9.1')", 'A versão anterior não foi selecionada.');
    await evaluate("const install = document.querySelector('#cloudflare-install-binary'); install.elements.confirm.click(); install.requestSubmit()");
    await waitFor("document.querySelector('#cloudflare-executable-install-status')?.textContent.includes('Instalando cloudflared')", 'A instalação não informou progresso no bloco.');
    await waitFor("document.querySelector('#cloudflare-executable-current')?.textContent.includes('2026.11.0')", 'A instalação não atualizou a versão em uso.');
    if (!await evaluate("window.testPageInstance === 'portal' && !document.querySelector('#cloudflare-executavel').textContent.includes('Operações recentes')")) {
        throw new Error('A instalação recarregou o portal ou apresentou operações fora do bloco.');
    }

    await evaluate("window.originalDrawer = document.querySelector('#settings-drawer'); document.querySelector('#settings-drawer a[href=\"?section=skills\"]').click()");
    await waitFor("location.search === '?section=skills' && document.querySelector('input[value=\"skill:fixture\"]')", 'A navegação não abriu a página de Skills.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDrawer.isConnected")) throw new Error('A navegação recriou o portal.');
    await evaluate("const skill = document.querySelector('input[value=\"skill:fixture\"]').form; window.oldSkillRevision = skill.elements.revision.value; skill.elements.enabled.click(); skill.requestSubmit()");
    await waitFor("document.body.textContent.includes('Estado de publicação da skill salvo')", 'O salvamento de Skills não retornou confirmação.');
    if (!await evaluate("window.testPageInstance === 'portal' && document.querySelector('input[value=\"skill:fixture\"]').form.elements.enabled.checked")) {
        throw new Error('O salvamento recarregou a página ou não refletiu a configuração da Skill.');
    }
    await evaluate("const staleSkill = document.querySelector('input[value=\"skill:fixture\"]').form; staleSkill.elements.revision.value = window.oldSkillRevision; staleSkill.elements.enabled.click(); staleSkill.requestSubmit()");
    await waitFor("document.querySelector('[data-portal-messages] [role=alert]') && document.querySelector('input[value=\"skill:fixture\"]').form.elements.revision.value !== window.oldSkillRevision", 'Uma revisão antiga de Skills não recebeu a configuração atual.');
    const invalidCsrf = await evaluate("(async () => { const r = await fetch('?section=skills', {method:'POST', headers:{Accept:'application/json'}, body:new URLSearchParams({action:'skill:fixture', revision:window.oldSkillRevision, csrf:'invalid'})}); return {status:r.status, markup:(await r.json()).markup}; })()");
    if (invalidCsrf.status !== 403 || invalidCsrf.markup) throw new Error('A operação JSON aceitou um token CSRF inválido.');

    await evaluate("document.querySelector('#settings-drawer a[href=\"?section=git\"]').click()");
    await waitFor("location.search === '?section=git' && document.getElementById('form-update:refresh-controls')", 'A navegação não abriu o Git.');
    await waitFor("!document.querySelector('#portal-settings-panel').textContent.includes('Aguardando consulta')", 'A entrada no Git não carregou o estado da atualização.');
    await evaluate("document.getElementById('form-update:refresh-controls').requestSubmit()");
    await waitFor("document.querySelector('[data-portal-messages] [role=alert]')", 'A falha de consulta ao upstream não foi apresentada.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDrawer.isConnected")) throw new Error('A consulta Git recarregou o portal.');

    await evaluate("history.back()");
    await waitFor("location.search === '?section=skills' && document.querySelector('input[value=\"skill:fixture\"]')", 'O histórico não restaurou a aba de Skills.');
    await evaluate("history.back()");
    await waitFor("location.search === '?section=cloudflare&tab=executavel' && document.querySelector('#cloudflare-executable-dialog')", 'O histórico não restaurou o Executável.');
    if (!await evaluate("window.testPageInstance === 'portal' && window.originalDrawer.isConnected")) throw new Error('Voltar no histórico recarregou o portal.');

    await evaluate("document.querySelector('#settings-drawer a[href=\"?section=conversas\"]').click()");
    await waitFor("document.querySelector('#portal-view[data-portal-chat=preview] [data-chat-input]')", 'A navegação não abriu a prévia de conversas.');
    await evaluate("window.chatDraft = document.querySelector('[data-chat-input]'); window.chatDraft.value = 'Rascunho no portal'; document.querySelector('#settings-drawer a[href=\"?section=skills\"]').click()");
    await waitFor("document.querySelector('input[value=\"skill:fixture\"]')", 'A saída de Conversas não abriu as configurações.');
    await evaluate("history.back()");
    await waitFor("window.chatDraft.isConnected && window.chatDraft.value === 'Rascunho no portal'", 'O histórico descartou um rascunho de Conversas.');

    await command('Network.clearBrowserCookies');
    const access = await evaluate("(async () => { const r = await fetch('?section=skills', {headers:{Accept:'application/json'}}); return {status:r.status, markup: (await r.json()).markup}; })()");
    if (access.status !== 401 || access.markup) throw new Error('A navegação JSON aceitou uma sessão ausente.');
} finally {
    socket.send(JSON.stringify({id: ++sequence, method:'Browser.close'}));
    socket.close();
}
"""


def _chromium() -> str | None:
    for name in ("chrome", "google-chrome", "chromium", "chromium-browser", "msedge"):
        if executable := shutil.which(name):
            return executable
    if os.name == "nt":
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if root := os.environ.get(variable):
                for name in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                    path = Path(root) / name
                    if path.is_file():
                        return str(path)
    return None


def _debug_port(profile: Path, browser: subprocess.Popen) -> str:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and browser.poll() is None:
        try:
            return (profile / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0]
        except (OSError, IndexError):
            time.sleep(0.1)
    raise AssertionError("O Chromium não disponibilizou o canal local de teste.")


def test_portal_updates_in_place_with_protected_navigation(tmp_path: Path) -> None:
    php, node, chromium = shutil.which("php"), shutil.which("node"), _chromium()
    if not all((php, node, chromium)):
        pytest.skip("PHP, Node.js e Chromium são necessários para o teste de navegador.")
    if subprocess.run([node, "-e", "process.exit(typeof WebSocket === 'function' ? 0 : 1)"], check=False).returncode:
        pytest.skip("O Node.js instalado não inclui o cliente WebSocket.")
    shutil.copytree(ROOT / "webui", tmp_path / "webui")
    module = tmp_path / "onmyoji-daemon/src/onmyoji_daemon/cloudflare_tunnel/web.py"
    module.parent.mkdir(parents=True)
    module.write_text(PYTHON_BRIDGE, encoding="utf-8")
    config = tmp_path / "configs/onmyoji-system.toml"
    config.parent.mkdir()
    config.write_text(f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n', encoding="utf-8")
    catalog = config.parent / "shikigami" / "skills.toml"
    catalog.parent.mkdir()
    catalog.write_text('schema_version = 1\n[skills.fixture]\nmode = "managed_copy"\nenabled = false\n', encoding="utf-8")
    skill = tmp_path / "shikigami-skills" / "fixture" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# Skill de teste\n", encoding="utf-8")
    create_admin(php, tmp_path)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    base = f"http://{address}"
    environment = {key: value for key, value in os.environ.items() if key != "ONMYOJI_WEBUI_PROXY_TOKEN"}
    client, cookies = new_browser()
    profile = tmp_path / "chromium"
    chrome_args = [chromium, "--headless=new", "--no-first-run", "--disable-background-networking", "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                   f"--user-data-dir={profile}", "about:blank"]
    if os.name != "nt" and os.getuid() == 0:
        chrome_args.insert(1, "--no-sandbox")
    detached_output = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    with subprocess.Popen([php, "-S", address, "-t", "webui/public"], cwd=tmp_path, env=environment, **detached_output) as server:
        try:
            sign_in(client, base, server=server)
            options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
            with subprocess.Popen(chrome_args, cwd=tmp_path, **detached_output, **options) as browser:
                try:
                    port = _debug_port(profile, browser)
                    completed = subprocess.run([node, "--input-type=module", "-e", PORTAL_CHECK, port, base],
                                               input=json.dumps([(cookie.name, cookie.value) for cookie in cookies]),
                                               cwd=tmp_path, env=environment, capture_output=True, check=False, encoding="utf-8", timeout=75)
                    assert completed.returncode == 0, completed.stderr
                    assert "enabled = true" in catalog.read_text(encoding="utf-8")
                finally:
                    if browser.poll() is None:
                        try:
                            browser.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            browser.terminate()
        finally:
            server.terminate()
