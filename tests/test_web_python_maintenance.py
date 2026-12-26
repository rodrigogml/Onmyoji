"""Painel de manutenção em uma cópia descartável, sem daemon nem instalações na máquina."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import tomllib

import pytest

from tests.test_web_conversations_http import panel, request
from tests.web_admin_http import create_admin, csrf_from, new_browser, sign_in
from tests.web_chromium import run_browser_check


API = "/?section=python&api=python"


@pytest.fixture
def python_panel(tmp_path, monkeypatch):
    php = shutil.which("php")
    if not php:
        pytest.skip("PHP CLI não disponível.")
    project = Path(__file__).resolve().parents[1]
    root = tmp_path / "instance"
    for name in ("webui", "onmyoji-daemon/src"):
        shutil.copytree(project / name, root / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("etc/ID Visual/logo_small.png", "onmyoji-daemon/pyproject.toml"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(project / name, root / name)
    create_admin(php, root)
    (root / "configs/onmyoji-system.toml").write_text(
        'schema_version = 2\n[codex]\nmodel = "preservar"\n[python]\nmode = "global"\n'
        f'executable = {json.dumps(Path(sys.executable).as_posix())}\n', encoding="utf-8",
    )
    # O processo e as travas são reais. Apenas a instalação de pacotes externos é substituída.
    with (root / "onmyoji-daemon/src/onmyoji_daemon/python_components.py").open("a", encoding="utf-8") as worker:
        worker.write("""
_original_prepare = prepare
def prepare(root, target, report):
    import time
    if target in {"venv", "pip"}:
        from . import runtime
        assert runtime.is_isolated(root)
        return _original_prepare(root, target, report)
    report(target)
    (root / "tmp/recipe").write_text(target, encoding="utf-8")
    for _ in range(100):
        if not (root / "tmp/hold").exists():
            break
        time.sleep(0.1)
    if target == "gpu":
        raise RuntimeError("mensagem privada")
