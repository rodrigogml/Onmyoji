"""Encerramento de descendentes depois da morte inesperada do serviço."""
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from onmyoji_daemon.supervision.component.process_group import ServiceProcessGroup


def alive(pid):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x100000, False, pid)
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        stat = Path(f"/proc/{pid}/stat")
        return not stat.exists() or stat.read_text().split(") ", 1)[1].split()[0] != "Z"
    except ProcessLookupError:
        return False


@pytest.mark.parametrize("allow_breakaway", [False, pytest.param(True, marks=pytest.mark.skipif(
    os.name != "nt", reason="O destacamento explícito do Job é específico do Windows.",
))])
def test_containment_removes_child_after_wrapper_crash(tmp_path, allow_breakaway):
    """A queda encerra os filhos comuns e preserva a operação destacada do painel."""
    script = tmp_path / "wrapper.py"
    activate, child_pid = tmp_path / "activate", tmp_path / "child.pid"
    release, completed = tmp_path / "release", tmp_path / "completed"
    script.write_text('''import pathlib,subprocess,sys,time
activate,pidfile,release,completed=map(pathlib.Path,sys.argv[1:5])
while not activate.exists(): time.sleep(0.01)
child=subprocess.Popen([sys.executable,"-B","-c","import time;time.sleep(60)"])
if sys.argv[5] == "True":
    worker = """
import pathlib,sys,time
release,completed=map(pathlib.Path,sys.argv[1:])
deadline=time.monotonic()+10
while not release.exists() and time.monotonic() < deadline: time.sleep(0.01)
if release.exists(): completed.touch()
"""
    subprocess.Popen([sys.executable,"-B","-c",worker,str(release),str(completed)],
                     creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB)
pidfile.write_text(str(child.pid))
time.sleep(60)
''', encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-B", str(script), str(activate), str(child_pid), str(release), str(completed), str(allow_breakaway)],
        start_new_session=os.name != "nt", creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    group = None
    try:
        group = ServiceProcessGroup(process, allow_breakaway=allow_breakaway)
        activate.touch()
        deadline = time.monotonic() + 5
        while not child_pid.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert child_pid.exists()
        pid = int(child_pid.read_text())
        assert alive(pid)
        process.kill()
        process.wait(5)
        group.close()
        group = None
        assert not alive(pid)
        if allow_breakaway:
            release.touch()
            deadline = time.monotonic() + 5
            while not completed.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert completed.exists()
    finally:
        if group:
            group.close()
        if process.poll() is None:
            process.kill()
            process.wait(5)
