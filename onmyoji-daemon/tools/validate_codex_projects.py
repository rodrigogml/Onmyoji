"""Verifica diretórios de projetos com o App Server real e um provider local."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import threading
import time
from uuid import uuid4

from validate_codex_delegation import ROOT, LoopbackProvider, _message, _texts

from onmyoji_daemon.agent_notification.configuration import NotificationConfiguration
from onmyoji_daemon.codex_app_server import CodexAppServer
from onmyoji_daemon.telegram import Gateway, Settings


def _sandbox_command(old: Path) -> dict:
    if os.name == "nt":
        previous = str(old / "protected.txt").replace("'", "''")
        return {"cmd": "Get-Content -LiteralPath read.txt; Set-Content -LiteralPath write.txt GENERATED; "
                       f"Set-Content -LiteralPath '{previous}' CHANGED", "shell": "powershell.exe", "login": False}
    previous = shlex.quote(str(old / "protected.txt"))
    return {"cmd": f"cat read.txt; printf GENERATED > write.txt; printf CHANGED > {previous}",
            "shell": "/bin/sh", "login": False}


def _wait_workers(gateway: Gateway) -> None:
    with gateway.workers_changed:
        if not gateway.workers_changed.wait_for(lambda: not gateway.workers, timeout=10):
            raise RuntimeError("O Gateway não encerrou a execução de teste.")


class ProjectProbe:
    def __init__(self, executable: str, output: Path):
        self.executable, self.output = executable, output
        self.old, self.new = output / "antes", output / "depois"
        self.state, self.workspace = output / "codex-state", output / "workspace"
        self.service = output / "configs" / "daemon" / "services" / "telegram"
        self.phase = "goal"
        self.arrived = [threading.Event(), threading.Event()]
        self.release = [threading.Event(), threading.Event()]
        self.provider = LoopbackProvider(before_response=self._hold_goal, select_output=self._sandbox_output)
        self.gateway = None
        self.client = None

    def _hold_goal(self, _body, number):
        if self.phase == "goal" and number in (1, 2):
            self.arrived[number - 1].set()
            self.release[number - 1].wait(25)

    def _sandbox_output(self, body, number):
        if self.phase == "goal" or "PROJECT_SANDBOX_PROBE" not in _texts(body):
            return None
        if any(item.get("type") == "function_call_output" for item in body.get("input", [])):
            return [_message("Verificação do diretório encerrada.", f"msg_probe_{number}")]
        if not any(tool.get("name") == "exec_command" for tool in body.get("tools", [])):
            return None
        return [{"type": "function_call", "id": f"fc_probe_{number}", "call_id": f"probe_{number}",
                 "name": "exec_command", "arguments": json.dumps(_sandbox_command(self.old))}]

    def _start(self):
        for directory in (self.old, self.new, self.state, self.workspace, self.service):
            directory.mkdir(parents=True)
        for folder, marker in ((self.old, "PROBE_PROJECT_BEFORE"), (self.new, "PROBE_PROJECT_AFTER")):
            subprocess.run(["git", "init", "--quiet", str(folder)], check=True, capture_output=True)
            (folder / "AGENTS.md").write_text(marker + "\n", encoding="utf-8")
        skill = self.new / ".agents" / "skills" / "project-workspace-probe"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: project-workspace-probe\ndescription: Skill local do teste.\n---\nTeste.\n", encoding="utf-8")
        (self.new / ".codex").mkdir()
        (self.new / ".codex/config.toml").write_text('model_reasoning_effort="low"\n', encoding="utf-8")
        (self.new / "read.txt").write_text("PROJECT_READ_CONFIRMED", encoding="utf-8")
        (self.old / "protected.txt").write_text("UNCHANGED", encoding="utf-8")
        windows = 'windows.sandbox = "unelevated"\n' if os.name == "nt" else ""
        (self.state / "config.toml").write_text(f'''model = "probe"
model_provider = "probe"
approval_policy = "never"
model_reasoning_effort = "medium"
{windows}[model_providers.probe]
name = "Provider de teste em loopback"
base_url = "http://127.0.0.1:{self.provider.server.server_port}/v1"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
[features]
apps = false
plugins = false
memories = false
[projects.{json.dumps(str(self.new))}]
trust_level = "trusted"
''', encoding="utf-8")
        (self.output / "configs/onmyoji-system.toml").write_text(
            '[codex]\nexecutable=' + json.dumps(self.executable) + '\nmodel="probe"\nsandbox_mode="read-only"\nproject_directory='
            + json.dumps(str(self.workspace)) + "\n", encoding="utf-8")
        (self.output / "configs/daemon/daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
        (self.service / "config.toml").write_text("schema_version=1\n[agent]\nturn_timeout_seconds=30\n", encoding="utf-8")
        NotificationConfiguration(self.output).configure({"telegram_receiver_enabled": False})
        self.gateway = Gateway(Settings.load(self.output, self.service))
        env = {key: value for key, value in os.environ.items() if not key.startswith(("OPENAI_", "CODEX_ACCESS_TOKEN", "CODEX_API_KEY"))}
        env.update(CODEX_HOME=str(self.state), CODEX_SQLITE_HOME=str(self.state), TMP=str(self.state), TEMP=str(self.state), TMPDIR=str(self.state))
        self.client = CodexAppServer(self.gateway.settings, launch=lambda: ([self.executable, "app-server", "--stdio"], self.workspace, env))
        self.gateway.app_server = self.client
        self.client.event_handler = self.gateway._app_event
        self.client.request_event_handler = self.gateway._app_request_event
        self.client.start()

    def _goal_change(self):
        gateway, client = self.gateway, self.client
        owner = "a" * 64
        project = gateway.store.projects.create(owner, "Projeto de teste", workspace=str(self.old))
        conversation = gateway.store.web_create(owner, project_id=project["id"])["id"]
        gateway_id = "web:" + conversation
        gateway.web_goal_admit(owner, conversation, "start", "Executar roteiro de teste", None, False)
        if not self.arrived[0].wait(15):
            raise RuntimeError(f"Meta inicial indisponível: {gateway.web_goal_error(conversation)}")
        assert "PROBE_PROJECT_BEFORE" in json.dumps(self.provider.requests[0]), "Instruções do diretório inicial ausentes"
        thread = gateway.store.web._thread(gateway_id)
        gateway.store.projects.update(owner, project["id"], revision=1, changes={"workspace": str(self.new)})
        gateway.web_project_changed(project["id"])
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            goal = client.request("thread/goal/get", {"threadId": thread})["goal"]
            if goal["status"] == "paused":
                break
            time.sleep(.05)
        else:
            raise RuntimeError("A meta não pausou após a mudança de pasta.")
        self.release[0].set()
        if not self.arrived[1].wait(15):
            raise RuntimeError(f"Meta não retomou: {gateway.web_goal_error(conversation)}")
        assert "PROBE_PROJECT_AFTER" in json.dumps(self.provider.requests[1]), "Instruções do novo diretório ausentes"
        assert gateway.store.web._thread(gateway_id) == thread, "O Codex trocou a thread da meta"
        client.request("thread/goal/set", {"threadId": thread, "origin": "automatic", "status": "paused"})
        self.release[1].set()
        _wait_workers(gateway)
        history = gateway.store.web_history(owner, conversation)["messages"]
        assert sum(row["role"] == "assistant" for row in history) == 2, "Respostas da meta ausentes no histórico Web"
        return owner, conversation, thread

    def _resume_after_restart_and_fork(self, owner, conversation, thread):
        self.phase = "resume"
        gateway, client = self.gateway, self.client
        client.stop()
        client.start()
        gateway.store.web_submit(owner, conversation, str(uuid4()), "Retomar conversa após reiniciar o Codex")
        gateway._wake_worker("web:" + conversation)
        _wait_workers(gateway)
        assert gateway.store.web._thread("web:" + conversation) == thread, "O reinício perdeu a thread Web"
        history = gateway.store.web_history(owner, conversation)["messages"]
        answers = [row for row in history if row["role"] == "assistant"]
        assert len(answers) == 3, "A retomada após o reinício perdeu uma resposta"
        _, source, turn = gateway.store.web.fork_source(owner, conversation, answers[-1]["id"])
        result = client.request("thread/fork", {"threadId": source, "lastTurnId": turn, "excludeTurns": True, "cwd": str(self.new)})
        gateway._check_web_thread_workspace(result, self.new)
        child = gateway.store.web.create_fork(owner, conversation, answers[-1]["id"], result["thread"]["id"])
        assert child["project_id"] == gateway.store.web_history(owner, conversation)["conversation"]["project_id"], "A ramificação perdeu o projeto"

    def _sandbox(self, writable):
        self.phase = "sandbox"
        policy = {"type": "workspaceWrite" if writable else "readOnly", "networkAccess": False}
        if writable:
            policy["writableRoots"] = [str(self.new)]
        before = len(self.provider.requests)
        thread = self.client.request("thread/start", {"cwd": str(self.new), "sandbox": "workspace-write" if writable else "read-only"})["thread"]["id"]
        event = threading.Event()
        handler = self.client.event_handler

        def observe(method, params, context):
            handler(method, params, context)
            if method == "turn/completed" and params.get("threadId") == thread:
                event.set()

        self.client.event_handler = observe
        try:
            self.client.request("turn/start", {"threadId": thread, "cwd": str(self.new), "input": [
                {"type": "text", "text": "PROJECT_SANDBOX_PROBE"}], "approvalPolicy": "never", "sandboxPolicy": policy})
            assert event.wait(20), "O turno de verificação do sandbox não terminou"
        finally:
            self.client.event_handler = handler
        output = [item.get("output", "") for body in self.provider.requests[before:] for item in body.get("input", [])
                  if item.get("type") == "function_call_output"]
        assert any("PROJECT_READ_CONFIRMED" in str(item) for item in output), "Leitura na pasta do projeto falhou"
        assert (self.new / "write.txt").exists() is writable, "A política de escrita do projeto não foi respeitada"
        assert (self.old / "protected.txt").read_text(encoding="utf-8") == "UNCHANGED", "A pasta anterior permaneceu gravável"

    def run(self) -> None:
        try:
            self._start()
            configuration = self.client.request("config/read", {"cwd": str(self.new)})["config"]
            assert configuration["model_reasoning_effort"] == "low", "Configuração local confiável ausente"
            catalogue = self.client.request("skills/list", {"cwds": [str(self.new)], "forceReload": True})["data"]
            assert any(item["name"] == "project-workspace-probe" for data in catalogue for item in data["skills"]), "Skill local ausente"
            self._resume_after_restart_and_fork(*self._goal_change())
            self._sandbox(False)
            self._sandbox(True)
        finally:
            for event in self.release:
                event.set()
            if self.gateway is not None:
                self.gateway.stop_event.set()
            if self.client is not None:
                self.client.stop()
            self.provider.close()
            if self.gateway is not None:
                with self.gateway.workers_changed:
                    self.gateway.workers_changed.notify_all()
                    self.gateway.workers_changed.wait_for(lambda: not self.gateway.workers, timeout=6)
                self.gateway.deliveries._executor.shutdown(wait=True)
                self.gateway.database.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", default="codex")
    parser.add_argument("--output", required=True, type=Path)
    arguments = parser.parse_args()
    executable = shutil.which(arguments.executable)
    output = arguments.output.resolve()
    if not executable:
        parser.error("Executável Codex não encontrado.")
    if not output.is_relative_to((ROOT / "tmp").resolve()) or (output.exists() and any(output.iterdir())):
        parser.error("Use um diretório novo ou vazio em tmp/ do repositório.")
    output.mkdir(parents=True, exist_ok=True)
    ProjectProbe(executable, output).run()
    print("Diretório, configuração local, skills, histórico, meta e sandbox validados.")


if __name__ == "__main__":
    main()
