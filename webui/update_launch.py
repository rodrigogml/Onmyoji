"""Inicia o atualizador fora da árvore de processos do daemon."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    if len(sys.argv) != 3 or not re.fullmatch(r"[a-f0-9]{32}", sys.argv[2]):
        return 2
    worker = ROOT / "webui" / "update_worker.php"
    flags = 0
    kwargs = {}
    if os.name == "nt":
        flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                 | subprocess.CREATE_BREAKAWAY_FROM_JOB)
    else:
        kwargs["start_new_session"] = True
    environment = dict(os.environ)
    environment.pop("ONMYOJI_SUPERVISOR_PID", None)
    with open(os.devnull, "rb") as stdin, open(os.devnull, "ab") as output:
        subprocess.Popen([sys.argv[1], str(worker), sys.argv[2]], cwd=ROOT,
                         env=environment,
                         stdin=stdin, stdout=output, stderr=output,
                         close_fds=True, creationflags=flags, **kwargs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
