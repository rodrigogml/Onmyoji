"""Operações administrativas privadas de Tabelas de dados para a WebUI."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from ...state_layout import StateLayoutError
from ..configuration import McpConfiguration, McpConfigurationError, ProfileCatalogConflict, ProfileCatalogError
from ..reconciliation import McpReconciliationError
from .administration import SchemaAdministration
from .catalog import DataTablesError


SCHEMA_FIELDS = {"revision", "schema", "plan_revision"}
FIELDS = {
    "status": set(), "authoring": {"revision", "enabled"},
    "enable": SCHEMA_FIELDS, "disable": SCHEMA_FIELDS, "validate": SCHEMA_FIELDS,
    "apply": SCHEMA_FIELDS | {"confirm"},
}


def dispatch(config: McpConfiguration, action: str, form: dict) -> dict:
    """Recebe apenas identificadores e revisões. A fonte do plano é sempre a skill local."""
    if (action not in FIELDS or not isinstance(form, dict) or form.keys() - FIELDS[action]
            or not all(isinstance(value, str) and "\x00" not in value for value in form.values())):
        raise ProfileCatalogError("invalid_form", "Operação de tabelas inválida.")
    if action == "status":
        return SchemaAdministration(config).status()
    if not form.get("revision"):
        raise ProfileCatalogError("invalid_form", "Reabra o catálogo antes de continuar.")
    admin = SchemaAdministration(config, form["revision"])
    if action == "authoring":
        if form.get("enabled") not in {"0", "1"}:
            raise ProfileCatalogError("invalid_form", "Selecione a permissão de autoria de schemas.")
        return {"message": admin.set_authoring(form["enabled"] == "1")}
    identifier, plan = form.get("schema"), form.get("plan_revision")
    if not identifier or not plan:
        raise ProfileCatalogError("invalid_form", "Reabra os detalhes do schema antes de continuar.")
    if action == "validate":
        message = admin.validate(identifier, plan)
    elif action == "apply":
        if form.get("confirm", "").casefold() != "aplicar":
            raise ProfileCatalogError("confirmation_required", "Digite APLICAR para confirmar as migrações.")
        message = admin.apply(identifier, plan)
    else:
        message = admin.set_enabled(identifier, plan, action == "enable")
    return {"message": message}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("action", choices=FIELDS)
    args = parser.parse_args()
    try:
        result = {"ok": True, "data": dispatch(McpConfiguration(args.home), args.action, json.load(sys.stdin))}
    except ProfileCatalogConflict as error:
        result = {"ok": False, "error": {"code": "stale_revision", "message": str(error)}}
    except ProfileCatalogError as error:
        result = {"ok": False, "error": {"code": error.code, "message": str(error)}}
    except (DataTablesError, McpConfigurationError, StateLayoutError) as error:
        result = {"ok": False, "error": {"code": "invalid_schema" if isinstance(error, DataTablesError) else "invalid_config",
                                         "message": str(error)}}
    except (OSError, sqlite3.Error, McpReconciliationError, ValueError, TypeError, KeyError):
        result = {"ok": False, "error": {"code": "storage_unavailable",
                                         "message": "Não foi possível acessar as tabelas de dados. Confira as permissões da instância."}}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
