"""Verifica diretórios de projetos com o App Server real e um provider local."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import threading
import time
from uuid import uuid4

from validate_codex_delegation import ROOT, LoopbackProvider, _message, _texts

from onmyoji_daemon.agent_notification.configuration import NotificationConfiguration
from onmyoji_daemon.codex_app_server import CodexAppServer
from onmyoji_daemon.mcp.reconciliation import McpReconciliation
from onmyoji_daemon.shikigami_skills import ShikigamiSkillMaterializer
from onmyoji_daemon.state_layout import codex_home
from onmyoji_daemon.telegram import Gateway, Settings
from onmyoji_daemon.web_conversations.projects import validate_project_workspace
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.skills import web_skill_catalog


def _sandbox_command(old: Path, additional: Path) -> dict:
    if os.name == "nt":
        previous = str(old / "protected.txt").replace("'", "''")
        extra = str(additional / "write.txt").replace("'", "''")
        return {"cmd": "Get-Content -LiteralPath read.txt; Set-Content -LiteralPath write.txt GENERATED; "
                       f"Set-Content -LiteralPath '{extra}' GENERATED; "
                       f"Set-Content -LiteralPath '{previous}' CHANGED", "shell": "powershell.exe", "login": False}
    previous = shlex.quote(str(old / "protected.txt"))
    extra = shlex.quote(str(additional / "write.txt"))
    return {"cmd": f"cat read.txt; printf GENERATED > write.txt; printf GENERATED > {extra}; printf CHANGED > {previous}",
            "shell": "/bin/sh", "login": False}


def _skill(directory: Path, name: str, body: str) -> None:
    target = directory / name
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Skill do teste.\n---\n{body}\n", encoding="utf-8")


def _wait_workers(gateway: Gateway) -> None:
    with gateway.workers_changed:
        if not gateway.workers_changed.wait_for(lambda: not gateway.workers, timeout=25):
            raise RuntimeError("O Gateway não encerrou a execução de teste.")


class ProjectProbe:
    def __init__(self, executable: str, output: Path):
        self.executable, self.output = executable, output
        self.old, self.new = output / "antes", output / "depois"
        self.additional = output / "raiz-adicional"
        self.state, self.workspace = codex_home(output), output / "workspace"
        self.service = output / "configs" / "daemon" / "services" / "telegram"
        self.phase = "goal"
        self.arrived = [threading.Event(), threading.Event()]
        self.release = [threading.Event(), threading.Event()]
        self.parallel_arrived = {name: threading.Event() for name in ("BEFORE", "AFTER")}
        self.parallel_release = threading.Event()
        self.provider = LoopbackProvider(before_response=self._hold_response, select_output=self._sandbox_output)
        self.gateway = None
        self.client = None

    def _hold_response(self, body, number):
        if self.phase == "goal" and number in (1, 2):
            self.arrived[number - 1].set()
            self.release[number - 1].wait(25)
        if self.phase == "parallel":
            prompt = _texts(body)
            for marker, event in self.parallel_arrived.items():
                if f"PARALLEL_PROJECT_{marker}" in prompt:
                    event.set()
                    self.parallel_release.wait(25)
                    break

    def _sandbox_output(self, body, number):
        if self.phase == "goal" or "PROJECT_SANDBOX_PROBE" not in _texts(body):
            return None
        if any(item.get("type") == "function_call_output" for item in body.get("input", [])):
            return [_message("Verificação do diretório encerrada.", f"msg_probe_{number}")]
        if not any(tool.get("name") == "exec_command" for tool in body.get("tools", [])):
            return None
        return [{"type": "function_call", "id": f"fc_probe_{number}", "call_id": f"probe_{number}",
                 "name": "exec_command", "arguments": json.dumps(_sandbox_command(self.old, self.additional))}]

    def _start(self):
        for directory in (self.old, self.new, self.additional, self.state, self.workspace, self.service):
            directory.mkdir(parents=True)
        for folder, marker in ((self.old, "PROBE_PROJECT_BEFORE"), (self.new, "PROBE_PROJECT_AFTER")):
            subprocess.run(["git", "init", "--quiet", str(folder)], check=True, capture_output=True)
            (folder / "AGENTS.md").write_text(marker + "\n", encoding="utf-8")
        _skill(self.new / ".agents" / "skills", "project-workspace-probe", "PROBE_REPO_SKILL_BODY")
        _skill(self.workspace / ".agents" / "skills", "default-workspace-only", "PROBE_UNMANAGED_SKILL_BODY")
        _skill(self.output / "shikigami-skills", "instance-workspace-probe", "PROBE_INSTANCE_SKILL_BODY")
        skill_config = self.output / "configs" / "shikigami" / "skills.toml"
        skill_config.parent.mkdir()
        skill_config.write_text(
            'schema_version=1\n[skills.instance-workspace-probe]\nenabled=true\nmode="managed_copy"\n',
            encoding="utf-8",
        )
        ShikigamiSkillMaterializer(self.output).synchronize(self.workspace)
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
[mcp_servers.onmyoji]
enabled = false
command = "unused"
''', encoding="utf-8")
        McpReconciliation(self.output).mark_synchronized()
        (self.output / "configs/onmyoji-system.toml").write_text(
            '[codex]\nexecutable=' + json.dumps(self.executable) + '\nmodel="probe"\nsandbox_mode="workspace-write"\nproject_directory='
            + json.dumps(str(self.workspace)) + "\nadditional_writable_directories=" + json.dumps([str(self.additional)]) + "\n",
            encoding="utf-8")
        (self.output / "configs/daemon/daemon.toml").write_text("[app_server]\nenabled=true\n", encoding="utf-8")
        (self.service / "config.toml").write_text(
            "schema_version=1\n[agent]\nturn_timeout_seconds=40\nmax_parallel_conversations=2\n", encoding="utf-8")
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
        gateway._app_client()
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
        policy = (self.gateway._app_sandbox_policy(self.new) if writable
                  else {"type": "readOnly", "networkAccess": False})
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
        assert (self.additional / "write.txt").exists() is writable, "A raiz adicional não respeitou a política de escrita"
        assert (self.old / "protected.txt").read_text(encoding="utf-8") == "UNCHANGED", "A pasta anterior permaneceu gravável"

    def _parallel_projects(self, owner):
        self.phase = "parallel"
        gateway = self.gateway
        conversations = []
        for marker, directory in (("BEFORE", self.old), ("AFTER", self.new)):
            project = gateway.store.projects.create(owner, f"Projeto {marker}", workspace=str(directory))
            conversation = gateway.store.web_create(owner, project_id=project["id"])["id"]
            conversations.append(conversation)
            text = f"PARALLEL_PROJECT_{marker}"
            if marker == "AFTER":
                text += " $instance-workspace-probe $project-workspace-probe"
            selection = web_skill_catalog(gateway).prepare(text, None, workspace=directory)
            gateway.store.web_submit(owner, conversation, str(uuid4()), text, resolve_skills=selection)
            gateway._wake_worker("web:" + conversation)
        try:
            deadline = time.monotonic() + 15
            assert all(event.wait(max(0, deadline - time.monotonic())) for event in self.parallel_arrived.values()), "Dois projetos não executaram em paralelo"
            for marker, other in (("BEFORE", "AFTER"), ("AFTER", "BEFORE")):
                body = next(body for body in self.provider.requests if f"PARALLEL_PROJECT_{marker}" in _texts(body))
                request = json.dumps(body)
                assert f"PROBE_PROJECT_{marker}" in request and f"PROBE_PROJECT_{other}" not in request, "Contexto trocado entre projetos"
                if marker == "AFTER":
                    assert "PROBE_INSTANCE_SKILL_BODY" in request and "PROBE_REPO_SKILL_BODY" in request, "As skills escolhidas não chegaram ao turno"
        finally:
            self.parallel_release.set()
        _wait_workers(gateway)
        for conversation in conversations:
            history = gateway.store.web_history(owner, conversation)["messages"]
            assert any(row["role"] == "assistant" for row in history), "Turno paralelo sem resposta no histórico"

    def _verify_directory_access(self):
        folder = self.output / "pasta-somente-leitura"
        folder.mkdir()
        settings = self.gateway.settings
        if os.name == "nt":
            identity = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"])
            sid = re.search(rb'"(S-1-[0-9-]+)"', identity)
            assert sid is not None, "O probe não identificou a conta do daemon."
            principal = "*" + sid[1].decode("ascii")
            subprocess.run(["icacls", str(folder), "/deny", principal + ":(WD,AD)"], check=True, capture_output=True)
        else:
            assert os.geteuid() != 0, "Execute o probe em Linux com uma conta sem privilégios."
            folder.chmod(0o555)
        try:
            assert validate_project_workspace(replace(settings, sandbox="read-only"), str(folder)) == folder
            try:
                validate_project_workspace(settings, str(folder))
            except WebConversationError as error:
                assert error.code == "project_workspace_unavailable"
            else:
                raise AssertionError("A validação aceitou escrita em uma pasta protegida.")
        finally:
            if os.name == "nt":
                subprocess.run(["icacls", str(folder), "/remove:d", principal], check=True, capture_output=True)
            else:
                folder.chmod(0o755)
        assert validate_project_workspace(settings, str(folder)) == folder

    def run(self) -> None:
        try:
            self._start()
            self._verify_directory_access()
            configuration = self.client.request("config/read", {"cwd": str(self.new)})["config"]
            assert configuration["model_reasoning_effort"] == "low", "Configuração local confiável ausente"
            catalogue = self.client.request("skills/list", {"cwds": [str(self.new)], "forceReload": True})["data"]
            names = {item["name"] for data in catalogue for item in data["skills"]}
            assert {"project-workspace-probe", "instance-workspace-probe"} <= names, "Skill local ou gerenciada ausente"
            assert "default-workspace-only" not in names, "A lista importou uma skill de outro workspace"
            owner, conversation, thread = self._goal_change()
            self._resume_after_restart_and_fork(owner, conversation, thread)
            self._parallel_projects(owner)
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
    print("Diretórios, configuração, skills, histórico, meta, concorrência e sandbox validados.")


if __name__ == "__main__":
    main()
