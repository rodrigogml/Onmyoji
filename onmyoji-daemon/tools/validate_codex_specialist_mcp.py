"""Exercita MCP stdio e delegação encadeada com o App Server real e provedor sintético em loopback."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from validate_codex_delegation import _message, _texts
from validate_codex_projects import ProjectProbe, ROOT, _wait_workers
from validate_codex_specialists import package
from onmyoji_daemon.web_conversations.service import _LocalServer


def _package(root: Path, slug: str):
    package(root, slug, "ROLE_" + slug.upper())
    schema = {"type": "object", "additionalProperties": False, "required": ["subject", "apply"],
              "properties": {"subject": {"type": "string"}, "apply": {"type": "boolean"}}}
    completed = {"type": "object", "additionalProperties": False, "required": ["status", "outcome"],
                 "properties": {"status": {"const": "completed"}, "outcome": {"const": "ok"}}}
    progress = {"type": "object", "additionalProperties": False, "required": ["status"],
                "properties": {"status": {"const": "continue"}}}
    output = {"type": "object", "additionalProperties": False, "required": ["summary", "result"],
              "properties": {"summary": {"type": "string"}, "result": {"anyOf": [completed, progress]}}}
    (root / slug / "input-schema.check.json").write_text(json.dumps(schema), encoding="utf-8")
    (root / slug / "output-schema.json").write_text(json.dumps(output), encoding="utf-8")


def _call(name, args, number):
    ident = f"specialist_{number}"
    return {"type": "function_call", "id": "fc_" + ident, "call_id": ident,
            "namespace": "mcp__onmyoji_specialists", "name": name, "arguments": json.dumps(args)}


class SpecialistProbe(ProjectProbe):
    """Conduz o fluxo público → Alpha global → Beta do projeto com dados sintéticos."""

    def _hold_response(self, body, number):
        if self.slow and "INPUT_BETA" in _texts(body):
            time.sleep(6)

    def _sandbox_output(self, body, number):
        prompt = _texts(body)
        outputs = [item for item in body["input"] if item["type"] == "function_call_output"]
        role = "beta" if "INPUT_BETA" in prompt else "alpha" if "INPUT_ALPHA" in prompt else "public"
        if role == "public" and "PROBE_PUBLIC_REQUEST" not in prompt:
            return [_message("PUBLIC_HISTORY_REPLY", f"msg_{number}")]
        alpha = {"source_id": "global", "specialist_id": "alpha"}
        beta = {"source_id": self.project_id, "specialist_id": "beta"}
        if role == "public":
            if not outputs:
                return [_call("list_specialists", {}, number)]
            if len(outputs) == 1:
                return [_call("get_specialist", alpha, number)]
            if len(outputs) in (2, 3):
                return [_call("call_specialist", {**alpha, "work_id": "check",
                             "inputs": {"subject": "INPUT_ALPHA", "apply": False}}, number)]
            return [_message("PROBE_PUBLIC_RESULT", f"msg_{number}")]
        if role == "alpha" and not outputs and prompt.count("INPUT_ALPHA") == 1:
            return [_call("call_specialist", {**beta, "work_id": "check",
                         "inputs": {"subject": "INPUT_BETA", "apply": False}}, number)]
        answer = {"summary": "DONE_" + role.upper(), "result": {"status": "completed", "outcome": "ok"}}
        if role == "alpha" and prompt.count("INPUT_ALPHA") == 1:
            answer = {"summary": "ALPHA_PROGRESS", "result": {"status": "continue"}}
        return [_message(json.dumps(answer), f"msg_{number}")]

    def verify_provider(self):
        expected = ["PUBLIC", "PUBLIC", "PUBLIC", "PUBLIC", "ALPHA", "BETA", "ALPHA", "PUBLIC", "ALPHA", "PUBLIC"]
        assert len(self.provider.requests) == len(expected), "A sequência de chamadas MCP ficou incompleta."
        for body, role in zip(self.provider.requests, expected, strict=True):
            contents = json.dumps(body)
            assert body["model"] == "probe" and "PROBE_PROJECT_AFTER" in contents
            assert [r for r in set(expected) if "ROLE_" + r in contents] == [role]
            tools = {tool.get("name"): tool for tool in body["tools"]}
            assert ("web_gateway" in tools) == (role == "PUBLIC")
            assert {tool["name"] for tool in tools["mcp__onmyoji_specialists"]["tools"]} == {
                "list_specialists", "get_specialist", "call_specialist"}
            if role != "PUBLIC":
                assert "PROBE_PUBLIC_REQUEST" not in contents and "PUBLIC_HISTORY" not in contents
                assert "INPUT_ALPHA" not in contents or role == "ALPHA"
                assert json.loads(_texts(body).splitlines()[-1]) == {"apply": False, "subject": "INPUT_" + role}

        def reply(index):
            outputs = [item["output"] for item in self.provider.requests[index]["input"]
                       if item["type"] == "function_call_output"]
            value = outputs[-1]
            return json.loads(value[value.index("{"):])

        assert [(s["source_id"], s["specialist_id"]) for s in reply(2)["specialists"]] == [
            ("global", "alpha"), (self.project_id, "beta")]
        details = reply(3)["works"][0]
        assert details["delegatable"] and details["input_schema"]["required"] == ["subject", "apply"]
        assert reply(6)["summary"] == "DONE_BETA" and reply(7)["summary"] == "ALPHA_PROGRESS"
        assert _texts(self.provider.requests[8]).count("INPUT_ALPHA") == 2
        assert reply(9).get("summary") == "DONE_ALPHA", reply(9)


def run(executable: str, scratch: Path, slow: bool):
    probe = SpecialistProbe(executable, scratch / "instance")
    probe.phase = "delegation"
    probe.slow = slow
    try:
        probe._start()
        with (probe.output / "configs/onmyoji-system.toml").open("a", encoding="utf-8") as stream:
            stream.write('\n[python]\nmode="global"\nexecutable=' + json.dumps(sys.executable) + "\n")
        gateway = probe.gateway
        gateway.identity = "ROLE_PUBLIC"
        gateway.settings = replace(gateway.settings, parallel=1)
        gateway.work.resize(1)
        _package(scratch / "global", "alpha")
        _package(probe.new / "catalog", "beta")
        with _LocalServer(gateway, True) as server:
            gateway._web_conversations = SimpleNamespace(server=server)
            server.specialists.save({"enabled": True, "roots": [str(scratch / "global")],
                                     "revision": server.specialists.settings()["revision"]})
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                owner = "a" * 64
                project = gateway.store.projects.create(owner, "Probe", workspace=str(probe.new),
                                                        specialists_folder="catalog")
                probe.project_id = project["id"]
                chat = gateway.store.web_create(owner, project_id=probe.project_id)["id"]
                for index, prompt in enumerate(("PUBLIC_HISTORY_INPUT", "PROBE_PUBLIC_REQUEST")):
                    gateway.store.web_submit(owner, chat, str(index) * 16, prompt)
                    gateway._wake_worker("web:" + chat)
                    _wait_workers(gateway)
                probe.verify_provider()
                history = gateway.store.web_history(owner, chat)["messages"]
                events = [row["interaction"] for row in history if row["role"] == "specialist_interaction"]
                assert [(e["phase"], e["specialist"]["specialist_id"]) for e in events] == [
                    ("request", "alpha"), ("request", "beta"), ("response", "beta"), ("response", "alpha"),
                    ("request", "alpha"), ("response", "alpha")
                ], [(r["role"], r.get("failure_code")) for r in history]
                assert all(event["payload"]["apply"] is False for event in events[:2])
                assert [e["payload"]["summary"] for e in events if e["phase"] == "response"] == [
                    "DONE_BETA", "ALPHA_PROGRESS", "DONE_ALPHA"]
                assert gateway.database.execute(
                    "SELECT COUNT(*),COUNT(DISTINCT thread) FROM web_delegation_calls").fetchone() == (3, 2)
                assert history[-1]["role"] == "assistant" and history[-1]["text"] == "PROBE_PUBLIC_RESULT"
                print("Catálogo, contratos, isolamento e delegação de dois níveis com uma vaga validados.")
            finally:
                server.shutdown()
                worker.join(2)
    finally:
        probe.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", default="codex")
    parser.add_argument("--slow", action="store_true", help="Simula uma espera de seis segundos no segundo nível.")
    args = parser.parse_args()
    executable = shutil.which(args.executable)
    if not executable:
        parser.error("Codex indisponível.")
    (ROOT / "tmp").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT / "tmp", prefix="specialist-mcp-") as folder:
        env = {key: os.environ[key] for key in ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "APPDATA",
                                                "PROGRAMFILES", "PROGRAMDATA", "LANG") if key in os.environ}
        env.update(HOME=folder, USERPROFILE=folder, TEMP=folder, TMP=folder, TMPDIR=folder,
                   HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost")
        with patch.dict(os.environ, env, clear=True):
            run(executable, Path(folder), args.slow)
