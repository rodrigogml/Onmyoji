"""Valida a migração real chamada pela atualização web em um checkout temporário."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from onmyoji_daemon.state_layout import LAYOUT_VERSION, SETUP_VERSION


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.name != "nt", reason="O adaptador de atualização testa o serviço Windows.")
def test_windows_update_entrypoint_migrates_state_without_a_service(tmp_path):
    instance = tmp_path / "Shikigami de Teste"
    adapter = instance / "webui/windows_update.py"
    adapter.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "webui/windows_update.py", adapter)
    shutil.copytree(ROOT / "onmyoji-daemon/src", instance / "onmyoji-daemon/src",
                    ignore=shutil.ignore_patterns("__pycache__"))
    old_state = instance / "configs/shikigami/skills-runtime.json"
    old_state.parent.mkdir(parents=True)
    payload = b'{"preservar": true}'
    old_state.write_bytes(payload)

    for action, expected in [
        ("inspect", {"ok": True, "status": "absent"}),
        ("check-control", {"ok": True, "status": "absent"}),
        ("migrate", {"ok": True}),
        ("migrate", {"ok": True}),
    ]:
        command = subprocess.run(
            [sys.executable, "-I", "-B", str(adapter), action],
            cwd=tmp_path, encoding="utf-8", capture_output=True, timeout=30, check=True,
        )
        assert json.loads(command.stdout) == expected, command.stderr

    new_state = instance / "state/shikigami/skills-runtime.json"
    assert new_state.read_bytes() == payload
    assert not old_state.exists()
    version = json.loads((instance / "state/onmyoji-state.json").read_text(encoding="utf-8"))
    assert version == {"layout_version": LAYOUT_VERSION, "setup_version": SETUP_VERSION}


def test_windows_update_entrypoint_rejects_additional_arguments(tmp_path):
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(ROOT / "webui/windows_update.py"), "stop", str(tmp_path)],
        cwd=tmp_path, encoding="utf-8", capture_output=True, timeout=10, check=True,
    )
    assert json.loads(result.stdout)["error"]["code"] == "invalid_action"
