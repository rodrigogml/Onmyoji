"""Suporte a verificações da Web UI com um perfil descartável do Chromium."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import time

import pytest


BROWSER_START = r"""
const [debugPort, base] = process.argv.slice(2);
let cookies = '';
for await (const chunk of process.stdin) cookies += chunk;
const tabs = await (await fetch('http://127.0.0.1:' + debugPort + '/json/list')).json();
const socket = new WebSocket(tabs.find(tab => tab.type === 'page').webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
    socket.addEventListener('open', resolve, {once:true});
    socket.addEventListener('error', reject, {once:true});
});
let sequence = 0;
let scriptError;
const pending = new Map();
socket.addEventListener('message', ({data}) => {
    const message = JSON.parse(data);
    if (message.method === 'Runtime.exceptionThrown') {
        const detail = message.params.exceptionDetails;
        scriptError = detail.exception?.description || detail.text;
    }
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
    throw new Error(detail + (scriptError ? '\n' + scriptError : ''));
};
try {
    await command('Runtime.enable');
    for (const [name, value] of JSON.parse(cookies)) await command('Network.setCookie', {name, value, url: base});
"""

BROWSER_CLOSE = r"""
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


def run_browser_check(tmp_path: Path, base: str, cookies, script: str, *, timeout: int = 75) -> None:
    node, chromium = shutil.which("node"), _chromium()
    if not node or not chromium:
        pytest.skip("Node.js e Chromium são necessários para o teste de navegador.")
    if subprocess.run([node, "-e", "process.exit(typeof WebSocket === 'function' ? 0 : 1)"], check=False).returncode:
        pytest.skip("O Node.js instalado não inclui o cliente WebSocket.")
    profile = tmp_path / "chromium"
    arguments = [chromium, "--headless=new", "--no-first-run", "--disable-background-networking",
                 "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                 f"--user-data-dir={profile}", "about:blank"]
    if os.name != "nt" and os.getuid() == 0:
        arguments.insert(1, "--no-sandbox")
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    with subprocess.Popen(arguments, cwd=tmp_path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options) as browser:
        try:
            port = _debug_port(profile, browser)
            scenario = tmp_path / "browser-check.mjs"
            scenario.write_text(BROWSER_START + script + BROWSER_CLOSE, encoding="utf-8")
            completed = subprocess.run([node, str(scenario), port, base],
                                       input=json.dumps([(cookie.name, cookie.value) for cookie in cookies]),
                                       cwd=tmp_path, capture_output=True, check=False, encoding="utf-8", timeout=timeout)
            assert completed.returncode == 0, completed.stderr
        finally:
            if browser.poll() is None:
                try:
                    browser.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    browser.terminate()
