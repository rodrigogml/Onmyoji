"""Exercita o Git e os formulários do atualizador com o serviço Windows simulado."""
from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
BACKEND = """
import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
action = sys.argv[1]
assert len(sys.argv) == 2 and sys.flags.isolated and sys.dont_write_bytecode
state_path = root / 'tmp' / 'fixture-service.json'
state = json.loads(state_path.read_text(encoding='utf-8'))
layout = root / 'onmyoji-daemon' / 'src' / 'onmyoji_daemon' / 'state_layout.py'
version = layout.read_text(encoding='utf-8').splitlines()[0]
state['calls'].append([action, version])
result = {'ok': True}
if action == 'inspect':
    result['status'] = state['service']
elif state['fail'] == action:
    code = 'migration_failed' if action == 'migrate' else 'uac_cancelled'
    message = 'Falha de migração simulada.' if action == 'migrate' else 'A autorização UAC foi cancelada.'
    result = {'ok': False, 'error': {'code': code, 'message': message}}
elif action == 'stop':
    assert state['service'] == 'running'
    state['service'] = 'stopped'
    if state.get('edit_on_stop'):
        (root / 'identity.txt').write_text('alteração concorrente', encoding='utf-8')
elif action == 'migrate':
    assert state['service'] != 'running'
elif action == 'start':
    assert state['service'] == 'stopped'
    state['service'] = 'running'
else:
    raise AssertionError(action)
state_path.write_text(json.dumps(state), encoding='utf-8')
print(json.dumps(result))
"""


class UpdateForms(HTMLParser):
    def __init__(self, page: str) -> None:
        super().__init__()
        self.forms: dict[str, dict[str, str]] = {}
        self.fields: dict[str, str] | None = None
        self.feed(page)

    def handle_starttag(self, tag, attributes) -> None:
        if tag == "form":
            self.fields = {}
        if tag == "input" and self.fields is not None:
            fields = dict(attributes)
            if fields.get("type") == "hidden" and fields.get("name"):
                self.fields[fields["name"]] = fields.get("value", "")

    def handle_endtag(self, tag) -> None:
        if tag == "form" and self.fields is not None:
            if "action" in self.fields:
                self.forms[self.fields["action"]] = self.fields
            self.fields = None


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout.strip()


