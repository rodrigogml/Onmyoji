"""Exercita o Git e os formulários do atualizador com o serviço Windows simulado."""
from __future__ import annotations

import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import pytest

from tests.test_web_conversations_http import panel
from tests.test_web_update_destination import backend
from tests.web_admin_http import create_admin, new_browser, sign_in, tls_certificate
from webui import start


ROOT = Path(__file__).resolve().parents[1]
GITIGNORE_BLOCK = (
    "# BEGIN ONMYOJI MANAGED GITIGNORE\n"
    "/operacao-do-teste/\n"
    "/state/\n"
    "/tmp/\n"
    "# END ONMYOJI MANAGED GITIGNORE\n"
)
BACKEND = """
import json
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
action = sys.argv[1]
assert len(sys.argv) == 2 and sys.flags.isolated and sys.dont_write_bytecode
state_path = root / 'tmp' / 'fixture-service.json'
state = json.loads(state_path.read_text(encoding='utf-8'))
layout = root / 'onmyoji-daemon' / 'src' / 'onmyoji_daemon' / 'state_layout.py'
source = layout.read_text(encoding='utf-8')
version = source.splitlines()[0]
state['calls'].append([action, version])
if action == 'start':
    state.setdefault('settings_at_start', []).append({
        'prepared': (root / 'prepared.txt').read_text(encoding='utf-8'),
        'draft': (root / 'novo rascunho.txt').is_file(),
    })
result = {'ok': True}
if action == 'stop' and 'unconfirmed_stop' in state:
    state['service'] = state['unconfirmed_stop']
    result = {'ok': False, 'error': {'code': 'service_readiness_failed', 'message': 'Parada não confirmada.'}}
elif state['fail'] == action:
    code = {'migrate': 'migration_failed', 'check-control': 'service_control_denied'}.get(action, 'service_control_failed')
    message = 'A conta do painel não pode parar e iniciar este serviço.' if action == 'check-control' else 'Falha simulada.'
    result = {'ok': False, 'error': {'code': code, 'message': message}}
elif action in {'inspect', 'check-control'}:
    result['status'] = state['service']
elif action == 'stop':
    assert state['service'] == 'running'
    state['service'] = 'stopped'
    if state.get('edit_on_stop'):
        (root / 'identity.txt').write_text('alteração concorrente', encoding='utf-8')
elif action == 'migrate':
    assert state['service'] != 'running'
    for old, new in state.get('migration_moves', {}).items():
        destination = root / new
        destination.parent.mkdir(parents=True, exist_ok=True)
        (root / old).replace(destination)
    if state.get('edit_on_migrate'):
        (root / 'identity.txt').write_text('alteração concorrente', encoding='utf-8')
elif action == 'start':
    assert state['service'] == 'stopped'
    state['service'] = 'running'
    state['daemon_version'] = re.search(r'SETUP_VERSION = "([^"]+)"', source)[1]
else:
    raise AssertionError(action)
state_path.write_text(json.dumps(state), encoding='utf-8')
print(json.dumps(result))
"""


