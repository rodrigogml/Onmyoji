#!/usr/bin/env python3
"""Contrato JSON local do assistente de instalação do Onmyōji."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "onmyoji-daemon" / "src"))

from onmyoji_daemon import setup_initial as setup

REQUEST_FIELDS = {
    "inspect": set(),
    "catalog": {"revision", "codex_id"},
    "complete": {"revision", "python_mode", "codex_id", "model", "effort", "sandbox", "approval"},
}
PUBLIC_ERRORS = {
    "invalid_configuration": "Revise os valores da configuração ou continue pelo setup no console.",
    "skill_state_failed": "O catálogo local de skills exige revisão pelo setup no console.",
    "state_migration_failed": "Não foi possível preparar o estado local. Continue pelo setup no console.",
    "system_configuration_failed": "Não foi possível salvar a instalação. Verifique a configuração pelo setup no console.",
}


def discovered_codex() -> dict[str, str]:
    """Vincula as escolhas a executáveis visíveis à conta que iniciou o servidor."""
    return {
        hashlib.sha256(os.fsencode(executable)).hexdigest(): executable
        for executable in setup.discover_codex_executables()
    }


def inspect(root: Path) -> dict[str, object]:
    status, revision, data, message = setup.web_setup_state(root)
    return {
        "ok": True,
        "status": status,
        "revision": revision,
        "identity": data["shikigami_identity"],
        "workspace": data["project_directory"],
        "python": {
            "executable": sys.executable,
            "version": ".".join(str(part) for part in sys.version_info[:3]),
            "isolated_available": importlib.util.find_spec("venv") is not None,
            "mode": data["python_mode"],
        },
        "codex": [{"id": identifier, "label": path} for identifier, path in discovered_codex().items()],
        "sandbox": {"selected": data["sandbox_mode"], "options": setup.SANDBOXES},
        "approval": {"selected": data["approval_policy"], "options": setup.APPROVALS},
        "message": message,
    }


def load_pending(root: Path, request: dict[str, str]) -> dict[str, object]:
    status, revision, data, message = setup.web_setup_state(root)
    if status == "installed":
        raise setup.InitialSetupError("already_installed", "A instalação já foi concluída.")
    if status == "terminal_required":
        raise setup.InitialSetupError(status, message)
    if request["revision"] != revision:
        raise setup.InitialSetupError("setup_changed", "A configuração mudou. Reabra a instalação para revisar os valores atuais.")
    executable = discovered_codex().get(request["codex_id"])
    if executable is None:
        raise setup.InitialSetupError("codex_unavailable", "Instale o Codex-CLI nesta conta ou selecione uma instalação detectada.")
    return {**data, "executable": executable}


def codex_catalog(root: Path, data: dict[str, object]) -> list[dict[str, object]]:
    authenticated, _ = setup.validate_codex_login(root, data)
    if not authenticated:
        raise setup.InitialSetupError(
            "codex_login_required",
            "Confirme o executável e faça login no Codex da instância pelo setup no console. Depois tente novamente.",
        )
    models, _ = setup.fetch_codex_model_catalog(root, str(data["executable"]))
    if not models:
        raise setup.InitialSetupError("codex_catalog_unavailable", "Não foi possível consultar os modelos do Codex nesta conta.")
    return models


def catalog(root: Path, request: dict[str, str]) -> dict[str, object]:
    data = load_pending(root, request)
    models = [
        {
            "id": setup.model_identifier(model),
            "label": model["displayName"] if isinstance(model.get("displayName"), str) and model["displayName"].strip()
            else setup.model_identifier(model),
            "efforts": setup.reasoning_efforts_for_model(model),
            "default_effort": setup.preferred_reasoning_effort(model),
        }
        for model in codex_catalog(root, data)
    ]
    chosen = next((model for model in models if model["id"] == data["model"]), models[0])
    effort = data["model_reasoning_effort"] if data["model_reasoning_effort"] in chosen["efforts"] else chosen["default_effort"]
    return {"ok": True, "models": models, "model": chosen["id"], "effort": effort}


def complete(root: Path, request: dict[str, str]) -> dict[str, object]:
    data = load_pending(root, request)
    mode = request["python_mode"]
    if mode not in {"isolated", "global"}:
        raise setup.InitialSetupError("invalid_request", "Escolha um modo Python válido.")
    available, _, _ = setup.validate_setup_python(Path(sys.executable), mode == "isolated")
    if not available:
        raise setup.InitialSetupError("python_unavailable", "Escolha um modo Python disponível ou prepare o runtime no console.")
    if request["sandbox"] not in setup.SANDBOXES or request["approval"] not in setup.APPROVALS:
        raise setup.InitialSetupError("invalid_request", "Revise o sandbox e a política de aprovação.")
    data.update(
        python_mode=mode,
        python_base_executable=sys.executable if mode == "isolated" else "",
        python_executable=sys.executable if mode == "global" else "",
        model=request["model"].strip(),
        model_reasoning_effort=request["effort"],
        sandbox_mode=request["sandbox"],
        approval_policy=request["approval"],
    )
    selected, _ = setup.check_catalog_selection(codex_catalog(root, data), data)
    if not selected:
        raise setup.InitialSetupError("invalid_model", "Selecione um modelo e um esforço disponíveis na conta atual.")
    valid, _ = setup.run_codex_model_check(root, data)
    if not valid:
        raise setup.InitialSetupError("model_validation_failed", "O Codex não concluiu o teste do modelo. Verifique a conta ou tente novamente.")
    profile = setup.current_execution_profile(data, setup.current_account()) if os.name != "nt" else None
    setup.complete_initial_installation(
        root, request["revision"], data, lambda path: setup.discover(path, describe_scripts=False), profile,
    )
    return {"ok": True, "status": "installed"}


def main() -> int:
    """Lê uma operação e produz uma única resposta JSON UTF-8."""
    try:
        action = sys.argv[1] if len(sys.argv) == 2 else ""
        if action not in REQUEST_FIELDS:
            raise ValueError("ação desconhecida")
        raw = sys.stdin.buffer.read(16_385)
        if len(raw) > 16_384:
            raise ValueError("solicitação muito longa")
        request = json.loads(raw.decode("utf-8"))
        if not isinstance(request, dict) or request.keys() != REQUEST_FIELDS[action] or any(
            not isinstance(value, str) or not value or len(value) > 256 for value in request.values()
        ):
            raise ValueError("campos inválidos")
    except (UnicodeError, ValueError):
        response = {"ok": False, "error": {"code": "invalid_request", "message": "Informe uma operação e os campos esperados."}}
    else:
        try:
            if action == "inspect":
                response = inspect(ROOT)
            elif action == "catalog":
                response = catalog(ROOT, request)
            else:
                response = complete(ROOT, request)
        except setup.InitialSetupError as error:
            response = {"ok": False, "error": {"code": error.code, "message": PUBLIC_ERRORS.get(error.code, str(error))}}
        except (OSError, ValueError, TypeError, AttributeError):
            response = {"ok": False, "error": {"code": "setup_failed", "message": "Não foi possível processar a configuração inicial. Confira a instância no console."}}
    sys.stdout.buffer.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