@pytest.fixture
def windows_preview(tmp_path):
    if os.name != "nt":
        pytest.skip("O ciclo de vida da Web UI em teste é específico do Windows.")
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")

    upstream = tmp_path / "upstream"
    upstream.mkdir()
    shutil.copytree(ROOT / "webui", upstream / "webui")
    (upstream / "webui/windows_update.py").write_text(BACKEND, encoding="utf-8")
    (upstream / ".gitignore").write_text("/configs/\n/state/\n/tmp/\n", encoding="utf-8")
    (upstream / "identity.txt").write_text("identidade original", encoding="utf-8")
    layout = upstream / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    layout.parent.mkdir(parents=True)
    layout.write_text('LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.11.29.8"\n', encoding="utf-8")
    git(upstream, "init", "-b", "main")
    git(upstream, "config", "user.name", "Teste")
    git(upstream, "config", "user.email", "teste@example.invalid")
    git(upstream, "add", ".")
    git(upstream, "commit", "-qm", "Base anterior")
    instance = tmp_path / "Instância de teste"
    git(tmp_path, "clone", "--origin", "upstream", str(upstream), str(instance))
    git(instance, "config", "user.name", "Teste")
    git(instance, "config", "user.email", "teste@example.invalid")
    (instance / "identity.txt").write_text("identidade local", encoding="utf-8")
    git(instance, "commit", "-qam", "Preserva identidade do Shikigami")
    (instance / "configs").mkdir()
    (instance / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(sys.executable)}\n',
        encoding="utf-8",
    )
    (instance / "tmp").mkdir()
    state_path = instance / "tmp/fixture-service.json"
    state_path.write_text(json.dumps({"service": "running", "fail": None, "calls": []}), encoding="utf-8")
    layout.write_text('LAYOUT_VERSION = 3\nSETUP_VERSION = "2026.11.29.9"\n', encoding="utf-8")
    git(upstream, "commit", "-qam", "Muda layout do estado")
    target = git(upstream, "rev-parse", "HEAD")
    initial = git(instance, "rev-parse", "HEAD")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"127.0.0.1:{listener.getsockname()[1]}"
    password = "fixture-update"
    environment = {**os.environ, "ONMYOJI_WEBUI_PASSWORD": password}
    environment.pop("PHP_CLI_SERVER_WORKERS", None)
    browser = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
    )

    def request(fields=None, *, check=False, host=None):
        url = f"http://{address}/?section=git" + ("&check-update=1" if check else "")
        authorization = "Basic " + base64.b64encode(f"onmyoji:{password}".encode()).decode()
        headers = {"Authorization": authorization}
        if host:
            headers["Host"] = host
        data = urllib.parse.urlencode(fields).encode() if fields is not None else None
        with browser.open(urllib.request.Request(url, data=data, headers=headers), timeout=30) as response:
            return response.read().decode("utf-8")

    def page_fields(page, action):
        return UpdateForms(page).forms[action]

    def edit_state(**values):
        state = read_state()
        state_path.write_text(json.dumps(state | values), encoding="utf-8")

    def read_state():
        return json.loads(state_path.read_text(encoding="utf-8"))

    server = subprocess.Popen(
        [php, "-S", address, "-t", "webui/public"], cwd=instance, env=environment,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(80):
            try:
                first = request(check=True)
                break
            except urllib.error.HTTPError:
                raise
            except urllib.error.URLError:
                if server.poll() is not None:
                    raise
                time.sleep(0.05)
        else:
            pytest.fail("O servidor PHP não iniciou.")
        yield instance, initial, target, request, page_fields, first, edit_state, read_state
    finally:
        server.terminate()
        server.wait(timeout=10)


def operations(state):
    return [action for action, _ in state["calls"] if action != "inspect"]


def test_windows_update_stops_merges_migrates_and_starts_from_web(windows_preview):
    root, initial, target, request, fields, first, _, read_state = windows_preview
    apply = fields(first, "update:apply")
    with pytest.raises(urllib.error.HTTPError) as response:
        request(apply | {"csrf": "invalido"})
    assert response.value.code == 403
    assert not operations(read_state())

    page = request(apply)
    assert "Shikigami atualizado" in page
    assert git(root, "rev-parse", "HEAD") != initial
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert (root / "identity.txt").read_text(encoding="utf-8") == "identidade local"
    state = read_state()
    assert state["service"] == "running"
    assert [call for call in state["calls"] if call[0] != "inspect"] == [
        ["stop", "LAYOUT_VERSION = 2"],
        ["migrate", "LAYOUT_VERSION = 3"],
        ["start", "LAYOUT_VERSION = 3"],
    ]


def test_windows_update_cancel_before_stop_preserves_service_and_git(windows_preview):
    root, initial, _, request, fields, first, edit_state, read_state = windows_preview
    edit_state(fail="stop")

    page = request(fields(first, "update:apply"))
    assert "autorização UAC foi cancelada" in page
    assert git(root, "rev-parse", "HEAD") == initial
    assert read_state()["service"] == "running"
    assert operations(read_state()) == ["stop"]
    assert "update:resume" not in UpdateForms(page).forms


@pytest.mark.parametrize(("failed", "before_retry", "after_retry"), [
    ("migrate", ["stop", "migrate"], ["stop", "migrate", "migrate", "start"]),
    ("start", ["stop", "migrate", "start"], ["stop", "migrate", "start", "start"]),
])
def test_windows_update_retries_only_the_pending_operations(windows_preview, failed, before_retry, after_retry):
    root, initial, target, request, fields, first, edit_state, read_state = windows_preview
    edit_state(fail=failed)
    page = request(fields(first, "update:apply"))
    assert git(root, "rev-parse", "HEAD") != initial
    applied = git(root, "rev-parse", "HEAD")
    git(root, "merge-base", "--is-ancestor", target, applied)
    assert read_state()["service"] == "stopped"
    assert operations(read_state()) == before_retry

    edit_state(fail=None)
    page = request(fields(page, "update:resume"))
    assert "update:resume" not in UpdateForms(page).forms
    assert git(root, "rev-parse", "HEAD") == applied
    assert operations(read_state()) == after_retry
    assert read_state()["service"] == "running"


def test_windows_update_keeps_initially_stopped_service_stopped(windows_preview):
    root, _, target, request, fields, first, edit_state, read_state = windows_preview
    edit_state(service="stopped")

    request(fields(first, "update:apply"))
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert read_state()["service"] == "stopped"
    assert operations(read_state()) == ["migrate"]


def test_windows_update_does_not_continue_after_checkout_changes_during_uac(windows_preview):
    root, initial, _, request, fields, first, edit_state, read_state = windows_preview
    edit_state(edit_on_stop=True)

    page = request(fields(first, "update:apply"))
    assert git(root, "rev-parse", "HEAD") == initial
    assert (root / "identity.txt").read_text(encoding="utf-8") == "alteração concorrente"
    assert operations(read_state()) == ["stop"]
    assert "update:resume" not in UpdateForms(page).forms
    assert read_state()["service"] == "stopped"


def test_windows_update_rejects_runtime_operation_when_host_is_not_local(windows_preview):
    root, initial, _, request, fields, first, _, read_state = windows_preview

    request(fields(first, "update:apply"), host="shikigami.example.test")
    assert git(root, "rev-parse", "HEAD") == initial
    assert not read_state()["calls"]


def test_windows_update_restarts_previous_service_after_safe_merge_abort(windows_preview):
    root, initial, _, request, fields, first, _, read_state = windows_preview
    hook = root / ".git/hooks/pre-merge-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="ascii", newline="\n")
    hook.chmod(hook.stat().st_mode | 0o111)

    page = request(fields(first, "update:apply"))
    assert "Shikigami atualizado" not in page
    assert git(root, "rev-parse", "HEAD") == initial
    assert not git(root, "status", "--porcelain")
    assert operations(read_state()) == ["stop", "start"]
    assert all(version == "LAYOUT_VERSION = 2" for action, version in read_state()["calls"] if action in {"stop", "start"})
    assert read_state()["service"] == "running"
