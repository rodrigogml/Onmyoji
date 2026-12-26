"""Interface JSON do painel de manutenção. Funciona sem o daemon e sem o SDK MCP."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from . import management, python_environment as environment, runtime
from .mcp import runtime as mcp
from .mcp.configuration import profile_catalog_revision
from .mcp.document_processing import installation
from .mcp.document_processing.contracts import DocumentError, require
from .mcp.document_processing.paths import reject_links
from .mcp.ocr import runtime as ocr
from .mcp.reconciliation import McpReconciliationError
from .python_components import OPERATIONS, PYTHON_COMPONENTS, package_name, specifications


def _snapshot(settings: environment.Selection, requirements=()) -> tuple[dict, dict]:
    executable = settings.executable
    if settings.isolated:
        reject_links(runtime.venv_path(settings.root))
        reject_links(executable.parent)
    exists = bool(executable and executable.is_file())
    details = environment.probe(executable, requirements) or {}
    base = Path(settings.configured).expanduser() if settings.configured else None
    creating = settings.isolated and not exists
    issue = None
    allowed = environment.operation_allowed(settings.root)
    if not allowed:
        issue = "Abra o painel com a conta operacional da instância para fazer a manutenção."
    elif creating:
        source = environment.probe(base) or {}
        if not (source.get("supported") and source.get("venv") and source.get("ensurepip")):
            issue = "Escolha um Python-base 3.11 ou superior com venv e ensurepip."
        elif not os.access(executable.parents[1] if executable.parents[1].exists() else settings.root, os.W_OK | os.X_OK):
            issue = "A conta do painel não pode criar o ambiente isolado."
    elif not details.get("supported"):
        issue = "O interpretador selecionado não está disponível ou é anterior ao Python 3.11. Escolha outra instalação."
    elif settings.isolated and (not details["virtual"] or Path(details["prefix"]).resolve() != runtime.venv_path(settings.root)):
        issue = "O Python encontrado não pertence ao ambiente isolado desta instância. A preparação foi bloqueada."
    elif not details["writable"]:
        issue = "A conta do painel não pode gravar nesse Python. Escolha o ambiente isolado ou uma instalação com acesso de escrita."
    elif not details["pip"] and not details["ensurepip"]:
        issue = "Este Python não possui pip nem ensurepip. Escolha outra instalação."
    available = []
    if not issue:
        if details and not details["pip"]:
            available = ["pip"]
        else:
            available = [key for key in OPERATIONS if key != "pip" and (key != "venv" or creating)
                         and (key != "excel" or os.name == "nt")]
    return {
        "revision": settings.revision, "mode": settings.config["mode"], "configured": settings.configured,
        "executable": str(executable or ""), "version": details.get("version"),
        "base": details.get("base") if settings.isolated else None, "creating": creating,
        "pip": details.get("pip"), "writable": details.get("writable"),
        "issue": issue, "actions": available, "can_select": allowed,
    }, details


def _packages(groups, details):
    remaining = dict(details.get("installed", {}))
    catalog = {name: (group, consumers) for name, group, consumers in PYTHON_COMPONENTS
               if name != "pywin32" or os.name == "nt"}
    specs = {}
    for group, requirements in groups.items():
        for requirement in requirements:
            name = package_name(requirement)
            catalog.setdefault(name, (OPERATIONS[group], OPERATIONS[group]))
            specs.setdefault(name, {}).setdefault(requirement, []).append(group)
    rows = []
    for name, (group, consumers) in catalog.items():
        version = remaining.pop(re.sub("[-_.]+", "-", name).lower(), (None, None))[1]
        rules = specs.get(name, {})
        matches = [details.get("matches", {}).get(rule) for rule in rules]
        if not details:
            state = "unknown"
        elif not version:
            state = "missing"
        elif False in matches:
            state = "incompatible"
        elif None in matches:
            state = "unknown"
        else:
            state = "ready"
        rows.append({"name": name, "version": version, "group": group, "consumers": consumers,
                     "state": state, "optional": group == "OCR avançado",
                     "rules": [{"requirement": rule, "groups": [OPERATIONS[key] for key in keys],
                                "match": details.get("matches", {}).get(rule)} for rule, keys in rules.items()]})
    return rows, sorted(remaining.values(), key=lambda row: row[0].casefold())


def _coverage(groups: dict, details: dict) -> dict:
    """Cada grupo considera os próprios limites e os pré-requisitos que instala."""
    if not details:
        return {}
    targets = {key: [key] for key in groups}
    targets["all"] = ["daemon", "mcp", "documents"]
    for target in ("documents", "cpu", "gpu"):
        targets[target] = ["mcp", target]
    result = {}
    for target, sources in targets.items():
        requirements = {rule for source in sources for rule in groups[source]}
        names = {package_name(rule) for rule in requirements}
        pending = {package_name(rule) for rule in requirements if not details["matches"].get(rule)}
        result[target] = {"total": len(names), "ready": len(names - pending)}
    return result


def overview(root: Path) -> dict:
    settings = environment.selection(root)
    groups = specifications()
    snapshot, details = _snapshot(settings, sorted({r for rules in groups.values() for r in rules}))
    rows, other = _packages(groups, details)
    return {**snapshot, "packages": rows, "other": other[:1500], "other_count": len(other),
            "coverage": _coverage(groups, details),
            "installation": installation.status(root, current_runtime=profile_catalog_revision(settings.config))}


def diagnose(root: Path, settings: environment.Selection) -> list[dict]:
    groups = specifications()
    snapshot, details = _snapshot(settings, sorted({rule for values in groups.values() for rule in values}))
    checks = []

    def check(label, ok, good, pending, *, optional=False, target=None):
        checks.append({"label": label, "ok": bool(ok), "optional": optional,
                       "target": target if not ok and target in snapshot["actions"] else None,
                       "detail": good if ok else pending})

    check("Interpretador", details.get("supported"), f"Python {snapshot['version']}",
          "Crie o ambiente isolado ou selecione um Python 3.11 ou superior.", target="venv")
    check("Permissão de instalação", not snapshot["issue"], "Destino disponível para manutenção.",
          snapshot["issue"])
    check("Instalador pip", details.get("pip"), "Disponível no Python selecionado.",
          "Prepare o pip ou confira a instalação do interpretador.", target="pip")
    executable = settings.executable
    if details.get("supported"):
        check("Daemon", management.runtime_ready(root), "Dependências de inicialização validadas.",
              "Prepare os componentes do daemon.", target="daemon")
        push = _check(runtime._python_code(executable, management.WEB_PUSH_PROBE))
        check("Notificações Web Push", push, "Transporte e identificação do servidor disponíveis.",
              "Prepare o Web Push para receber avisos em segundo plano.", optional=True, target="push")
        check("Base MCP", mcp.mcp_runtime_ready(root), "Bibliotecas das integrações validadas.",
              "Prepare as bibliotecas da base MCP.", target="mcp")
        for target in ("documents", "excel"):
            if target not in groups:
                continue
            missing = [package_name(rule) for rule in groups[target] if not details["matches"].get(rule)]
            check(OPERATIONS[target], not missing, "Versões das bibliotecas verificadas.",
                  "Confira " + ", ".join(missing) + " na aba Bibliotecas.", optional=True, target=target)
        if details.get("pip"):
            check("Compatibilidade das bibliotecas", _check(runtime._pip_command(executable, ["check"])),
                  "O pip não encontrou conflitos entre dependências.",
                  "O pip não confirmou a compatibilidade. Confira as versões em Bibliotecas.")
    for label, name in [("Tesseract", "tesseract"), ("Ghostscript", "gswin64c" if os.name == "nt" else "gs"),
                        ("veraPDF", "verapdf")]:
        check(label, ocr.command_path(name), "Executável encontrado no ambiente padrão.",
              "Executável nativo ausente no ambiente padrão. Confira o perfil de documentos.", optional=True)
    check("Modelos do OCR avançado", (ocr.model_directory(root) / "prepared.json").is_file(),
          "Preparação registrada na instância.", "Escolha CPU ou GPU NVIDIA se precisar do OCR avançado.", optional=True)
    return checks


def _check(command):
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=10, env=runtime._environment(), check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def dispatch(root: Path, action: str, payload: dict) -> dict:
    fields = {
        "status": set(), "installation": set(), "diagnose": set(), "discover": set(),
        "select": {"mode", "candidate", "revision", "confirm", "global_ack"},
        "prepare": {"target", "revision", "confirm", "global_ack"},
    }
    require(isinstance(payload, dict) and action in fields and set(payload) <= fields[action],
            "invalid_request", "Solicitação de manutenção inválida.")
    if action == "installation":
        return {"installation": installation.status(root)}
    if action == "status":
        return overview(root)
    settings = environment.selection(root)
    if action == "discover":
        return {"candidates": environment.discover(settings), "revision": settings.revision}
    if action == "diagnose":
        return {"checks": diagnose(root, settings), "revision": settings.revision}

    revision = payload.get("revision")
    require(all(isinstance(payload.get(field), str) for field in fields[action] - {"confirm", "global_ack"}),
            "invalid_request", "Informe o ambiente e a operação desejada.")
    settings.check(revision)
    global_mode = payload.get("mode") == "global" if action == "select" else not settings.isolated
    require(payload.get("confirm") is True and (not global_mode or payload.get("global_ack") is True),
            "confirmation_required", "Confirme a alteração e o destino da manutenção.")
    if action == "select":
        environment.configure(root, revision, payload["mode"], payload["candidate"])
        return {"saved": True}
    target = payload["target"]
    require(target in OPERATIONS, "invalid_request", "Componente de manutenção inválido.")
    snapshot, _ = _snapshot(settings)
    require(target in snapshot["actions"], "unavailable",
            snapshot["issue"] or "A preparação está indisponível neste ambiente. Atualize o diagnóstico.")
    job = installation.start(root, "python", target, settings.config["mode"],
                             expected_runtime=profile_catalog_revision(settings.config))
    return {"installation": job}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("action")
    args = parser.parse_args()
    code, message = "unavailable", "Não foi possível consultar o ambiente. Confira a configuração do Python e as permissões da instância."
    try:
        raw = sys.stdin.buffer.read(4097)
        require(len(raw) <= 4096, "invalid_request", "Solicitação de manutenção muito grande.")
        payload = json.loads(raw)
        result = dispatch(args.home.resolve(), args.action, payload)
        print(json.dumps({"ok": True, "data": result}, allow_nan=False))
        return 0
    except DocumentError as error:
        code, message = error.code, str(error)
    except McpReconciliationError:
        code, message = "configuration_busy", "A configuração dos serviços está em uso. Tente novamente."
    except json.JSONDecodeError:
        code, message = "invalid_request", "Dados da solicitação inválidos."
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        pass
    print(json.dumps({"ok": False, "error": {"code": code, "message": message}}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
