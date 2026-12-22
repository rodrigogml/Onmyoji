"""Exercita a listagem e o diagnóstico com o agendador ativo e parado."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import sys
import sysconfig
import threading
import venv

import pytest

from onmyoji_daemon.agent_notification.contract import uuid7
from onmyoji_daemon.mcp.email.scheduling import reconcile_email_schedules
from onmyoji_daemon.rpc import RpcServer
from onmyoji_daemon.state_layout import daemon_runtime_path
from onmyoji_daemon.task_scheduler.repository import TaskRepository
from onmyoji_daemon.task_scheduler.web import inspect_schedules
from onmyoji_daemon.tasks import GENERATED_SCHEDULES
from tests.test_web_conversations_http import panel
from tests.web_admin_http import create_admin, csrf_from, new_browser, open_panel, sign_in
from tests.web_chromium import run_browser_check


SOURCE = Path(__file__).resolve().parents[1]
CHECK = "onmyoji-email-suporte"
ANCHOR = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
SCHEDULE_DB = "state/daemon/services/task-scheduler/scheduler.sqlite3"


def _save_email_schedule(root):
    reconcile_email_schedules(root, {}, {"accounts": {"suporte": {"monitoring": {
        "enabled": True, "interval": "15M", "activated_at": ANCHOR.isoformat(),
    }}}})


def _isolated_runtime(root):
    environment = root / "venv"
    venv.EnvBuilder(system_site_packages=True).create(environment)
    paths = dict.fromkeys(str(Path(find_spec(name).origin).parent.parent) for name in ("croniter", "jsonschema"))
    site = Path(sysconfig.get_path("purelib", vars={"base": str(environment), "platbase": str(environment)}))
    (site / "test-dependencies.pth").write_text("\n".join(paths), encoding="utf-8")
    return environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def test_offline_catalog_lists_saved_email_and_invalid_items_without_initializing_history(tmp_path):
    assert inspect_schedules(tmp_path)["items"] == []
    _save_email_schedule(tmp_path)
    directory = tmp_path / "configs/daemon/services/task-scheduler/schedules"
    directory.mkdir(parents=True, exist_ok=True)
    for number in range(20):
        (directory / f"broken-{number:02d}.toml").write_text("[broken", encoding="utf-8")

    first = inspect_schedules(tmp_path)
    assert first["total"] == 21 and len(first["items"]) == 20
    assert all(item["status"] == "invalid" for item in first["items"])
    second = inspect_schedules(tmp_path, offset=20, schedule_id=CHECK)
    assert second["items"][0]["origin"] == "email"
    assert second["selected"]["time"]["every_seconds"] == 900
    assert second["selected"]["next_run_at"] is None
    assert second["selected"]["runs"] == second["selected"]["email_events"] == []
    assert inspect_schedules(tmp_path, schedule_id="unknown")["selection_missing"]
    assert not (tmp_path / SCHEDULE_DB).exists()
    assert not (tmp_path / "state/mcp/email-monitor.sqlite3").exists()


def test_schedule_panel_loads_email_runs_from_runtime_and_saved_history(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível")
    root, workspace = tmp_path / "instance", tmp_path / "workspace"
    workspace.mkdir()
    shutil.copytree(SOURCE / "webui", root / "webui")
    shutil.copytree(SOURCE / "onmyoji-daemon/src", root / "onmyoji-daemon/src", ignore=shutil.ignore_patterns("__pycache__"))
    create_admin(php, root)
    python = _isolated_runtime(root)
    (root / "configs/onmyoji-system.toml").write_text(
        f'schema_version = 2\n[python]\nmode = "global"\nexecutable = {json.dumps(str(python))}\n'
        f'[codex]\nproject_directory = {json.dumps(str(workspace))}\n', encoding="utf-8")
    _save_email_schedule(root)
    now = ANCHOR + timedelta(minutes=15)
    path = root / SCHEDULE_DB
    repository = TaskRepository(path, workspace, clock=lambda: now,
                                schedules_dir=root / "configs/daemon/services/task-scheduler/schedules",
                                generated_dir=root / GENERATED_SCHEDULES)
    repository.reconcile()
    repository.materialize()
    run = repository.claim()
    assert repository.begin(run["id"])
    now += timedelta(seconds=4)
    repository.finish(run["id"], "completed", {"ok": True, "result": {
        "new": 2, "processed": 2, "baseline": 0, "counts": {"accepted": 5, "filtered": 3},
        "body": "mensagem privada de teste",
    }})
    event = uuid7()
    monitor_path = root / "state/mcp/email-monitor.sqlite3"
    monitor_path.parent.mkdir()
    with closing(sqlite3.connect(monitor_path)) as db, db:
        db.execute("CREATE TABLE messages(account,event_id,state,last_error,submission_mode,updated_at)")
        db.execute("INSERT INTO messages VALUES ('suporte',?,'accepted',NULL,'rpc',1)", (event,))

    state, enabled, failure = "running", True, None
    email_ingress = False
    calls = []

    def handle(method, params):
        nonlocal state, enabled, email_ingress
        calls.append(method)
        if method == "status":
            assert params == {"service": "task-scheduler"}
            return {"state": state, "enabled": enabled, "last_error": failure}
        if method in {"start", "stop", "restart", "enable", "disable"}:
            assert params == {"service": "task-scheduler"}
            if method in {"start", "restart"}:
                state = "running"
            if method in {"stop", "disable"}:
                state = "stopped"
            if method in {"enable", "disable"}:
                enabled = method == "enable"
            return {"state": state, "enabled": enabled}
        if method == "task.status":
            return {"active": 0, "max_parallel_actions": 4, "last_error": None}
        if method == "notification.status":
            return {"enabled": False, "email_monitor_enabled": email_ingress}
        if method == "notification.configure":
            assert set(params) == {"email_monitor_enabled"}
            email_ingress = params["email_monitor_enabled"]
            return {"enabled": False, "email_monitor_enabled": email_ingress}
        if method == "notification.monitor-status":
            assert params == {"account": "suporte", "event_id": event}
            return {"accepted": True, "execution": "completed", "delivery": "suppressed", "answer": "resultado privado de teste"}
        assert state == "running"
        if method == "task.list":
            return repository.list(**params)
        if method == "task.get":
            return repository.get(params["id"])
        if method == "task.check-now":
            assert params == {"id": CHECK}
            return repository.request_email_check(params["id"])
        assert method == "task.history"
        return repository.history(params.get("id"), params.get("offset", 0), params.get("limit", 20))

    runtime = daemon_runtime_path(root)
    runtime.mkdir(parents=True)
    token = secrets.token_urlsafe(32)
    rpc = RpcServer("127.0.0.1", 0, token, handle)
    (runtime / "endpoint.json").write_text(json.dumps({"host": rpc.host, "port": rpc.port, "token": token}), encoding="utf-8")
    stop = threading.Event()
    worker = threading.Thread(target=rpc.serve_forever, args=(stop,), daemon=True)
    worker.start()
    try:
        browser, cookies = new_browser()
        with panel(php, root, monkeypatch) as (url, process):
            account_page = sign_in(browser, url, server=process)
            status, _, markup = open_panel(browser, url, "/?section=agendamentos", headers={"Accept": "application/json"})
            assert status == 200 and "A cada 15 min" in json.loads(markup)["markup"]
            service = "/?section=agendamentos&schedules_tab=service"
            csrf = csrf_from(account_page)
            assert open_panel(browser, url, service, {"csrf": "errado", "revision": "scheduler", "action": "scheduler:stop"})[0] == 403
            assert "stop" not in calls
            run_browser_check(root, url, cookies, r"""
                await command('Emulation.setDeviceMetricsOverride', {width: 360, height: 780, deviceScaleFactor: 1, mobile: false});
                await command('Emulation.setTimezoneOverride', {timezoneId: 'America/Sao_Paulo'});
                await command('Page.navigate', {url: base + '/?section=agendamentos'});
                await waitFor(`document.readyState === 'complete' && document.querySelector('#schedules tbody')?.textContent.includes('A cada 15 min')`, 'A checagem do MCP deve aparecer.');
                await waitFor(`document.querySelector('#schedules time')?.textContent.includes('09:30:00')`, 'A próxima execução deve aparecer no horário local.');
                const tabLayout = (...ids) => `(() => {
                    const navigation = document.querySelector('.scheduler-tabs');
                    const content = document.querySelector('.scheduler-tab-content');
                    const active = navigation.querySelector('[aria-current="page"]');
                    if (!active || content?.getAttribute('aria-labelledby') !== active.id) return false;
                    const tabs = navigation.getBoundingClientRect();
                    const body = content.getBoundingClientRect();
                    return Math.abs(tabs.left - body.left) < 2 && Math.abs(tabs.right - body.right) < 2 &&
                        body.top >= tabs.bottom - 2 && ${JSON.stringify(ids)}.every(id => {
                            const panel = document.getElementById(id);
                            if (!content.contains(panel)) return false;
                            const rect = panel.getBoundingClientRect();
                            return rect.top >= tabs.bottom && rect.left >= body.left && rect.right <= body.right;
                        });
                })()`;
                const cardsFit = region => `Array.from(document.querySelectorAll('${region} .schedule-table-frame')).every(frame =>
                    getComputedStyle(frame.querySelector('tbody tr')).display === 'block' && frame.scrollWidth <= frame.clientWidth &&
                    getComputedStyle(frame.querySelector('.schedule-cell-label')).display !== 'none')`;
                const panelsHaveInsets = (...ids) => `(() => ${JSON.stringify(ids)}.every(id => {
                    const panel = document.getElementById(id);
                    const bounds = panel.getBoundingClientRect();
                    const heading = panel.querySelector('.panel-header');
                    const inset = parseFloat(getComputedStyle(heading).paddingInlineStart);
                    const content = [...panel.children].filter(child => child !== heading);
                    return content.every(child => {
                        const rect = child.getBoundingClientRect();
                        return rect.left - bounds.left >= inset && bounds.right - rect.right >= inset;
                    }) && bounds.bottom - content.at(-1).getBoundingClientRect().bottom >= 16;
                }))()`;
                if (!await evaluate(cardsFit('#schedules'))) {
                    const layout = await evaluate(`(() => {
                        const frame = document.querySelector('#schedules .schedule-table-frame');
                        return {width: innerWidth, client: frame.clientWidth, scroll: frame.scrollWidth,
                            row: getComputedStyle(frame.querySelector('tbody tr')).display,
                            label: getComputedStyle(frame.querySelector('.schedule-cell-label')).display,
                            table: frame.querySelector('table').getBoundingClientRect().width
                        };
                    })()`);
                    throw Error('A lista deve apresentar cartões rotulados sem rolagem lateral. ' + JSON.stringify(layout));
                }
                await evaluate(`document.querySelector('#schedules tbody a').click()`);
                await waitFor(`document.querySelector('#schedule-history')?.textContent.includes('2 novas')`, 'Abrir deve mostrar o resultado da checagem.');
                if (!await evaluate(tabLayout('schedules', 'schedule-history'))) throw Error('A lista e o histórico devem ficar dentro da aba Agendamentos.');
                if (!await evaluate(`Array.from(document.querySelectorAll('#schedule-history time')).every(time => time.textContent.includes('09:15:00'))`)) throw Error('O histórico também deve usar a hora local.');
                if (!await evaluate(`document.querySelector('#schedule-history').textContent.includes('Sem notificação')`)) throw Error('O resultado do evento deve aparecer separado.');
                if (!await evaluate(cardsFit('#schedule-history'))) throw Error('O histórico e os eventos devem usar cartões sem rolagem lateral.');
                if (!await evaluate(panelsHaveInsets('schedules', 'schedule-history'))) throw Error('Os painéis devem ter margem interna no celular.');
                await evaluate(`document.querySelector('#schedules .schedule-check-now button:enabled').click()`);
                await waitFor(`document.querySelector('#schedule-history')?.textContent.includes('Checagem manual')`, 'A checagem solicitada deve aparecer no histórico.');
                if (!await evaluate(`document.querySelector('#schedules time')?.textContent.includes('09:30:00')`)) throw Error('O horário regular deve seguir no fuso do navegador.');
                await evaluate('history.back()');
                await waitFor(`!location.search.includes('schedule=') && !document.querySelector('#schedule-history')`, 'Voltar deve restaurar a lista.');
                await evaluate(`document.querySelector('.scheduler-tabs a[href*="schedules_tab"]').click()`);
                await waitFor(`document.querySelector('#scheduler-service')?.textContent.includes('0 de 4')`, 'A atividade e o limite devem aparecer na mesma linha.');
                const serviceTab = tabLayout('scheduler-service', 'scheduler-email-events');
                const serviceCards = expression => `(() => {
                    const service = document.querySelector('#scheduler-service').getBoundingClientRect();
                    const email = document.querySelector('#scheduler-email-events').getBoundingClientRect();
                    return ${expression};
                })()`;
                if (!await evaluate(serviceTab) || !await evaluate(serviceCards('email.top >= service.bottom'))) {
                    throw Error('Os cartões devem ficar empilhados dentro da aba Agendador no celular.');
                }
                await evaluate(`document.querySelector('#scheduler-email-events button[type="submit"]').click()`);
                await waitFor(`document.querySelector('#scheduler-email-events dd')?.textContent.includes('Habilitado')`, 'O ingresso de e-mail deve ser habilitado separadamente.');
                await evaluate(`document.querySelector('[data-portal-show-dialog="scheduler-stop"]').click()`);
                await waitFor(`document.querySelector('#scheduler-stop[open]')`, 'Parar exige confirmação.');
                await evaluate(`document.querySelector('#scheduler-stop button[type="submit"]').click()`);
                await waitFor(`document.querySelector('#scheduler-service .scheduler-note')?.textContent.includes('na próxima inicialização')`, 'Parar preserva a inicialização automática.');
                await evaluate(`document.querySelector('#scheduler-service .scheduler-controls form button[type="submit"]').click()`);
                await waitFor(`document.querySelector('#scheduler-service')?.textContent.includes('0 de 4')`, 'Iniciar deve atualizar a aba.');
                await command('Emulation.setDeviceMetricsOverride', {width: 1920, height: 900, deviceScaleFactor: 1, mobile: false});
                if (!await evaluate(serviceTab) || !await evaluate(serviceCards('Math.abs(email.top - service.top) < 2 && email.left >= service.right'))) {
                    throw Error('Os cartões devem ficar lado a lado abaixo da barra de abas em telas largas.');
                }
                await evaluate(`document.querySelector('.scheduler-tabs a:first-child').click()`);
                try {
                    await waitFor(`document.querySelector('#schedules tbody tr')`, 'A lista deve voltar ao selecionar a primeira aba.');
                } catch (error) {
                    const route = await evaluate(`({query: location.search, content: document.querySelector('#portal-view')?.innerText})`);
                    throw Error(error.message + ' ' + JSON.stringify(route));
                }
                if (!await evaluate(tabLayout('schedules'))) throw Error('A lista deve ficar abaixo da barra de abas em telas largas.');
                if (!await evaluate(`getComputedStyle(document.querySelector('#schedules tbody tr')).display === 'table-row'`)) throw Error('A tabela deve permanecer em telas largas.');
                await evaluate(`document.querySelector('#schedules tbody a').click()`);
                await waitFor(`document.querySelector('#schedule-email-events-title')`, 'Os eventos recentes devem aparecer no histórico.');
                if (!await evaluate(panelsHaveInsets('schedules', 'schedule-history'))) throw Error('Os painéis devem ter margem interna em telas largas.');
            """)
            assert "task.history" in calls and "notification.monitor-status" in calls and "task.check-now" in calls
            assert "stop" in calls and "start" in calls and enabled and email_ingress
            for action in ("restart", "disable", "enable", "disable_email_events"):
                status, _, response = open_panel(browser, url, service, {"csrf": csrf, "revision": "scheduler", "action": "scheduler:" + action}, headers={"Accept": "application/json"})
                assert status == 200 and json.loads(response)["ok"]
            assert state == "stopped" and enabled and not email_ingress
            state, failure = "failed", "ModuleNotFoundError: No module named 'croniter' password=teste-privado"
            status, _, markup = open_panel(browser, url, service)
            assert status == 200 and "Faltam dependências no Python do daemon" in markup
            assert "teste-privado" not in markup
            state = "stopped"
            calls.clear()
            status, _, markup = open_panel(browser, url, f"/?section=agendamentos&schedule={CHECK}")
            assert status == 200
            assert "Agendador parado" in markup and "Ingresso de eventos de e-mail desabilitado" in markup
            assert "2026-12-08T12:30:00" not in markup
            assert "2 novas" in markup and "Totais da conta" in markup and "5 aceitas pelo Gateway" in markup
            assert "4 s" in markup and event in markup and "Sem notificação" in markup
            assert "privada de teste" not in markup and "privado de teste" not in markup
            assert not any(method.startswith("task.") for method in calls)
    finally:
        stop.set()
        rpc.close()
        worker.join(timeout=3)
        repository.close()
