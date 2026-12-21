"""Catálogos administrativos de PDF, OCR e Excel para a WebUI."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from ... import runtime
from ..configuration import McpConfiguration, ProfileCatalogConflict, profile_catalog_revision
from ..excel.config import configuration as excel
from ..reconciliation import McpReconciliationError
from . import configuration as documents
from . import installation
from .contracts import DocumentError, require
from .diagnostics import diagnose
from .paths import reject_links


LABELS = {"pdf": "PDF", "ocr": "OCR", "excel": "Excel"}
ACTIONS = ("status", "create", "edit", "enable", "disable", "remove", "limits", "diagnose", "install", "installation")
EXECUTABLES = {"pdf": ("ghostscript_path", "verapdf_path"), "ocr": ("tesseract_path",), "excel": ()}


def _template(root: Path, namespace: str) -> dict:
    profile = excel.profile_defaults(root) if namespace == "excel" else documents.profile_defaults(root, namespace)
    if namespace == "ocr":
        profile.update(rotate_pages=False, deskew=False)
    return {**profile, "enabled": False}


def _related_profiles(config: McpConfiguration, namespace: str) -> dict:
    """A indisponibilidade do outro catálogo não deve bloquear o uso independente de PDF ou OCR."""
    try:
        if namespace == "pdf":
            return config.ocr()["profiles"]
        if namespace == "ocr":
            return config.pdf()["profiles"]
    except (ValueError, OSError):
        return {}
    return {}


def _status(config: McpConfiguration, namespace: str, document: dict, revision: str) -> dict:
    profiles = document["profiles"]
    try:
        workspace = str(documents.workspace_for(config.root))
        template = _template(config.root, namespace)
        error = ""
    except (ValueError, OSError, RuntimeError):
        workspace, template = "", {}
        error = "Configure o diretório de trabalho do Codex em um workspace externo à instância para cadastrar perfis."
    related = _related_profiles(config, namespace)
    references = {}
    if namespace == "ocr":
        for name, profile in sorted(related.items()):
            if linked := profile.get("ocr_profile"):
                references.setdefault(linked, []).append(name)
    return {
        "revision": revision, "workspace": workspace, "workspace_error": error, "template": template,
        "suggested_name": "" if "default" in profiles else "default",
        "profiles": [{"name": name, **template, **profile} for name, profile in sorted(profiles.items())],
        "defaults": document["defaults"], "maximums": excel.MAXIMUMS if namespace == "excel" else documents.MAXIMUMS,
        "ocr_profiles": sorted(name for name, item in related.items() if item["enabled"]) if namespace == "pdf" else [],
        "ocr_references": references, "install_available": installation.available(namespace),
        "installation": installation.status(config.root), "runtime_mode": runtime.configuration(config.root)["mode"],
    }


def _number(value: str) -> int:
    require(bool(re.fullmatch(r"[0-9]{1,12}", value)), "invalid_number", "Informe um número inteiro positivo.")
    return int(value)


def _checkbox(form: dict, key: str) -> bool:
    value = form.get(key, "0")
    require(value in {"0", "1"}, "invalid_option", "Opção inválida no perfil.")
    return value == "1"


def _profile(config: McpConfiguration, namespace: str, form: dict, previous: dict | None) -> dict:
    defaults = _template(config.root, namespace)
    profile = {**defaults, **(previous or {})}
    for key in ("description", "work_directory"):
        profile[key] = form.get(key, "").strip()
    for key in ("readable_roots", "writable_roots"):
        profile[key] = [line.strip() for line in form.get(key, "").splitlines() if line.strip()]
    for key in EXECUTABLES[namespace]:
        choice = form.get(key, profile[key])
        require(choice in (defaults[key], profile[key]), "invalid_executable",
                "Use o executável padrão ou o caminho definido no perfil pelo setup local.")
        profile[key] = choice
    if namespace == "pdf":
        linked = form.get("ocr_profile", profile["ocr_profile"])
        if linked and linked != profile["ocr_profile"]:
            require(_related_profiles(config, namespace).get(linked, {}).get("enabled") is True,
                    "ocr_profile_unavailable", "Selecione um perfil OCR ativo ou escolha Nenhum.")
        profile["ocr_profile"] = linked
        profile["icc_profile_path"] = form.get("icc_profile_path", profile["icc_profile_path"]).strip()
    elif namespace == "ocr":
        profile["engine"] = form.get("engine", profile["engine"])
        profile["languages"] = [code for code in re.split(r"[,;\s]+", form.get("languages", "")) if code]
        profile["dpi"] = _number(form.get("dpi", ""))
        for key in ("rotate_pages", "deskew"):
            profile[key] = _checkbox(form, key)
        for key in ("tessdata_dir", "advanced_model_directory"):
            profile[key] = form.get(key, profile[key]).strip()
        tessdata = profile["tessdata_dir"]
        if tessdata and tessdata != (previous or {}).get("tessdata_dir"):
            path = Path(tessdata).expanduser()
            require(path.is_absolute() and not re.search(r"[&|<>^%!\r\n]", tessdata),
                    "invalid_path", "Informe o caminho absoluto da pasta de idiomas do Tesseract.")
            reject_links(path)
    else:
        for key in excel.POLICIES:
            profile[key] = _checkbox(form, key)
    return profile


def dispatch(config: McpConfiguration, namespace: str, action: str, form: dict) -> dict:
    """Valida a revisão antes da operação. Somente o envio explícito de um perfil prepara diretórios."""
    require(namespace in LABELS and action in ACTIONS and isinstance(form, dict)
            and all(isinstance(value, str) and "\x00" not in value for value in form.values()),
            "invalid_form", "Operação documental inválida.")
    if action == "installation":
        return {"installation": installation.status(config.root)}
    document = getattr(config, namespace)()
    revision = profile_catalog_revision(document)
    if action == "status":
        return _status(config, namespace, document, revision)
    if form.get("revision") != revision:
        raise ProfileCatalogConflict("Os perfis ou limites mudaram. Reabra a tela antes de continuar.")
    if action == "install":
        require(form.get("confirm") == "1", "confirmation_required", "Confirme a preparação das bibliotecas.")
        job = installation.start(config.root, namespace, form.get("tier", "base"), form.get("runtime_mode", ""))
        return {"installation": job, "message": job["message"]}

    name = form.get("name", "")
    profiles = document["profiles"]
    if action == "create":
        require(bool(re.fullmatch(r"[A-Za-z0-9_-]{1,100}", name)), "invalid_name",
                "Use até 100 letras, números, hífens ou sublinhados no nome do perfil.")
        require(name not in profiles, "profile_exists", "Já existe um perfil com esse nome.")
    elif action != "limits" and (action != "diagnose" or name):
        require(name in profiles, "profile_unavailable", "Perfil indisponível. Atualize a lista e tente novamente.")

    label = LABELS[namespace]
    prepare = None
    if action == "diagnose":
        return diagnose(config, namespace, profiles.get(name))
    if action == "limits":
        document["defaults"] = {key: _number(form.get(key, "")) for key in document["defaults"]}
        message = f"Limites e retenção de {label} atualizados."
    elif action == "remove":
        require(form.get("confirm", "").casefold() == "remover", "confirmation_required", "Digite REMOVER para confirmar.")
        del profiles[name]
        message = "Perfil removido. Os documentos e resultados foram preservados."
    elif action in {"enable", "disable"}:
        profiles[name]["enabled"] = action == "enable"
        prepare = name if action == "enable" else None
        message = f"Perfil {label} " + ("ativado." if action == "enable" else "inativado.")
    else:
        profiles[name] = _profile(config, namespace, form, profiles.get(name))
        prepare = name
        message = f"Perfil {label} " + ("salvo como inativo." if action == "create" else "atualizado.")
    getattr(config, "save_" + namespace)(document, expected_revision=revision, prepare_profile=prepare)
    return {"message": message}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("operation", choices=[f"{namespace}:{action}" for namespace in LABELS for action in ACTIONS])
    args = parser.parse_args()
    namespace, action = args.operation.split(":")
    try:
        data = dispatch(McpConfiguration(args.home), namespace, action, json.load(sys.stdin))
        result = {"ok": True, "data": data}
    except ProfileCatalogConflict as error:
        result = {"ok": False, "error": {"code": "stale_revision", "message": str(error)}}
    except DocumentError as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except ValueError as error:
        result = {"ok": False, "error": {"code": "invalid_config", "message": str(error)}}
    except (McpReconciliationError, OSError, RuntimeError, ImportError, KeyError, TypeError):
        result = {"ok": False, "error": {"code": "config_unavailable",
                  "message": f"Não foi possível acessar a configuração de {LABELS[namespace]}. Confira o workspace e as permissões."}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
