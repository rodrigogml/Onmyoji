"""Aplica a política versionada de exclusões da instância pelo painel."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def synchronize(revision: str) -> dict:
    """Lê o template de um commit conhecido e aplica as regras gerenciadas."""
    source = ROOT / "onmyoji-daemon" / "src"
    module = source / "onmyoji_daemon" / "gitignore_policy.py"
    if module.resolve() != module or not module.is_file():
        return {"ok": False, "message": "A política local do .gitignore está indisponível."}
    sys.path.insert(0, str(source))
    try:
        from onmyoji_daemon.gitignore_policy import (
            GitignorePolicyError, read_gitignore_template, synchronize_gitignore,
        )
    except ImportError:
        return {"ok": False, "message": "A política local do .gitignore está indisponível."}
    try:
        template = read_gitignore_template(ROOT, revision)
        changed = template is not None and synchronize_gitignore(ROOT, template=template)
    except GitignorePolicyError as error:
        return {"ok": False, "message": str(error)}
    except ImportError:
        return {"ok": False, "message": "A política local do .gitignore está indisponível."}
    return {"ok": True, "changed": changed}


def main() -> int:
    if len(sys.argv) != 2 or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", sys.argv[1]):
        return 2
    if sys.version_info < (3, 11):
        return 2
    result = synchronize(sys.argv[1])
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