""")
    with panel(php, root, monkeypatch) as (base, server):
        browser, cookies = new_browser()
        csrf = csrf_from(sign_in(browser, base, server=server))
        yield root, base, browser, csrf, cookies


def wait_for_job(browser, base):
    for _ in range(80):
        status, data = request(browser, base, API + "&view=installation")
        assert status == 200
        job = data["data"]["installation"]
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.2)
    pytest.fail("O processo não concluiu o trabalho.")


def test_maintenance_access_and_background_job(python_panel):
    root, base, browser, csrf, _ = python_panel
    assert request(new_browser()[0], base, API)[0] == 401
    assert request(browser, base, API + "&view=prepare")[0] == 400
    assert request(browser, base, API, {"action": "diagnose"})[0] == 403
    assert request(browser, base, API, {"action": "discover"}, csrf=csrf, headers={"Origin": "https://outro.invalid"})[0] == 403
    assert request(browser, base, API, {}, csrf=csrf, headers={"Content-Type": "text/plain"})[0] == 415
    assert request(browser, base, API, {"action": "prepare", "payload": "x" * 4100}, csrf=csrf)[0] == 400
    status, snapshot = request(browser, base, API)
    assert status == 200, snapshot
    data = snapshot["data"]
    assert data["mode"] == "global" and data["installation"] is None and "push" in data["actions"]
    assert data["coverage"]["push"]["total"] == 3
    assert any(row["name"] == "pywebpush" and row["rules"] for row in data["packages"])
    body = {"action": "prepare", "target": "push", "revision": data["revision"], "confirm": True}
    assert request(browser, base, API, body, csrf=csrf)[0] == 400
    body["global_ack"] = True
    assert request(browser, base, API, dict(body, target="pip install"), csrf=csrf)[0] == 400
    assert request(browser, base, API, dict(body, revision="antiga"), csrf=csrf)[0] == 409
    assert not (root / "tmp/recipe").exists()
    hold = root / "tmp/hold"
    hold.touch()
    status, response = request(browser, base, API, body, csrf=csrf)
    assert status == 202 and response["data"]["installation"]["status"] == "queued", response
    try:
        immediate = request(browser, base, API, body, csrf=csrf)
        assert immediate[0] == 409, immediate
        for _ in range(50):
            if (root / "tmp/recipe").exists():
                break
            time.sleep(0.05)
        current = request(browser, base, API + "&view=installation")[1]["data"]["installation"]
        assert current["status"] == "running", current
        repeated = request(browser, base, API, body, csrf=csrf)
        assert repeated[0] == 409, repeated
    finally:
        hold.unlink()
    job = wait_for_job(browser, base)
    assert job["status"] == "success", job
    assert job["id"] == response["data"]["installation"]["id"]
    assert (root / "tmp/recipe").read_text() == "push"
    assert request(browser, base, API, dict(body, target="gpu"), csrf=csrf)[0] == 202
    job = wait_for_job(browser, base)
    assert job["status"] == "error" and "mensagem privada" not in str(job)


def test_recover_missing_interpreter_and_create_venv(python_panel):
    root, base, browser, csrf, _ = python_panel
    path = root / "configs/onmyoji-system.toml"
    path.write_text(path.read_text(encoding="utf-8").split("executable =")[0] + 'executable = "ausente"\n', encoding="utf-8")
    status, result = request(browser, base, API)
    assert status == 200 and result["data"]["issue"] and not result["data"]["actions"]
    status, result = request(browser, base, API, {"action": "discover"}, csrf=csrf)
    options = result["data"]
    assert status == 200 and options["candidates"]
    choice = next(item for item in options["candidates"] if item["venv"])
    body = {"action": "select", "candidate": choice["path"], "mode": "isolated",
            "confirm": True, "revision": options["revision"]}
    assert request(browser, base, API, body, csrf=csrf)[0] == 400
    body["candidate"] = choice["id"]
    status, result = request(browser, base, API, body, csrf=csrf)
    assert status == 200, result
    saved = tomllib.loads(path.read_text(encoding="utf-8"))
    assert saved["codex"]["model"] == "preservar"
    assert saved["python"] == {"mode": "isolated", "base_python": choice["path"], "executable": ""}
    assert not (root / "venv").exists()
    data = request(browser, base, API)[1]["data"]
    assert data["creating"] and "venv" in data["actions"]
    body = {"action": "prepare", "target": "venv", "confirm": True, "revision": data["revision"]}
    status, result = request(browser, base, API, body, csrf=csrf)
    assert status == 202, result
    job = wait_for_job(browser, base)
    assert job["status"] == "success", job
    data = request(browser, base, API)[1]["data"]
    assert data["version"] and data["pip"] and "venv" not in data["actions"]
    assert Path(data["executable"]).is_relative_to(root / "venv")
    status, result = request(browser, base, API, {"action": "diagnose"}, csrf=csrf)
    assert status == 200 and any(c["label"] == "Instalador pip" and c["ok"] for c in result["data"]["checks"])


def test_python_respects_system_update_daemon_and_abandoned_jobs(python_panel):
    root, base, browser, csrf, _ = python_panel
    folder = root / "tmp/web-ui/update"
    folder.mkdir(parents=True, exist_ok=True)
    job = {"id": "b" * 32, "status": "running", "created": int(time.time()), "message": "Teste"}
    snapshot = request(browser, base, API)[1]["data"]
    body = {"action": "prepare", "revision": snapshot["revision"], "target": "push", "confirm": True, "global_ack": True}
    for file in ("job.json", "daemon-job.json"):
        path = folder / file
        path.write_text(json.dumps(dict(job, action="restart")), encoding="utf-8")
        assert request(browser, base, API, body, csrf=csrf)[0] == 409
        assert request(browser, base, API + "&view=installation")[1]["data"]["installation"] is None
        path.unlink()
    assert not (root / "tmp/recipe").exists()

    def busy():
        result = subprocess.run([shutil.which("php"), "-r",
                                 "require 'webui/src/update.php'; echo json_encode(updateJobInProgress(getcwd()));"],
                                cwd=root, check=True, capture_output=True)
        return json.loads(result.stdout)

    from onmyoji_daemon.mcp.document_processing import installation
    pending = dict(job, namespace="python", tier="push", runtime="fixture")
    installation._write(root, pending, "queued")
    assert busy()
    pending["created"] -= installation.START_TIMEOUT + 2
    installation._write(root, pending, "queued")
    assert not busy()
    with installation._lease(root):
        installation._write(root, pending, "running")
        assert busy()
    assert not busy()


def test_prepare_pip_in_existing_venv_without_installer(python_panel):
    root, base, browser, csrf, _ = python_panel
    python = Path(sys._base_executable).resolve()
    (root / "configs/onmyoji-system.toml").write_text(
        'schema_version = 2\n[python]\nmode = "isolated"\nbase_python = ' + json.dumps(str(python)) + '\n',
        encoding="utf-8",
    )
    subprocess.run([str(python), "-I", "-B", "-m", "venv", "--without-pip", str(root / "venv")],
                   check=True, cwd=root, capture_output=True)
    data = request(browser, base, API)[1]["data"]
    assert data["actions"] == ["pip"] and not data["pip"]
    body = {"action": "prepare", "target": "pip", "revision": data["revision"], "confirm": True}
    assert request(browser, base, API, body, csrf=csrf)[0] == 202
    assert wait_for_job(browser, base)["status"] == "success"
    updated = request(browser, base, API)[1]["data"]
    assert updated["pip"] and "push" in updated["actions"] and "pip" not in updated["actions"]


def test_python_screen_filters_selection_and_live_progress(python_panel, tmp_path):
    root, base, _, _, cookies = python_panel
    hold = root / "tmp/hold"
    hold.touch()
    run_browser_check(tmp_path, base, cookies, r"""
    const click = selector => evaluate('document.querySelector(' + JSON.stringify(selector) + ').click()');
    const resize = width => command('Emulation.setDeviceMetricsOverride',
        {width, height: 860, deviceScaleFactor: 1, mobile: width < 800});
    const fits = async label => {
        if (await evaluate('document.documentElement.scrollWidth > innerWidth + 1 || '
            + 'document.querySelector("[data-python-maintenance]").scrollWidth > document.querySelector("[data-python-maintenance]").clientWidth + 1'))
            throw new Error('Conteúdo fora da tela em ' + label);
    };
    await resize(1440);
    await command('Page.navigate', {url: base + '/?section=python&tab=ambiente&component=push'});
    await waitFor("document.querySelector('[data-py-target=push]:enabled')", 'Preparo do Web Push ausente.');
    if (!await evaluate(`(() => {
        const main = document.querySelector('nav[data-drawer-view=main]');
        const settings = document.querySelector('nav[data-drawer-view=settings]');
        const python = settings.querySelector('a[href="?section=python"][aria-current=page]');
        return python?.closest('.navigation-group').querySelector('p').textContent.trim() === 'Geral'
            && python.closest('li').nextElementSibling?.querySelector('a[href="?section=git"]')
            && !main.querySelector('a[href="?section=python"]')
            && ![...main.querySelectorAll('.navigation-group > p')].some(label => label.textContent.trim() === 'Manutenção');
    })()`)) throw new Error('Python deve ficar em Geral antes da atualização, sem Manutenção no menu principal.');
    await waitFor("document.querySelector('[data-py-coverage=push]').innerText.includes('/3 compatíveis')", 'Resumo ausente.');
    await fits('ambiente');
    await click('[data-py-target=push]');
    await waitFor("document.querySelector('[data-py-confirm]:modal [data-py-accept]:disabled')", 'Faltou o aviso sobre o Python global.');
    await click('[data-py-confirm] [value=cancel]');
    await waitFor("!document.querySelector('dialog[open]')", 'Não cancelou.');
    await click('#python-tab-bibliotecas');
    await waitFor("!document.querySelector('#python-panel-bibliotecas').hidden", 'Aba de bibliotecas ausente.');
    await evaluate("const search=document.querySelector('[data-py-search]'); search.value='pywebpush'; search.dispatchEvent(new Event('input'));");
    await waitFor("document.querySelectorAll('#python-packages tbody tr').length === 1 && "
        + "document.querySelector('#python-packages tbody').innerText.includes('2.3')", 'Filtro não encontrou o Web Push.');
    await fits('bibliotecas');
    await resize(320);
    await fits('bibliotecas no celular');
    await click('#python-tab-diagnostico');
    await click('[data-py-diagnose]');
    await waitFor("document.querySelector('[data-py-checks]').innerText.includes('Web Push')", 'Diagnóstico indisponível.');
    await fits('diagnóstico no celular');
    await click('#python-tab-ambiente');
    await click('[data-py-discover]');
    await waitFor("document.querySelector('[data-py-save]:enabled')", 'Descoberta não encontrou o Python.');
    await fits('seleção no celular');
    await click('[data-py-cancel]');
    await click('[data-py-target=push]');
    await click('[data-py-ack]');
    await click('[data-py-accept]');
    await waitFor("document.querySelector('[data-py-job]:not([hidden]) progress:not([hidden])')"
        + " && document.querySelector('[data-py-target=all]:disabled')", 'Preparo não iniciou.');
    await click('.python-recipe a[href="?section=notificacoes"]');
    await waitFor("document.querySelector('[data-portal-view=notificacoes]')", 'Não saiu da tela.');
    await click('a.section-link[href="?section=python"]');
    await waitFor("document.querySelector('[data-py-job]:not([hidden]) progress:not([hidden])')", 'Não retomou o preparo.');
    const fs = await import('node:fs');
    fs.unlinkSync('instance/tmp/hold');
    await waitFor("document.querySelector('[data-py-job][data-state=ready]') && document.querySelector('[data-py-target=all]:enabled')",
        'O fim da preparação não atualizou o painel.');
    await fits('resultado no celular');
    await click('[data-py-discover]');
    await waitFor("document.querySelector('[data-py-save]:enabled')", 'Seleção indisponível.');
    await evaluate("const mode=document.querySelector('[data-py-mode]'); mode.value='isolated'; mode.dispatchEvent(new Event('change'));");
    await click('[data-py-save]');
    await waitFor("document.querySelector('[data-py-confirm]:modal [data-py-accept]:enabled')", 'Confirmação da seleção ausente.');
    await click('[data-py-accept]');
    await waitFor("document.querySelector('[data-py-target=venv]:enabled:not([hidden])')", 'Ambiente isolado não foi selecionado.');
    """)
    assert (root / "tmp/recipe").read_text() == "push"
    assert not (root / "venv").exists()
    assert tomllib.loads((root / "configs/onmyoji-system.toml").read_text(encoding="utf-8"))["python"]["mode"] == "isolated"
