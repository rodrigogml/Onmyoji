"""Alterna participantes pelo Gateway real e verifica o que chegou ao provedor local."""
from __future__ import annotations

import argparse
import json
import shutil
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from validate_codex_delegation import _message
from validate_codex_projects import ProjectProbe, ROOT, _wait_workers
from onmyoji_daemon.specialists import SpecialistCatalog
from onmyoji_daemon.web_conversations.goals import WebConversationGoals


ROLES = ("ROLE_DEFAULT", "ROLE_ALPHA_V1", "ROLE_BETA_V1", "ROLE_ALPHA_V2")


def package(root, slug, marker):
    folder = root / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "specialist.toml").write_text(
        f'[specialist]\nid="{slug}"\nname="Probe {slug}"\nversion=1\nshort_description="Teste"\n'
        '[[works]]\nid="check"\ncategory="audit"\ndescription="Verificar"\nstartup_prompt="Confira."\n'
        '[[works.outcomes]]\nid="ok"\ndescription="Concluído"\n', encoding="utf-8")
    (folder / "specialist.md").write_text(
        f"Assuma o papel do especialista Probe {slug} ({slug}).\n{marker}\n", encoding="utf-8")
    for name in ("input-schema.check.json", "output-schema.json"):
        (folder / name).write_text('{"type":"object"}', encoding="utf-8")
    Image.new("RGB", (300, 300)).save(folder / "profile.png")


def _prepare(probe, root):
    probe._start()
    package(root, "alpha", ROLES[1])
    package(root, "beta", ROLES[2])
    catalog = SpecialistCatalog(probe.output)
    catalog.save({"enabled": True, "roots": [str(root)], "revision": catalog.settings()["revision"]})
    probe.gateway.identity = ROLES[0]
    (probe.output / "operations.md").write_text("OPERATIONS_SHARED", encoding="utf-8")
    return probe.gateway, catalog


def run(executable, path):
    probe = ProjectProbe(executable, path / "instance")
    probe.phase = "participants"
    try:
        root = path / "catalog"
        gateway, catalog = _prepare(probe, root)
        owner = "a" * 64
        project = gateway.store.projects.create(owner, "Teste", workspace=str(probe.new))
        for project_id in (None, project["id"]):
            chat = gateway.store.web_create(owner, project_id=project_id)["id"]
            for index, (slug, expected) in enumerate(((None, 0), ("alpha", 1), ("alpha", 1), ("beta", 2),
                                                       (None, 0), ("alpha", 1), ("alpha", 3))):
                if index in (0, 6):
                    package(root, "alpha", ROLES[1 if not index else 3])
                if index == 3:
                    _compact(probe, gateway.store.web._thread("web:" + chat))
                if index == 4:
                    probe.client.stop()
                    gateway._app_client()
                start = time.monotonic()
                gateway.store.web_submit(owner, chat, str(index) * 16, f"TURN_{index}_PUBLIC",
                                         specialist_id=slug, work_id="check" if slug else None,
                                         resolve_specialist=lambda sid, wid: catalog.resolve(sid, wid).metadata())
                gateway._wake_worker("web:" + chat)
                _wait_workers(gateway)
                history = gateway.store.web_history(owner, chat)["messages"]
                assert len(history) == 2 * (index + 1), [(x["role"], x["state"], x.get("failure_code")) for x in history]
                assert (history[-1].get("specialist") or {}).get("specialist_id") == slug
                body = probe.provider.requests[-1]
                data = json.dumps(body, ensure_ascii=False)
                assert [r for r in ROLES if r in data] == [ROLES[expected]], (index, [r for r in ROLES if r in data])
                assert "OPERATIONS_SHARED" in data
                assert ("PROBE_PROJECT_AFTER" in data) == bool(project_id)
                assert all(data.count(f"TURN_{i}_PUBLIC") == 1 for i in range(index + 1)), index
                print(f"project={bool(project_id)} turn={index} role={ROLES[expected]} "
                      f"seconds={time.monotonic() - start:.2f} input_bytes={len(data.encode())}", flush=True)
            _verify_fork(probe, owner, chat, history, project_id)
    finally:
        probe.close()


def _compact(probe, thread):
    """Compacta a sessão de Alpha antes de conferir a transferência pública para Beta."""
    finished = threading.Event()
    handler = probe.client.event_handler
    statuses = []

    def observe(method, params, context):
        handler(method, params, context)
        if method == "turn/completed" and params.get("threadId") == thread:
            statuses.append(params["turn"]["status"])
            finished.set()

    probe.client.event_handler = observe
    try:
        probe.client.request("thread/compact/start", {"threadId": thread})
        assert finished.wait(20), "O App Server não concluiu a compactação"
        assert statuses == ["completed"], statuses
    finally:
        probe.client.event_handler = handler