DAEMON_BACKEND = """
import json
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
state_path = root / 'tmp/fixture-service.json'
state = json.loads(state_path.read_text(encoding='utf-8'))
layout = root / 'onmyoji-daemon/src/onmyoji_daemon/state_layout.py'
installed = re.search(r'SETUP_VERSION = "([^"]+)"', layout.read_text(encoding='utf-8'))[1]
if sys.argv[1:] == ['--control-status']:
    version = state.get('daemon_version')
    reachable = state['service'] == 'running' and version is not None
    print(json.dumps({'reachable': reachable, 'linked': reachable, 'active': reachable, 'installed': True,
                      'version': version, 'installed_version': installed, 'pid': 1000}))
elif sys.argv[1:] == ['--action', 'restart']:
    state.setdefault('daemon_calls', []).append(sys.argv[2])
    state['daemon_version'] = installed
    state_path.write_text(json.dumps(state), encoding='utf-8')
    print(json.dumps({'ok': True}))
else:
    raise AssertionError(sys.argv[1:])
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


class UpdateChanges(HTMLParser):
    def __init__(self, page: str) -> None:
        super().__init__()
        self.rows: dict[str, list[str]] = {}
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.feed(page)

    def handle_starttag(self, tag, attributes) -> None:
        if tag == "tr" and "data-update-local-path" in dict(attributes):
            self.row = []
        if tag in ("th", "td") and self.row is not None:
            self.cell = []

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag) -> None:
        if tag in ("th", "td") and self.cell is not None and self.row is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        if tag == "tr" and self.row is not None:
            path, *states = self.row
            self.rows[path] = states
            self.row = None


class LocalReviewButton(HTMLParser):
    def __init__(self, page: str) -> None:
        super().__init__()
        self.button = None
        self.feed(page)

    def handle_starttag(self, tag, attributes) -> None:
        fields = dict(attributes)
        if tag == "button" and fields.get("id") == "update-local-changes-review-trigger":
            self.button = fields


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout.strip()


def update_preview(tmp_path, *, windows_layout, gitignore_policy=False):
    php = shutil.which("php")
    if php is None:
        pytest.skip("PHP CLI não disponível.")

    upstream = tmp_path / "upstream"
    upstream.mkdir()
    shutil.copytree(ROOT / "webui", upstream / "webui")
    (upstream / "webui/windows_update.py").write_text(BACKEND, encoding="utf-8")
    (upstream / "webui/linux_update.py").write_text(BACKEND, encoding="utf-8")
    (upstream / "webui/daemon_status.py").write_text(DAEMON_BACKEND, encoding="utf-8")
    (upstream / ".gitignore").write_text("/configs/\n/state/\n/tmp/\n", encoding="utf-8")
    (upstream / "identity.txt").write_text("identidade original", encoding="utf-8")
    (upstream / "prepared.txt").write_text("base preparada\n", encoding="utf-8")
    (upstream / "observação & revisão.txt").write_text("base em revisão\n", encoding="utf-8")
    layout = upstream / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    layout.parent.mkdir(parents=True)
    layout_source = 'LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.11.29.8"\n'
    if gitignore_policy:
        package = ROOT / "onmyoji-daemon/src/onmyoji_daemon"
        shutil.copytree(package, layout.parent, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        layout_source = layout.read_text(encoding="utf-8")

    def write_layout(version, setup_version):
        source = re.sub(r"(?m)^LAYOUT_VERSION = \d+$", f"LAYOUT_VERSION = {version}", layout_source)
        source = re.sub(r'^SETUP_VERSION = "[^"]+"$', f'SETUP_VERSION = "{setup_version}"', source, flags=re.MULTILINE)
        layout.write_text(source, encoding="utf-8")

    write_layout(2, "2026.11.29.8")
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
    create_admin(php, instance)
    state_path = instance / "tmp/fixture-service.json"
    state_path.write_text(json.dumps({"service": "running" if windows_layout else "absent", "fail": None, "calls": []}), encoding="utf-8")
    version = 3 if windows_layout else 2
    write_layout(version, "2026.11.29.9")
    if gitignore_policy:
        template = upstream / "shikigami-template/.gitignore"
        template.parent.mkdir()
        template.write_text("# Regra fora do bloco do upstream\n" + GITIGNORE_BLOCK, encoding="utf-8")
        git(upstream, "add", "--", "shikigami-template/.gitignore")
    git(upstream, "commit", "-qam", "Atualiza a base")
    target = git(upstream, "rev-parse", "HEAD")
    initial = git(instance, "rev-parse", "HEAD")

    tls = None
    if windows_layout:
        certificate, key = tls_certificate(tmp_path)
        tls = start._tls_context(certificate, key)
        browser, _ = new_browser(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(certificate))))
    else:
        browser, _ = new_browser()

    def request(fields=None, *, check=False, refresh_upstream=False, ajax=False):
        starts_job = fields is not None and fields.get("action") in {"update:apply", "update:resume", "update:restart-daemon"}
        url = address + "/?section=git"
        if check or refresh_upstream:
            url += "&check-update=1"
        if refresh_upstream:
            url += "&refresh-upstream=1"
        headers = {}
        if ajax:
            headers["Accept"] = "application/json"
        data = urllib.parse.urlencode(fields).encode() if fields is not None else None
        web_request = urllib.request.Request(url, data=data, headers=headers)
        if not ajax:
            with browser.open(web_request, timeout=60) as response:
                page = response.read().decode("utf-8")
            if starts_job and ('data-update-job="queued"' in page or 'data-update-job="running"' in page):
                wait_update_job()
                return request()
            return page
        try:
            response = browser.open(web_request, timeout=60)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            assert response.headers.get_content_type() == "application/json"
            result = json.load(response)
            if starts_job and result.get("ok"):
                assert result["message"]["kind"] == "pending"
                job = wait_update_job()
                if job["status"] == "error":
                    result["ok"] = False
                    result["message"] = {"kind": job.get("kind", "error"), "text": job["message"]}
                    return 422, result
                result["message"] = {"kind": "success", "text": job["message"]}
            return response.code, result

    def wait_update_job():
        path = instance / "tmp/web-ui/update/job.json"
        deadline = time.monotonic() + 150
        last_status = "sem registro"
        while time.monotonic() < deadline:
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(.05)
                continue
            if job["status"] in {"success", "error"}:
                return job
            last_status = job["status"]
            time.sleep(.05)
        raise AssertionError(f"O processo independente de atualização não concluiu ({last_status}).")

    def page_fields(page, action):
        return UpdateForms(page).forms[action]

    def edit_state(**values):
        state = read_state()
        state_path.write_text(json.dumps(state | values), encoding="utf-8")

    def read_state():
        return json.loads(state_path.read_text(encoding="utf-8"))

    with pytest.MonkeyPatch.context() as monkeypatch, panel(php, instance, monkeypatch, tls_context=tls) as (address, server):
        sign_in(browser, address, server=server)
        first = request(check=True)
        yield instance, initial, target, request, page_fields, first, edit_state, read_state


@pytest.fixture
def windows_preview(tmp_path):
    if os.name != "nt":
        pytest.skip("O ciclo de vida da Web UI em teste é específico do Windows.")
    yield from update_preview(tmp_path, windows_layout=True)


@pytest.fixture
def local_preview(tmp_path):
    yield from update_preview(tmp_path, windows_layout=False)


@pytest.fixture
def policy_preview(tmp_path):
    yield from update_preview(tmp_path, windows_layout=False, gitignore_policy=True)


def operations(state):
    return [action for action, _ in state["calls"] if action not in {"inspect", "check-control"}]


def preserve_changes(web, fields, mode, *, commit_message=""):
    action = fields(web(), "update:preserve-local")
    status, reply = web(action | {"preservation": mode, "commit_message": commit_message}, ajax=True)
    assert status == 200 and reply["ok"], reply.get("message")


def finish_job(web, payload):
    status, reply = web(payload, ajax=True)
    assert status == 200 and reply["ok"], reply.get("message")
    return web()


def test_update_prefers_upstream_and_restarts_only_after_installing_it(local_preview):
    root, _, _, request, fields, _, edit_state, read_state = local_preview
    edit_state(service="running", daemon_version="2026.11.29.7")
    available = request()
    assert 'data-update-guide="merge"' in available
    assert available.count('class="kpi-increase"') == 2
    assert 'update:restart-daemon' not in UpdateForms(available).forms

    git(root, "merge", "--no-edit", "upstream/main")
    old_confirmation = fields(request(), "update:restart-daemon")

    upstream = root.parent / "upstream"
    layout = upstream / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    layout.write_text('LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.11.29.10"\n', encoding="utf-8")
    git(upstream, "commit", "-qam", "Publica uma versão mais recente")
    git(root, "fetch", "upstream", "main")
    _, refused = request(old_confirmation, ajax=True)
    assert not refused["ok"] and "versões exibidas mudaram" in refused["message"]["text"]
    assert read_state().get("daemon_calls", []) == []

    git(root, "merge", "--no-edit", "upstream/main")
    head = git(root, "rev-parse", "HEAD")
    restart_page = request()
    assert 'data-update-guide="restart"' in restart_page
    assert restart_page.count('class="kpi-increase"') == 1
    _, result = request(fields(restart_page, "update:restart-daemon"), ajax=True)
    assert result["ok"] and result["message"]["text"].startswith("Daemon reiniciado com a versão 2026.11.29.10. O reinício levou ")
    assert git(root, "rev-parse", "HEAD") == head
    assert read_state()["daemon_calls"] == ["restart"]
    current = request()
    assert 'data-update-guide="current"' in current
    assert 'class="kpi-increase"' not in current


def test_version_only_update_waits_for_daemon_before_requesting_reload(local_preview):
    root, _, target, web, fields, first, edit_state, read_state = local_preview
    assert git(root, "diff", "--name-only", f"{target}^", target) == "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    edit_state(service="running", fail="start")

    status, reply = web(fields(first, "update:apply"), ajax=True)
    assert status == 422 and not reply["ok"]
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    job_path = root / "tmp/web-ui/update/job.json"
    job = json.loads(job_path.read_text(encoding="utf-8"))
    assert job["status"] == "error" and job["phase"] == "daemon" and not job.get("reload")
    assert operations(read_state()) == ["stop", "start"]
    assert read_state()["service"] == "stopped"

    edit_state(fail=None)
    finish_job(web, fields(web(), "update:resume"))
    job = json.loads(job_path.read_text(encoding="utf-8"))
    assert job["status"] == "success" and job["restarted"] and job["reload"]
    assert "O reinício levou " in job["message"]
    assert job["deadline"] >= job["created"] + 300
    assert operations(read_state()) == ["stop", "start", "start"]
    state = read_state()
    assert state["service"] == "running" and state["daemon_version"] == "2026.11.29.9"


def test_windows_update_completes_merge_and_restart_in_the_same_remote_job(windows_preview):
    root, initial, target, request, fields, first, _, read_state = windows_preview
    apply = fields(first, "update:apply")
    with pytest.raises(urllib.error.HTTPError) as response:
        request(apply | {"csrf": "invalido"})
    assert response.value.code == 403
    assert not operations(read_state())

    page = finish_job(request, apply)
    assert git(root, "rev-parse", "HEAD") != initial
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert (root / "identity.txt").read_text(encoding="utf-8") == "identidade local"
    assert read_state()["service"] == "running"
    assert "update:apply" not in UpdateForms(page).forms
    assert "update:resume" not in UpdateForms(page).forms
    assert git(root, "log", "-1", "--format=%s") == "Merge de atualização do Onmyōji"
    state = read_state()
    assert state["service"] == "running"
    assert [call for call in state["calls"] if call[0] not in {"inspect", "check-control"}] == [
        ["stop", "LAYOUT_VERSION = 3"],
        ["migrate", "LAYOUT_VERSION = 3"],
        ["start", "LAYOUT_VERSION = 3"],
    ]
    assert "Todos os commits do upstream estão integrados ao Shikigami." in request()


def test_windows_update_checks_service_access_before_changing_git(windows_preview):
    root, initial, _, request, fields, first, edit_state, read_state = windows_preview
    edit_state(fail="check-control")

    status, reply = request(fields(first, "update:apply"), ajax=True)
    assert status == 422 and not reply["ok"], reply.get("message")
    assert reply["message"]["text"] == "A conta do painel não pode parar e iniciar este serviço."
    assert git(root, "rev-parse", "HEAD") == initial
    assert read_state()["service"] == "running"
    assert not operations(read_state())
    assert "update:apply" in UpdateForms(request(check=True)).forms
    assert not (root / "state/web-ui/windows-update.json").exists()


@pytest.mark.parametrize("service_status", ["running", "stopped"])
def test_windows_update_rechecks_the_service_after_a_stop_timeout(windows_preview, service_status):
    root, _, target, request, fields, first, edit_state, read_state = windows_preview
    edit_state(unconfirmed_stop=service_status)

    status, result = request(fields(first, "update:apply"), ajax=True)

    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert read_state()["service"] == "running"
    journal = root / "state/web-ui/windows-update.json"
    if service_status == "stopped":
        assert status == 200 and result["ok"], result.get("message")
        assert operations(read_state()) == ["stop", "migrate", "start"]
        assert not journal.exists()
    else:
        assert status == 422 and not result["ok"], result.get("message")
        assert operations(read_state()) == ["stop"]
        assert json.loads(journal.read_text(encoding="utf-8"))["phase"] == "stop"


@pytest.mark.parametrize("mode", ["tracked-runtime", "local-stash", "concurrent-edit"])
def test_windows_update_allows_only_the_deletions_caused_by_moving_tracked_runtime(windows_preview, mode):
    root, _, target, request, fields, _, edit_state, read_state = windows_preview
    moves = {
        "archived_sessions/rollout.jsonl": "state/sessions/codex/archived_sessions/rollout.jsonl",
        "configs/daemon/services/gateway/tls/ca-key.pem": "state/daemon/services/gateway/tls/ca-key.pem",
        "configs/daemon/services/mini-apps/tls/ca-key.pem": "shikigami-miniapps/.state/tls/ca-key.pem",
        "configs/daemon/services/mini-apps/backend-images.toml": "shikigami-miniapps/.state/backend-images.toml",
        "configs/daemon/services/callbacks/tls/gateway-key.pem": "state/daemon/services/callbacks/tls/gateway-key.pem",
        "state_5.sqlite": "state/sessions/codex/state_5.sqlite",
    }
    for old in moves:
        path = root / old
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("estado anteriormente versionado", encoding="utf-8")
    git(root, "add", "-f", "--", *moves)
    git(root, "commit", "-qm", "Estado legado no índice")
    edit_state(migration_moves=moves, edit_on_migrate=mode == "concurrent-edit")
    if mode == "local-stash":
        (root / "prepared.txt").write_text("ajuste de configuração\n", encoding="utf-8")
        preserve_changes(request, fields, "stash")

    status, result = request(fields(request(check=True), "update:apply"), ajax=True)

    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert all((root / new).is_file() and not (root / old).exists() for old, new in moves.items())
    if mode == "concurrent-edit":
        assert status == 422 and not result["ok"], result.get("message")
        assert operations(read_state()) == ["stop", "migrate"]
    else:
        assert status == 200 and result["ok"], result.get("message")
        assert operations(read_state()) == ["stop", "migrate", "start"]
        assert read_state()["service"] == "running"
    if mode == "local-stash":
        assert read_state()["settings_at_start"][-1]["prepared"] == "ajuste de configuração\n"
        assert not git(root, "stash", "list")


@pytest.mark.parametrize(("failed", "before_retry", "after_retry"), [
    ("stop", ["stop"], ["stop", "stop", "migrate", "start"]),
    ("migrate", ["stop", "migrate"], ["stop", "migrate", "migrate", "start"]),
    ("start", ["stop", "migrate", "start"], ["stop", "migrate", "start", "start"]),
])
def test_windows_update_retries_only_the_pending_operations(windows_preview, failed, before_retry, after_retry):
    root, initial, target, request, fields, first, edit_state, read_state = windows_preview
    edit_state(fail=failed)
    status, result = request(fields(first, "update:apply"), ajax=True)
    assert status == 422 and not result["ok"], result.get("message")
    assert git(root, "rev-parse", "HEAD") != initial
    applied = git(root, "rev-parse", "HEAD")
    git(root, "merge-base", "--is-ancestor", target, applied)
    assert read_state()["service"] == ("running" if failed == "stop" else "stopped")
    assert operations(read_state()) == before_retry

    edit_state(fail=None)
    page = finish_job(request, fields(request(), "update:resume"))
    assert "update:resume" not in UpdateForms(page).forms
    assert git(root, "rev-parse", "HEAD") == applied
    assert operations(read_state()) == after_retry
    assert read_state()["service"] == "running"


def test_windows_update_keeps_initially_stopped_service_stopped(windows_preview):
    root, _, target, request, fields, first, edit_state, read_state = windows_preview
    edit_state(service="stopped")

    page = finish_job(request, fields(first, "update:apply"))
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert "update:resume" not in UpdateForms(page).forms
    assert read_state()["service"] == "stopped"
    assert operations(read_state()) == ["migrate"]


def test_windows_update_does_not_continue_after_checkout_changes_during_stop(windows_preview):
    root, _, target, request, fields, first, edit_state, read_state = windows_preview
    edit_state(edit_on_stop=True)
    status, result = request(fields(first, "update:apply"), ajax=True)
    applied = git(root, "rev-parse", "HEAD")
    git(root, "merge-base", "--is-ancestor", target, applied)
    assert status == 422 and not result["ok"], result.get("message")
    assert git(root, "rev-parse", "HEAD") == applied
    assert (root / "identity.txt").read_text(encoding="utf-8") == "alteração concorrente"
    assert operations(read_state()) == ["stop"]
    assert "update:resume" not in UpdateForms(request()).forms
    assert read_state()["service"] == "stopped"


@pytest.mark.parametrize("installed_version", ["2026.11.29.9", "2026.11.29.10"])
def test_web_reports_pending_commits_without_a_newer_version(local_preview, installed_version):
    root, _, _, web, fields, _, _, _ = local_preview
    layout = root / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    layout.write_text(f'LAYOUT_VERSION = 2\nSETUP_VERSION = "{installed_version}"\n', encoding="utf-8")
    git(root, "commit", "-qam", "Instala outra revisão da base")

    page = web()

    assert 'title="Integração do upstream pendente"' in page
    assert "Há commits do upstream pendentes de integração." in page
    assert "Há uma nova versão disponível" not in page
    assert "Versão mais recente disponível" not in page
    assert fields(page, "update:apply")["revision"]


def test_web_update_refresh_detects_a_new_upstream_commit_with_a_recent_cache(local_preview):
    root, _, target, web, fields, _, _, _ = local_preview
    git(root, "merge", "--no-edit", target)
    installed = git(root, "rev-parse", "HEAD")
    upstream = root.parent / "upstream"
    layout = upstream / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    layout.write_text('LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.11.29.10"\n', encoding="utf-8")
    git(upstream, "commit", "-qam", "Publica outra revisão da base")
    latest = git(upstream, "rev-parse", "HEAD")

    assert 'title="Instância atualizada"' in web(check=True)
    assert git(root, "rev-parse", "refs/remotes/upstream/main") == target

    status, reply = web(refresh_upstream=True, ajax=True)

    assert status == 200 and reply["ok"], reply
    assert reply["fragments"] == ["portal-update", "portal-settings-panel"]
    page = reply["markup"]
    assert 'title="Atualização disponível"' in page
    assert "Há uma nova versão disponível, 2026.11.29.10." in page
    assert re.search(r"<dt>Commits pendentes</dt>\s*<dd>1</dd>", page)
    assert fields(page, "update:apply")["revision"]
    assert git(root, "rev-parse", "refs/remotes/upstream/main") == latest
    assert git(root, "rev-parse", "HEAD") == installed
    assert not git(root, "status", "--porcelain")


def test_web_update_reserves_time_for_explicit_fetch_only(local_preview):
    root, *_ = local_preview
    limits = backend(root, """
        set_time_limit(30);
        updateFetch($root, background: true);
        $passive = (int) ini_get('max_execution_time');
        checkUpdate($root, refreshUpstream: true);
        $explicit = (int) ini_get('max_execution_time');
        set_time_limit(600);
        refreshUpdate($root);
        echo json_encode([$passive, $explicit, (int) ini_get('max_execution_time')]);
    """)
    assert limits == [30, 210, 600]


def test_web_update_installs_android_package_and_manifest_together(local_preview):
    root, initial, _, web, fields, _, _, _ = local_preview
    upstream = root.parent / "upstream"
    distribution = Path("android-app/distribution")
    (upstream / distribution).mkdir(parents=True)
    package = b"PK\x03\x04" + bytes(range(256)) * 8192
    manifest = {"version": "2026.11.29.10", "size": len(package)}
    (upstream / distribution / "Onmyoji.apk").write_bytes(package)
    (upstream / distribution / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    layout = upstream / "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    layout.write_text('LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.11.29.10"\n', encoding="utf-8")
    git(upstream, "add", "--", distribution.as_posix())
    git(upstream, "commit", "-qam", "Distribui o APK com a nova versão")

    status, reply = web(refresh_upstream=True, ajax=True)
    assert status == 200 and reply["ok"], reply
    assert git(root, "rev-parse", "refs/remotes/upstream/main") == git(upstream, "rev-parse", "HEAD")
    assert git(root, "rev-parse", "HEAD") == initial
    assert not (root / distribution).exists()

    finish_job(web, fields(reply["markup"], "update:apply"))
    assert (root / distribution / "Onmyoji.apk").read_bytes() == package
    assert json.loads((root / distribution / "manifest.json").read_text(encoding="utf-8")) == manifest
    assert (root / "identity.txt").read_text(encoding="utf-8") == "identidade local"


def test_web_update_refresh_retries_after_a_recent_upstream_failure(local_preview):
    root, _, target, web, _, _, _, _ = local_preview
    git(root, "merge", "--no-edit", target)
    upstream = git(root, "remote", "get-url", "upstream")
    assert 'title="Instância atualizada"' in web(check=True)
    git(root, "remote", "set-url", "upstream", str(root.parent / "upstream-indisponivel"))

    page = web(refresh_upstream=True)

    assert 'title="Consulta indisponível"' in page
    assert "Não foi possível consultar o upstream." in page
    assert "Todos os commits do upstream estão integrados ao Shikigami." not in page
    git(root, "remote", "set-url", "upstream", upstream)
    assert 'title="Consulta indisponível"' in web(check=True)

    page = web(refresh_upstream=True)

    assert 'title="Instância atualizada"' in page
    assert "Todos os commits do upstream estão integrados ao Shikigami." in page
    assert "Não foi possível consultar o upstream." not in page


def test_windows_update_reports_conflicting_paths_before_touching_daemon(windows_preview):
    root, _, _, web, fields, first, _, read_state = windows_preview
    layout = "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    conflict = "observação & revisão.txt"
    (root / layout).write_text('LAYOUT_VERSION = 2\nSETUP_VERSION = "2026.11.29.10"\n', encoding="utf-8")
    (root / conflict).write_text("conteúdo exclusivo da instância\n", encoding="utf-8")
    git(root, "commit", "-qam", "Instala alterações da instância")
    head = git(root, "rev-parse", "HEAD")
    upstream = root.parent / "upstream"
    (upstream / conflict).write_text("conteúdo exclusivo do upstream\n", encoding="utf-8")
    git(upstream, "commit", "-qam", "Publica outra alteração da base")
    web(fields(first, "update:refresh"))

    status, reply = web(fields(web(), "update:apply"), ajax=True)

    assert status == 422 and not reply["ok"]
    message = reply["message"]["text"]
    assert reply["message"]["kind"] == "error"
    assert "O merge foi interrompido." in message
    assert f"“{layout}”" in message
    assert f"“{conflict}”" in message
    assert "conteúdo exclusivo" not in message
    assert "observação &amp; revisão.txt" in web()
    assert git(root, "rev-parse", "HEAD") == head
    assert not git(root, "status", "--porcelain")
    assert not operations(read_state())
    assert read_state()["service"] == "running"


def test_windows_update_leaves_service_running_after_safe_merge_abort(windows_preview):
    root, initial, _, request, fields, first, _, read_state = windows_preview
    hook = root / ".git/hooks/pre-merge-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="ascii", newline="\n")
    hook.chmod(hook.stat().st_mode | 0o111)

    status, result = request(fields(first, "update:apply"), ajax=True)
    assert status == 422 and not result["ok"], result.get("message")
    assert git(root, "rev-parse", "HEAD") == initial
    assert not git(root, "status", "--porcelain")
    assert not operations(read_state())
    assert read_state()["service"] == "running"


def make_local_changes(root: Path) -> None:
    (root / "prepared.txt").write_text("conteúdo no índice\n", encoding="utf-8")
    git(root, "add", "prepared.txt")
    (root / "prepared.txt").write_text("conteúdo no índice\ncomplemento na cópia de trabalho\n", encoding="utf-8")
    (root / "observação & revisão.txt").write_text("observação local\n", encoding="utf-8")
    (root / "novo rascunho.txt").write_text("conteúdo não rastreado\n", encoding="utf-8")
    (root / "configs/arquivo-local.txt").write_text("conteúdo ignorado\n", encoding="utf-8")


def add_shikigami_origin(root: Path) -> Path:
    origin = root.parent / "meu-shikigami.git"
    git(root.parent, "init", "--bare", "-b", "main", str(origin))
    git(root, "remote", "add", "origin", str(origin))
    return origin


def test_gitignore_policy_syncs_on_apply_and_requires_review_before_merge(policy_preview):
    root, initial, target, web, fields, first, _, read_state = policy_preview
    local = root / ".gitignore"
    before = local.read_text(encoding="utf-8")
    assert "update:apply" in UpdateForms(web(check=True)).forms
    assert local.read_text(encoding="utf-8") == before

    status, result = web(fields(first, "update:apply"), ajax=True)

    assert status == 200 and result["ok"], result.get("message")
    assert ".gitignore foram sincronizadas" in result["message"]["text"]
    assert git(root, "rev-parse", "HEAD") == initial
    assert not operations(read_state())
    assert local.read_text(encoding="utf-8") == before + GITIGNORE_BLOCK
    assert UpdateChanges(web()).rows == {".gitignore": ["—", "Modificado"]}
    assert "update:apply" not in UpdateForms(web()).forms

    preserve_changes(web, fields, "commit")
    finish_job(web, fields(web(), "update:apply"))
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert local.read_text(encoding="utf-8") == before + GITIGNORE_BLOCK


def test_gitignore_policy_offers_repair_when_untracked_runtime_blocks_the_review(policy_preview):
    root, _, _, web, fields, _, _, _ = policy_preview
    local = root / ".gitignore"
    legacy = "/configs/\n"
    local.write_text(legacy, encoding="utf-8")
    (root / "state").mkdir(exist_ok=True)
    (root / "state/.gitkeep").touch()
    git(root, "add", "--", ".gitignore", "state/.gitkeep")
    git(root, "commit", "-qm", "Instância antiga sem exclusões de runtime")
    previous = git(root, "rev-parse", "HEAD")
    (root / "state/operacional.json").write_text("{}\n", encoding="utf-8")

    page = web(check=True)
    assert 'data-update-guide-stage="gitignore"' in page
    assert "update:apply" not in UpdateForms(page).forms
    assert local.read_text(encoding="utf-8") == legacy

    status, result = web(fields(page, "update:synchronize-gitignore"), ajax=True)

    assert status == 200 and result["ok"], result.get("message")
    assert git(root, "rev-parse", "HEAD") == previous
    assert not git(root, "stash", "list")
    assert git(root, "ls-files", "--", "state") == "state/.gitkeep"
    assert git(root, "check-ignore", "state/operacional.json", "tmp/fixture-service.json").splitlines() == [
        "state/operacional.json", "tmp/fixture-service.json",
    ]
    assert local.read_text(encoding="utf-8") == legacy + GITIGNORE_BLOCK
    page = web()
    assert "update:synchronize-gitignore" not in UpdateForms(page).forms
    assert "update:preserve-local" in UpdateForms(page).forms
    assert UpdateChanges(page).rows == {".gitignore": ["—", "Modificado"]}


@pytest.mark.parametrize("preservation", ["stash", "commit", "publish"])
def test_gitignore_policy_invalidates_review_before_preserving_changes(policy_preview, preservation):
    root, initial, target, web, fields, _, _, _ = policy_preview
    origin = add_shikigami_origin(root) if preservation == "publish" else None
    local = root / ".gitignore"
    before = local.read_text(encoding="utf-8")
    (root / "ajuste.toml").write_text("enabled = true\n", encoding="utf-8")
    review = fields(web(), "update:preserve-local") | {"preservation": preservation}

    status, result = web(review, ajax=True)

    assert status == 200 and result["ok"], result.get("message")
    assert ".gitignore foram sincronizadas" in result["message"]["text"]
    assert git(root, "rev-parse", "HEAD") == initial
    assert not git(root, "stash", "list")
    assert git(root, "check-ignore", "operacao-do-teste/estado") == "operacao-do-teste/estado"
    assert UpdateChanges(web()).rows == {".gitignore": ["—", "Modificado"], "ajuste.toml": ["—", "Não rastreado"]}
    if origin is not None:
        assert not git(origin, "for-each-ref")

    status, result = web(review, ajax=True)
    assert status == 422 and not result["ok"], result.get("message")
    preserve_changes(web, fields, preservation)
    if preservation == "stash":
        assert local.read_text(encoding="utf-8") == before
        finish_job(web, fields(web(), "update:apply"))
        git(root, "merge-base", "--is-ancestor", target, "HEAD")
        assert not git(root, "stash", "list")
        assert (root / "ajuste.toml").is_file()
    else:
        assert git(root, "show", "HEAD:ajuste.toml") == "enabled = true"
        if origin is not None:
            assert git(origin, "rev-parse", "refs/heads/main") == git(root, "rev-parse", "HEAD")
    assert local.read_text(encoding="utf-8") == before + GITIGNORE_BLOCK


def test_update_wizard_pushes_before_merge_and_returns_to_review_if_new_changes_appear(local_preview):
    root, initial, target, web, fields, _, _, _ = local_preview
    origin = add_shikigami_origin(root)
    make_local_changes(root)
    page = web()
    assert 'data-update-guide-stage="local"' in page
    assert 'name="preservation" value="publish" checked' in page
    assert "update:apply" not in UpdateForms(page).forms

    preserve_changes(web, fields, "publish", commit_message="Aprova a configuração local")
    saved = git(root, "rev-parse", "HEAD")
    assert git(root, "rev-parse", "HEAD^") == initial
    assert git(origin, "rev-parse", "refs/heads/main") == saved
    assert git(root.parent / "upstream", "rev-parse", "HEAD") == target

    merge = fields(web(), "update:apply")
    draft = root / "novo trabalho.txt"
    draft.write_text("edição depois do push", encoding="utf-8")
    status, reply = web(merge, ajax=True)
    assert status in (409, 422) and not reply["ok"], reply.get("message")
    assert "alteraç" in reply["message"]["text"].lower()
    assert git(root, "rev-parse", "HEAD") == saved
    assert draft.read_text(encoding="utf-8") == "edição depois do push"
    assert 'data-update-guide-stage="local"' in web()

    preserve_changes(web, fields, "stash")
    page = web()
    assert 'name="merge_message"' not in page
    status, reply = web(fields(page, "update:apply") | {"merge_message": "Mensagem de um formulário antigo"}, ajax=True)
    assert status == 200 and reply["ok"], reply.get("message")
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert git(root, "show", "-s", "--format=%s", "HEAD") == "Merge de atualização do Onmyōji"
    assert draft.read_text(encoding="utf-8") == "edição depois do push"
    assert git(origin, "rev-parse", "refs/heads/main") == saved
    assert git(root.parent / "upstream", "rev-parse", "HEAD") == target


def test_local_review_shows_changes_and_missing_origin_before_upstream_lookup(local_preview):
    root, _, target, web, fields, _, _, _ = local_preview
    cached_upstream = git(root, "rev-parse", f"{target}^")
    git(root, "update-ref", "refs/remotes/upstream/main", cached_upstream)
    page = web()
    clean_button = LocalReviewButton(page).button
    assert clean_button is not None and "disabled" in clean_button
    assert "Arquivos com alterações locais: 0" in page
    assert "Origem Remoto" in page and "Não configurado" in page
    assert "Origem Branch" in page and "Não configurada" in page

    make_local_changes(root)
    page = web()
    review = LocalReviewButton(page).button
    assert review is not None and "disabled" not in review
    assert "Arquivos com alterações locais: 3" in page
    assert len(UpdateChanges(page).rows) == 3
    assert "update:publish-local" not in UpdateForms(page).forms
    assert git(root, "rev-parse", "refs/remotes/upstream/main") == cached_upstream
    post = fields(page, "update:refresh") | {"action": "update:publish-local"}
    head = git(root, "rev-parse", "HEAD")
    status, result = web(post, ajax=True)
    assert status in (409, 422) and not result["ok"]
    assert git(root, "rev-parse", "HEAD") == head


def test_local_review_publishes_only_the_reviewed_shikigami_branch(local_preview):
    root, initial, target, web, fields, _, _, read_state = local_preview
    origin = add_shikigami_origin(root)
    git(root, "config", "branch.main.remote", "origin")
    git(root, "config", "branch.main.merge", "refs/heads/publicacao/shikigami")
    git(root, "config", "branch.main.pushRemote", "upstream")
    git(root, "config", "remote.pushDefault", "upstream")
    git(root, "config", "remote.origin.push", "refs/heads/main:refs/heads/errada")
    git(root, "config", "push.followTags", "true")
    git(root, "tag", "-am", "Somente local", "somente-local")
    make_local_changes(root)

    page = web()
    assert 'data-update-guide-stage="local"' in page and 'id="update-local-changes-review"' in page
    assert "meu-shikigami" in page and "publicacao/shikigami" in page
    assert origin.as_posix() not in page and str(origin) not in page
    post = fields(page, "update:publish-local") | {"commit_message": "Publica a revisão do Shikigami"}
    status, result = web(post, ajax=True)
    assert status == 200 and result["ok"] and "portal-settings-panel" in result["fragments"], result.get("message")
    assert "Arquivos com alterações locais: 0" in result["markup"]
    commit = git(root, "rev-parse", "HEAD")
    assert git(root, "rev-parse", "HEAD^") == initial
    assert git(root, "show", "-s", "--format=%s", commit) == "Publica a revisão do Shikigami"
    assert git(root, "show", f"{commit}:prepared.txt") == "conteúdo no índice\ncomplemento na cópia de trabalho"
    assert git(root, "show", f"{commit}:novo rascunho.txt") == "conteúdo não rastreado"
    assert not git(root, "ls-files", "--", "configs/arquivo-local.txt")
    assert git(origin, "for-each-ref", "--format=%(refname) %(objectname)") == f"refs/heads/publicacao/shikigami {commit}"
    assert git(root.parent / "upstream", "rev-parse", "HEAD") == target
    assert not operations(read_state())


def test_local_publication_rejects_changed_contents_and_origin_pointing_at_upstream(local_preview):
    root, initial, target, web, fields, _, _, _ = local_preview
    origin = add_shikigami_origin(root)
    make_local_changes(root)
    post = fields(web(), "update:publish-local")
    changed = root / "novo rascunho.txt"
    changed.write_text("revisão concorrente com o mesmo status no Git", encoding="utf-8")
    status, result = web(post, ajax=True)
    assert status in (409, 422) and not result["ok"]
    assert git(root, "rev-parse", "HEAD") == initial

    post = fields(web(), "update:publish-local")
    git(root, "remote", "set-url", "--push", "origin", str(root.parent / "upstream"))
    status, result = web(post, ajax=True)
    assert status in (409, 422) and not result["ok"]
    assert "update:publish-local" not in UpdateForms(web()).forms
    assert git(root, "rev-parse", "HEAD") == initial
    assert git(root.parent / "upstream", "rev-parse", "HEAD") == target
    assert not git(origin, "for-each-ref")
    assert changed.read_text(encoding="utf-8") == "revisão concorrente com o mesmo status no Git"


def test_retries_failed_local_push_without_creating_a_second_commit(local_preview):
    root, initial, target, web, fields, _, _, _ = local_preview
    origin = add_shikigami_origin(root)
    reject = origin / "hooks/pre-receive"
    reject.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
    reject.chmod(0o755)
    make_local_changes(root)

    status, result = web(fields(web(), "update:publish-local"), ajax=True)
    assert status in (409, 422) and not result["ok"]
    assert result["message"]["kind"] == "error"
    assert "O commit foi salvo localmente" in result["message"]["text"], result["message"]
    commit = git(root, "rev-parse", "HEAD")
    assert git(root, "rev-parse", "HEAD^") == initial
    assert not git(origin, "for-each-ref")
    page = web()
    assert "disabled" in LocalReviewButton(page).button
    retry = fields(page, "update:retry-push")

    upstream = root.parent / "upstream"
    git(root, "remote", "set-url", "origin", str(upstream))
    status, result = web(retry, ajax=True)
    assert status in (409, 422) and not result["ok"]
    assert git(upstream, "rev-parse", "HEAD") == target
    assert git(root, "rev-parse", "HEAD") == commit
    git(root, "remote", "set-url", "origin", str(origin))

    reject.unlink()
    next_draft = root / "novo trabalho.txt"
    next_draft.write_text("Outra alteração após o commit", encoding="utf-8")
    status, result = web(retry, ajax=True)
    assert status == 200 and result["ok"], result.get("message")
    assert git(root, "rev-parse", "HEAD") == git(origin, "rev-parse", "refs/heads/main") == commit
    assert next_draft.read_text(encoding="utf-8") == "Outra alteração após o commit"
    assert git(root, "status", "--porcelain", "-z") == "?? novo trabalho.txt\0"
    forms = UpdateForms(web()).forms
    assert "update:retry-push" not in forms
    assert "update:publish-local" in forms


@pytest.mark.parametrize("publish", [False, True], ids=["local-commit", "instance-origin"])
def test_local_review_accepts_instance_configs_already_committed_and_new(local_preview, publish):
    root, _, target, web, fields, _, _, _ = local_preview
    origin = add_shikigami_origin(root) if publish else None
    historical = "configs/daemon/service.json"
    catalog = "configs/daemon/services/cloudflare-management/catalog.json"
    new_config = "configs/shikigami/skills.toml"
    ignored = "configs/web-ui/admin-auth.json"
    (root / ".gitignore").write_text("/configs/web-ui/\n/state/\n/tmp/\n", encoding="utf-8")
    (root / ".gitattributes").write_text(f"{new_config} merge=shikigami-upstream\n", encoding="utf-8")
    for relative, contents in ((historical, '{"service":"fixture"}'), (catalog, '{"revision":0}')):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
    git(root, "add", ".gitignore", ".gitattributes", historical, catalog, "configs/onmyoji-system.toml")
    git(root, "commit", "-qm", "Configuração histórica da instância")
    before = git(root, "rev-parse", "HEAD")
    if origin is not None:
        git(origin, "fetch", str(root), "refs/heads/main:refs/heads/main")
        git(root, "update-ref", "refs/remotes/upstream/main", f"{target}^")

    (root / catalog).write_text('{"revision":1}', encoding="utf-8")
    (root / new_config).parent.mkdir(parents=True)
    (root / new_config).write_text("enabled = true\n", encoding="utf-8")
    page = web(check=not publish)
    assert set(UpdateChanges(page).rows) == {catalog, new_config}
    if publish:
        assert 'data-update-guide-stage="current"' in page
        payload = fields(page, "update:publish-local")
    else:
        payload = fields(page, "update:preserve-local") | {"preservation": "commit"}

    status, result = web(payload, ajax=True)
    assert status == 200 and result["ok"], result.get("message")
    commit = git(root, "rev-parse", "HEAD")
    assert git(root, "rev-parse", "HEAD^") == before
    assert git(root, "show", f"{commit}:{catalog}") == '{"revision":1}'
    assert git(root, "show", f"{commit}:{historical}") == '{"service":"fixture"}'
    assert git(root, "show", f"{commit}:{new_config}") == "enabled = true"
    assert (root / ignored).is_file()
    assert not git(root, "ls-files", "--", ignored)
    assert git(root.parent / "upstream", "rev-parse", "HEAD") == target
    if origin is not None:
        assert git(origin, "rev-parse", "refs/heads/main") == commit


def test_local_publication_blocks_private_paths_outside_configs(local_preview):
    root, initial, _, web, fields, _, _, _ = local_preview
    origin = add_shikigami_origin(root)
    protected = "auth.json"
    (root / protected).write_text("{}", encoding="utf-8")
    git(root, "add", "--", protected)
    page = web()
    assert "Arquivos com alterações locais: 1" in page
    assert "update:publish-local" not in UpdateForms(page).forms

    post = fields(page, "update:refresh") | {"action": "update:publish-local"}
    status, result = web(post, ajax=True)
    assert status in (409, 422) and not result["ok"]
    assert git(root, "rev-parse", "HEAD") == initial
    assert git(root, "diff", "--cached", "--name-only") == protected
    assert not git(origin, "for-each-ref")


@pytest.mark.parametrize("preview_fixture", ["local_preview", "windows_preview"])
def test_web_update_lists_and_restores_local_work_without_changing_remotes(request, preview_fixture):
    root, initial, target, web, fields, _, _, read_state = request.getfixturevalue(preview_fixture)
    (root / "rascunho anterior.txt").write_text("outra cópia de segurança\n", encoding="utf-8")
    git(root, "stash", "push", "--include-untracked", "-m", "Trabalho guardado em outra ocasião")
    existing_stash = git(root, "rev-parse", "refs/stash")
    make_local_changes(root)

    origin = root.parent / "origin.git"
    git(root.parent, "init", "--bare", "-b", "main", str(origin))
    git(origin, "fetch", str(root), "refs/heads/main:refs/heads/main")
    git(root, "remote", "add", "origin", str(origin))
    before = git(root, "status", "--porcelain=v1", "-z")

    page = web(check=True)
    assert 'data-update-guide-stage="local"' in page and "data-update-local-changes" in page
    assert "observação &amp; revisão.txt" in page
    assert UpdateChanges(page).rows == {
        "prepared.txt": ["Modificado", "Modificado"],
        "observação & revisão.txt": ["—", "Modificado"],
        "novo rascunho.txt": ["—", "Não rastreado"],
    }
    preserve = fields(page, "update:preserve-local")
    status, reply = web(preserve, ajax=True)
    assert status in (409, 422) and not reply["ok"]
    assert git(root, "rev-parse", "HEAD") == initial
    assert git(root, "status", "--porcelain=v1", "-z") == before
    assert git(root, "stash", "list", "--format=%H") == existing_stash
    assert not operations(read_state())

    preserve_changes(web, fields, "stash")
    assert not git(root, "status", "--porcelain")
    status, reply = web(fields(web(), "update:apply"), ajax=True)
    assert status == 200 and reply["ok"] and "portal-update" in reply["fragments"]
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert git(root, "status", "--porcelain=v1", "-z") == before
    assert git(root, "show", ":prepared.txt") == "conteúdo no índice"
    assert (root / "prepared.txt").read_text(encoding="utf-8") == "conteúdo no índice\ncomplemento na cópia de trabalho\n"
    assert (root / "observação & revisão.txt").read_text(encoding="utf-8") == "observação local\n"
    assert (root / "novo rascunho.txt").read_text(encoding="utf-8") == "conteúdo não rastreado\n"
    assert (root / "configs/arquivo-local.txt").read_text(encoding="utf-8") == "conteúdo ignorado\n"
    assert existing_stash in git(root, "stash", "list", "--format=%H").splitlines()
    assert git(root, "show", f"{existing_stash}^3:rascunho anterior.txt") == "outra cópia de segurança"
    assert git(origin, "rev-parse", "refs/heads/main") == initial
    assert git(root.parent / "upstream", "rev-parse", "HEAD") == target
    assert operations(read_state()) == (["stop", "migrate", "start"] if preview_fixture == "windows_preview" else [])


def test_web_update_skips_preservation_for_toml_line_endings(local_preview):
    """Uma cópia regravada em LF mantém a etapa de integração disponível."""
    root, _, target, web, fields, _, _, _ = local_preview
    git(root, "config", "core.autocrlf", "true")
    settings = root / "service.local.toml"
    settings.write_bytes(b"enabled = true\r\n")
    git(root, "add", "--", settings.name)
    git(root, "commit", "-qm", "Configuração da instância")
    local = git(root, "rev-parse", "HEAD")
    settings.write_bytes(b"enabled = true\n")
    raw_status = git(root, "--no-optional-locks", "status", "--porcelain=v2", "--", settings.name)
    assert raw_status.startswith("1 .M N... ")

    page = web(check=True)

    assert 'data-update-guide-stage="merge"' in page
    assert UpdateChanges(page).rows == {}
    assert "update:preserve-local" not in UpdateForms(page).forms
    status, result = web(fields(page, "update:apply"), ajax=True)
    assert status == 200 and result["ok"], result.get("message")
    assert git(root, "rev-parse", "HEAD^1") == local
    assert git(root, "rev-parse", "HEAD^2") == target
    assert git(root, "--no-optional-locks", "status", "--short") == ""
    assert git(root, "stash", "list") == ""
    assert settings.read_bytes() == b"enabled = true\n"


@pytest.mark.parametrize(("message", "commit_subject"), [
    ("Preserva o trabalho da instância", "Preserva o trabalho da instância"),
    ("", "Configurações do Shikigami"),
])
def test_web_update_makes_local_commit_with_no_origin(local_preview, message, commit_subject):
    root, initial, target, web, fields, _, _, _ = local_preview
    make_local_changes(root)
    assert git(root, "remote") == "upstream"
    preserve_changes(web, fields, "commit", commit_message=message)
    local_commit = git(root, "rev-parse", "HEAD")
    status, reply = web(fields(web(), "update:apply"), ajax=True)
    assert status == 200 and reply["ok"]
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert git(root, "rev-parse", "HEAD^1") == local_commit
    assert git(root, "rev-parse", f"{local_commit}^") == initial
    assert git(root, "show", "-s", "--format=%s", local_commit) == commit_subject
    assert git(root, "show", f"{local_commit}:prepared.txt") == "conteúdo no índice\ncomplemento na cópia de trabalho"
    assert git(root, "show", f"{local_commit}:observação & revisão.txt") == "observação local"
    assert git(root, "show", f"{local_commit}:novo rascunho.txt") == "conteúdo não rastreado"
    assert not git(root, "ls-files", "--", "configs/arquivo-local.txt")
    assert not git(root, "status", "--porcelain")
    assert not git(root, "stash", "list")
    assert git(root.parent / "upstream", "rev-parse", "HEAD") == target


def test_web_update_rejects_review_if_content_changes_without_new_git_status(local_preview):
    root, initial, _, web, fields, _, _, _ = local_preview
    make_local_changes(root)
    preserve = fields(web(check=True), "update:preserve-local")
    before = git(root, "status", "--porcelain=v1", "-z")
    (root / "novo rascunho.txt").write_text("revisão concorrente fora do Git\n", encoding="utf-8")
    assert git(root, "status", "--porcelain=v1", "-z") == before

    status, reply = web(preserve | {"preservation": "stash"}, ajax=True)

    assert status in (409, 422) and not reply["ok"]
    assert reply["message"]["kind"] == "error"
    assert git(root, "rev-parse", "HEAD") == initial
    assert git(root, "status", "--porcelain=v1", "-z") == before
    assert (root / "novo rascunho.txt").read_text(encoding="utf-8") == "revisão concorrente fora do Git\n"
    assert not git(root, "stash", "list")


@pytest.mark.skipif(os.name != "nt", reason="O lock do Codex usa bloqueio de byte no Windows.")
@pytest.mark.parametrize("ignored", [False, True], ids=["legacy-ignore", "already-ignored"])
def test_web_update_preserves_the_live_codex_lock_and_sandbox_logs(local_preview, ignored):
    import msvcrt

    root, _, target, web, fields, _, _, _ = local_preview
    if ignored:
        with (root / ".gitignore").open("a", encoding="utf-8") as handle:
            handle.write("/.sandbox/\n/.sqlite-maintenance.lock\n")
        git(root, "commit", "-qam", "Ignora arquivos do runtime")
    lock = root / ".sqlite-maintenance.lock"
    log = root / ".sandbox/sandbox.log"
    log.parent.mkdir()
    log.write_text("atividade do Codex\n", encoding="utf-8")
    draft = root / "rascunho.txt"
    draft.write_text("alteração a preservar\n", encoding="utf-8")

    with lock.open("w+b") as handle:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            page = web(check=True)
            assert UpdateChanges(page).rows == {"rascunho.txt": ["—", "Não rastreado"]}
            preserve_changes(web, fields, "stash")
            status, reply = web(fields(web(), "update:apply"), ajax=True)
            assert status == 200 and reply["ok"], reply
            assert lock.is_file() and os.path.samestat(lock.stat(), os.fstat(handle.fileno()))
        finally:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert log.read_text(encoding="utf-8") == "atividade do Codex\n"
    assert draft.read_text(encoding="utf-8") == "alteração a preservar\n"
    assert not git(root, "ls-files", "--", ".sqlite-maintenance.lock", ".sandbox")
    assert not git(root, "stash", "list")


@pytest.mark.parametrize("preservation", ["stash", "commit"])
def test_web_update_preserves_settings_without_capturing_legacy_sessions_and_keys(local_preview, preservation):
    root, _, _, web, fields, _, _, _ = local_preview
    (root / ".gitignore").write_text("/configs/onmyoji-system.toml\n/configs/web-ui/\n/state/\n/tmp/\n", encoding="utf-8")
    git(root, "commit", "-qam", "Configurações da instância passíveis de versionamento")
    runtime_files = [
        "archived_sessions/rollout.jsonl", "configs/daemon/services/gateway/tls/ca-key.pem",
        "configs/daemon/services/mini-apps/tls/ca-key.pem", "configs/daemon/services/callbacks/tls/gateway-key.pem",
        "state_5.sqlite", "logs_1.sqlite-wal", "installation_id", "models_cache.json", "version.json",
        "rules/default.rules", "packages/cache.json", ".sandbox_migration", "session_index.jsonl.lock",
    ]
    for name in runtime_files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("estado privado de teste\n", encoding="utf-8")
    settings = "configs/configuracao.toml"
    (root / settings).write_text("enabled = true\n", encoding="utf-8")

    page = web(check=True)
    assert UpdateChanges(page).rows == {settings: ["—", "Não rastreado"]}
    preserve_changes(web, fields, preservation)

    if preservation == "stash":
        assert not git(root, "ls-tree", "-r", "refs/stash^3", "--", *runtime_files)
        assert git(root, "show", f"refs/stash^3:{settings}") == "enabled = true"
    else:
        assert not git(root, "ls-files", "--", *runtime_files)
        assert git(root, "show", f"HEAD:{settings}") == "enabled = true"
    assert all((root / path).is_file() for path in runtime_files)


@pytest.mark.skipif(os.name != "nt", reason="O Windows impede a leitura do byte bloqueado por outro processo.")
def test_web_update_checks_upstream_even_with_an_unreadable_local_file(local_preview):
    import msvcrt

    root, initial, target, web, fields, first, _, _ = local_preview
    git(root, "update-ref", "refs/remotes/upstream/main", git(root, "rev-parse", f"{target}^"))
    (root / "tmp/web-ui/update/check.json").unlink()

    with (root / "arquivo-local.txt").open("w+b") as handle:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            page = web(check=True)
            assert 'updates-link--available' in page
            assert "2026.11.29.9" in page
            assert "Não foi possível ler o arquivo local arquivo-local.txt." in page
            assert "update:apply" not in UpdateForms(page).forms
            assert git(root, "rev-parse", "refs/remotes/upstream/main") == target

            status, reply = web(fields(first, "update:refresh"), ajax=True)
            assert status == 200 and reply["ok"], reply
            assert reply["message"]["text"] == "Consulta ao upstream concluída."
        finally:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    assert git(root, "rev-parse", "HEAD") == initial


def test_web_update_blocks_overwriting_an_untracked_runtime_file(local_preview):
    root, initial, _, web, fields, first, _, _ = local_preview
    lock_name = ".sqlite-maintenance.lock"
    (root / lock_name).write_bytes(b"runtime state")
    upstream = root.parent / "upstream"
    (upstream / lock_name).write_bytes(b"incoming file")
    layout = "onmyoji-daemon/src/onmyoji_daemon/state_layout.py"
    (upstream / layout).write_text(git(root, "show", f"HEAD:{layout}") + "\n", encoding="utf-8")
    git(upstream, "add", lock_name, layout)
    git(upstream, "commit", "-qm", "Arquivos no upstream")

    page = web(fields(first, "update:refresh"))
    assert 'updates-link--available' in page
    assert 'class="kpi-increase"' not in page
    status, reply = web(fields(page, "update:apply"), ajax=True)

    assert status in (409, 422) and not reply["ok"]
    assert "A atualização substituiria um arquivo local em .sqlite-maintenance.lock." in reply["message"]["text"]
    assert git(root, "rev-parse", "HEAD") == initial
    assert (root / lock_name).read_bytes() == b"runtime state"


@pytest.mark.parametrize("path", [".sandbox/arquivo-versionado.txt", "archived_sessions/rollout-versionado.jsonl"])
def test_web_update_keeps_staged_removal_of_a_tracked_runtime_path_in_review(local_preview, path):
    root, _, _, web, fields, _, _, _ = local_preview
    (root / path).parent.mkdir()
    (root / path).write_text("arquivo versionado\n", encoding="utf-8")
    git(root, "add", path)
    git(root, "commit", "-qm", "Arquivo deliberadamente versionado")
    git(root, "rm", path)

    page = web(check=True)

    assert UpdateChanges(page).rows == {path: ["Excluído", "—"]}
    assert fields(page, "update:preserve-local")["revision"]
    preserve_changes(web, fields, "commit")
    assert not git(root, "ls-tree", "HEAD", "--", path)


@pytest.mark.parametrize("preview_fixture", ["local_preview", "windows_preview"])
def test_web_update_keeps_stash_available_if_apply_conflicts(request, preview_fixture):
    root, _, _, web, fields, first, _, read_state = request.getfixturevalue(preview_fixture)
    upstream = root.parent / "upstream"
    (upstream / "prepared.txt").write_text("mudança conflitante no upstream\n", encoding="utf-8")
    git(upstream, "commit", "-qam", "Atualiza o arquivo da cópia de trabalho")
    target = git(upstream, "rev-parse", "HEAD")
    make_local_changes(root)
    web(fields(first, "update:refresh"))
    preserve_changes(web, fields, "stash")
    status, reply = web(fields(web(), "update:apply"), ajax=True)

    assert status in (409, 422) and not reply["ok"]
    assert reply["message"]["kind"] == "error"
    assert "As alterações locais continuam guardadas." in reply["message"]["text"]
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert not git(root, "status", "--porcelain")
    assert (root / "prepared.txt").read_text(encoding="utf-8") == "mudança conflitante no upstream\n"
    if preview_fixture == "windows_preview":
        assert operations(read_state()) == ["stop", "migrate", "start"]
        assert read_state()["settings_at_start"] == [{"prepared": "mudança conflitante no upstream\n", "draft": False}]
    backup = git(root, "stash", "list", "--format=%H")
    assert len(backup.splitlines()) == 1
    assert git(root, "show", f"{backup}^2:prepared.txt") == "conteúdo no índice"
    assert git(root, "show", f"{backup}:prepared.txt") == "conteúdo no índice\ncomplemento na cópia de trabalho"
    assert git(root, "show", f"{backup}^3:novo rascunho.txt") == "conteúdo não rastreado"

    recovery = UpdateForms(web(check=True)).forms
    assert "update:apply" not in recovery
    assert {"update:restore-local", "update:keep-backup"} <= recovery.keys()
    status, retry = web(recovery["update:restore-local"], ajax=True)
    assert status in (409, 422) and not retry["ok"]
    assert git(root, "stash", "list", "--format=%H") == backup
    assert not git(root, "status", "--porcelain")

    keep = fields(web(check=True), "update:keep-backup")
    status, retained = web(keep, ajax=True)
    assert status == 200 and retained["ok"]
    assert git(root, "for-each-ref", "--format=%(objectname)", "refs/onmyoji/update-backups/") == backup
    assert "update:keep-backup" not in UpdateForms(web(check=True)).forms


def test_web_update_restores_stash_after_windows_migration_resumes(windows_preview):
    root, _, target, web, fields, _, edit_state, read_state = windows_preview
    make_local_changes(root)
    before = git(root, "status", "--porcelain=v1", "-z")
    edit_state(fail="migrate")

    preserve_changes(web, fields, "stash")
    status, interrupted = web(fields(web(), "update:apply"), ajax=True)
    assert status in (409, 422) and not interrupted["ok"]
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    assert not git(root, "status", "--porcelain")
    assert git(root, "stash", "list")
    assert operations(read_state()) == ["stop", "migrate"]
    recovery = UpdateForms(web(check=True)).forms
    assert "update:resume" in recovery and "update:restore-local" not in recovery

    edit_state(fail=None)
    status, completed = web(recovery["update:resume"], ajax=True)
    assert status == 200 and completed["ok"], completed.get("message")
    assert operations(read_state()) == ["stop", "migrate", "migrate", "start"]
    assert read_state()["settings_at_start"] == [{
        "prepared": "conteúdo no índice\ncomplemento na cópia de trabalho\n", "draft": True,
    }]
    assert git(root, "status", "--porcelain=v1", "-z") == before
    assert not git(root, "stash", "list")
    assert "update:resume" not in UpdateForms(web(check=True)).forms


@pytest.mark.parametrize("interrupted_restore", [False, True], ids=["already-restored", "apply-not-started"])
def test_web_update_retries_start_only_with_the_restored_worktree(windows_preview, interrupted_restore):
    root, _, target, web, fields, _, edit_state, read_state = windows_preview
    make_local_changes(root)
    restored = (root / "prepared.txt").read_text(encoding="utf-8")
    before = git(root, "status", "--porcelain=v1", "-z")
    edit_state(fail="start")

    preserve_changes(web, fields, "stash")
    status, interrupted = web(fields(web(), "update:apply"), ajax=True)
    assert status == 422 and interrupted["message"]["kind"] == "error"
    assert operations(read_state()) == ["stop", "migrate", "start"]
    assert read_state()["settings_at_start"] == [{"prepared": restored, "draft": True}]
    assert git(root, "status", "--porcelain=v1", "-z") == before
    assert git(root, "stash", "list")
    git(root, "merge-base", "--is-ancestor", target, "HEAD")
    resume = fields(web(check=True), "update:resume")

    edit_state(fail=None)
    (root / "prepared.txt").write_text("mudança concorrente com os mesmos estados no Git\n", encoding="utf-8")
    assert git(root, "status", "--porcelain=v1", "-z") == before
    assert "update:resume" not in UpdateForms(web(check=True)).forms
    _, blocked = web(resume, ajax=True)
    assert not blocked["ok"]
    assert operations(read_state()) == ["stop", "migrate", "start"]

    if interrupted_restore:
        git(root, "reset", "--hard", "HEAD")
        (root / "novo rascunho.txt").unlink()
        assert not git(root, "status", "--porcelain")
        journal = root / "state/web-ui/local-preservation.json"
        state = json.loads(journal.read_text(encoding="utf-8"))
        journal.write_text(json.dumps(state | {"phase": "restoring"}), encoding="utf-8")
    else:
        (root / "prepared.txt").write_text(restored, encoding="utf-8")
    status, completed = web(fields(web(check=True), "update:resume"), ajax=True)
    assert status == 200 and completed["ok"]
    assert operations(read_state()) == ["stop", "migrate", "start", "start"]
    assert read_state()["settings_at_start"] == [{"prepared": restored, "draft": True}] * 2
    assert git(root, "status", "--porcelain=v1", "-z") == before
    assert not git(root, "stash", "list")
    assert "update:resume" not in UpdateForms(web(check=True)).forms