def _verify_fork(probe, owner, chat, history, project_id):
    """O fork preserva a última autoria visível, mas o compositor começa livre."""
    gateway = probe.gateway
    source = history[7]["id"]
    _, parent, turn = gateway.store.web.fork_source(owner, chat, source)
    fork = probe.client.request("thread/fork", {"threadId": parent, "lastTurnId": turn,
                                "excludeTurns": True, "cwd": str(probe.new if project_id else probe.workspace)})
    child = gateway.store.web.create_fork(owner, chat, source, fork["thread"]["id"])["id"]
    gateway.store.web_submit(owner, child, "f" * 16, "FORK_PUBLIC")
    gateway._wake_worker("web:" + child)
    _wait_workers(gateway)
    rows = gateway.store.web_history(owner, child)["messages"]
    assert len(rows) == 10 and rows[7]["specialist"]["specialist_id"] == "beta"
    assert rows[-1]["role"] == "assistant" and not rows[-1].get("specialist")
    data = json.dumps(probe.provider.requests[-1], ensure_ascii=False)
    assert [role for role in ROLES if role in data] == [ROLES[0]]
    assert all(data.count(f"TURN_{i}_PUBLIC") == int(i <= 3) for i in range(7))
    assert data.count("FORK_PUBLIC") == 1
    print(f"project={bool(project_id)} fork=ok", flush=True)


class _GoalProbe(ProjectProbe):
    """Aguarda uma pausa explícita nas duas chamadas da meta. A mensagem entre elas é livre."""

    def _hold_response(self, body, number):
        if number in (1, 3):
            index = number // 2
            self.arrived[index].set()
            self.release[index].wait(25)
        elif number > 3:
            self.gateway.stop_event.set()

    def _sandbox_output(self, body, number):
        return [_message(f"GOAL_PUBLIC_REPLY_{number}", f"msg_{number}")]


def _goal_case(executable, path, *, specialist, project, restart):
    probe = _GoalProbe(executable, path / "instance")
    try:
        gateway, catalog = _prepare(probe, path / "catalog")
        goals = WebConversationGoals(gateway)
        owner = "a" * 64
        project_id = gateway.store.projects.create(owner, "Teste", workspace=str(probe.new))["id"] if project else None
        chat = gateway.store.web_create(owner, project_id=project_id)["id"]
        gateway_id = "web:" + chat

        def paused_goal(index):
            if not probe.arrived[index].wait(15):
                raise RuntimeError(f"A meta não chegou ao provedor local. {gateway.web_goal_error(chat)}")
            active = goals.public(owner, chat)["goal"]
            assert active["status"] == "active"
            goals.submit(owner, chat, {"action": "pause", "expected_revision": active["revision"]}, resolve_options=None)
            probe.release[index].set()
            _wait_workers(gateway)
            assert not gateway.web_goal_error(chat), gateway.web_goal_error(chat)
            paused = goals.public(owner, chat)["goal"]
            assert paused["status"] == "paused"
            assert (paused.get("specialist") or {}).get("specialist_id") == specialist
            return paused

        fields = {"action": "set", "objective": "GOAL_OBJECTIVE"}
        if specialist:
            fields.update(specialist_id=specialist, work_id="check")
        goals.submit(owner, chat, fields, resolve_options=None)
        paused = paused_goal(0)
        original = gateway.store.web._thread(gateway_id)
        gateway.store.web_submit(owner, chat, "b" * 16, "GOAL_PUBLIC_QUESTION_BETA", specialist_id="beta", work_id="check",
                                 resolve_specialist=lambda sid, wid: catalog.resolve(sid, wid).metadata())
        gateway._wake_worker(gateway_id)
        _wait_workers(gateway)
        other = gateway.store.web._thread(gateway_id)
        assert other != original
        if restart:
            probe.client.stop()
            gateway._app_client()
        assert goals.public(owner, chat)["goal"]["revision"] == paused["revision"]
        goals.submit(owner, chat, {"action": "resume", "expected_revision": paused["revision"]}, resolve_options=None)
        resumed = paused_goal(1)
        assert resumed["revision"] == paused["revision"]
        assert gateway.store.web._thread(gateway_id) == original
        assert probe.client.request("thread/goal/get", {"threadId": other})["goal"] is None
        history = gateway.store.web_history(owner, chat)["messages"]
        authors = [(row.get("specialist") or {}).get("specialist_id") for row in history if row["role"] == "assistant"]
        assert authors == [specialist, "beta", specialist]
        role = ROLES[1] if specialist else ROLES[0]
        requests = [json.dumps(body, ensure_ascii=False) for body in probe.provider.requests]
        for data, expected in zip(requests, (role, ROLES[2], role), strict=True):
            assert [marker for marker in ROLES if marker in data] == [expected]
            assert "OPERATIONS_SHARED" in data
            assert ("PROBE_PROJECT_AFTER" in data) == project
        for marker in ("GOAL_PUBLIC_REPLY_1", "GOAL_PUBLIC_QUESTION_BETA", "GOAL_PUBLIC_REPLY_2"):
            assert requests[-1].count(marker) == 1, marker
        print(f"goal={role} project={project} restart={restart} resumed=true", flush=True)
    finally:
        probe.close()


def run_goals(executable, path):
    _goal_case(executable, path / "specialist", specialist="alpha", project=False, restart=False)
    _goal_case(executable, path / "project", specialist="alpha", project=True, restart=True)
    _goal_case(executable, path / "default", specialist=None, project=False, restart=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", default="codex")
    parser.add_argument("--goals", action="store_true", help="Executa apenas os cenários de pausa e retomada de metas.")
    args = parser.parse_args()
    executable = shutil.which(args.executable)
    if not executable:
        parser.error("Codex indisponível.")
    (ROOT / "tmp").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT / "tmp", prefix="specialists-", ignore_cleanup_errors=True) as scratch:
        (run_goals if args.goals else run)(executable, Path(scratch))
