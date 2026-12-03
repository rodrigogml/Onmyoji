"""Relatório local do Codex para o operador autenticado do portal."""
from __future__ import annotations

import os

from ..codex_app_server import CodexProtocolError
from ..codex_capabilities import CapabilitySet
from ..codex_cli_configuration import CodexCliConfigurationError, probe_executable
from ..codex_model_catalog import model_identifier
from ..setup_initial import APPROVALS, SANDBOXES, config_path, system_path


_SANDBOX_LABELS = {
    "read-only": "Somente leitura",
    "workspace-write": "Escrita no workspace",
    "danger-full-access": "Acesso total",
}
_RPC_TIMEOUT = 2


def _check(identifier, label, status, detail):
    return {"id": identifier, "label": label, "status": status, "detail": detail}


def _display_path(value):
    return value if isinstance(value, str) and 0 < len(value) <= 1024 and value.isprintable() else ""


def _read_app_server(client, epoch, method, params):
    try:
        result = client.request(method, params, timeout=_RPC_TIMEOUT, process_epoch=epoch)
    except CodexProtocolError:
        return {}
    return result if isinstance(result, dict) else {}


def _login_and_catalog_checks(client, epoch):
    if client is None:
        detail = "A verificação depende do App Server ativo."
        return [_check("login", "Login do Codex", "unknown", detail),
                _check("model-catalog", "Catálogo de modelos", "unknown", detail)]

    account_state = _read_app_server(client, epoch, "account/read", {"refreshToken": False})
    account = account_state.get("account")
    if isinstance(account, dict) and isinstance(account.get("type"), str) and account["type"]:
        login = _check("login", "Login do Codex", "ok", "O App Server reconhece uma conta autenticada.")
    elif "account" in account_state and account is None and account_state.get("requiresOpenaiAuth") is False:
        login = _check("login", "Login do Codex", "ok", "O provedor configurado não exige uma conta OpenAI.")
    elif "account" in account_state and account is None and account_state.get("requiresOpenaiAuth") is True:
        login = _check("login", "Login do Codex", "warning", "O Codex precisa de uma conta autenticada.")
    else:
        login = _check("login", "Login do Codex", "unknown", "O App Server não confirmou o estado de login.")

    catalog_state = _read_app_server(client, epoch, "model/list", {"limit": 1, "includeHidden": False})
    models = catalog_state.get("data")
    if not isinstance(models, list):
        catalog = _check("model-catalog", "Catálogo de modelos", "unknown", "O App Server não confirmou o catálogo de modelos.")
    elif any(isinstance(model, dict) and model.get("hidden") is not True and model_identifier(model) for model in models):
        catalog = _check("model-catalog", "Catálogo de modelos", "ok", "O App Server retornou um modelo disponível.")
    else:
        catalog = _check("model-catalog", "Catálogo de modelos", "warning", "A consulta não encontrou um modelo disponível.")
    return [login, catalog]


def _app_server_checks(gateway, executable, *, updating):
    client = gateway.app_server
    epoch = getattr(client, "process_epoch", None)
    running = client is not None and client.running()
    opened = getattr(client, "launch_executable", None)
    if updating:
        check = _check("app-server", "App Server", "warning", "O Codex está em atualização.")
    elif not running:
        check = _check("app-server", "App Server", "unknown", "O App Server está inativo. Ele inicia quando necessário.")
    elif opened != executable or client.state != "initialized" or not epoch:
        check = _check("app-server", "App Server", "warning", "Aguarde o App Server abrir o executável configurado.")
    else:
        check = _check("app-server", "App Server", "ok", "Conectado ao Gateway pelo transporte local stdio.")
    if running and (opened_path := _display_path(opened)):
        check["detail"] += f" O processo foi iniciado com {opened_path}."
    checks = [check, *_login_and_catalog_checks(client if check["status"] == "ok" else None, epoch)]
    if os.name != "nt":
        return checks

    if check["status"] != "ok":
        readiness = "A disponibilidade será consultada quando o App Server estiver ativo."
        status = "unknown"
    else:
        try:
            result = client.request("windowsSandbox/readiness", timeout=_RPC_TIMEOUT, process_epoch=epoch)
        except CodexProtocolError as error:
            readiness = ("O App Server em uso não oferece esta consulta." if error.rpc_code == -32601
                         else "O App Server não respondeu à verificação do sandbox do Windows.")
            status = "unknown"
        else:
            state = result.get("status") if isinstance(result, dict) else None
            state = state if isinstance(state, str) else ""
            status, readiness = {
                "ready": ("ok", "O sandbox do Windows está disponível."),
                "notConfigured": ("warning", "O sandbox do Windows precisa ser configurado no computador."),
                "updateRequired": ("warning", "O sandbox do Windows precisa ser atualizado no computador."),
            }.get(state, ("unknown", "O App Server não informou a disponibilidade do sandbox do Windows."))
    checks.append(_check("windows-sandbox", "Sandbox do Windows", status, readiness))
    return checks


def collect_diagnostics(gateway, data, *, updating=False):
    """Consulta fontes locais sem abrir sessão, iniciar turno ou expor respostas brutas."""
    settings = gateway.settings
    root = settings.root
    executable = str(data["executable"])
    path = _display_path(executable)
    location = f" A configuração aponta para {path}." if path else ""
    checks = []
    if updating:
        checks.append(_check("executable", "Executável", "unknown", "A verificação será retomada depois da atualização." + location))
    else:
        try:
            binary = probe_executable(root, executable, active=executable)
        except CodexCliConfigurationError:
            checks.append(_check("executable", "Executável", "error", "Não foi possível confirmar o executável configurado." + location))
        else:
            checks.append(_check("executable", "Executável", "ok", f"Codex CLI {binary['version']}." + location))
            capabilities = CapabilitySet.from_instance(root, binary["path"], settings.project)
            if capabilities.compatible:
                status, detail = "ok", "O executável corresponde a um relatório de compatibilidade local."
            elif capabilities.compatibility_reason == "report_missing":
                status, detail = "warning", "Este executável ainda não tem um relatório de compatibilidade. Alguns recursos avançados podem ficar indisponíveis."
            else:
                status, detail = "warning", "O relatório de compatibilidade local não se aplica ao executável atual."
            checks.append(_check("compatibility", "Compatibilidade", status, detail))

    files_ready = system_path(root).is_file() and config_path(root).is_file()
    checks.append(_check("configuration", "Configuração local", "ok" if files_ready else "warning",
                         "Os arquivos da instância e do Codex estão presentes." if files_ready else
                         "A configuração da instância ou do Codex ainda não foi publicada."))
    has_project = settings.project.is_dir()
    checks.append(_check("workspace", "Workspace", "ok" if has_project else "error",
                         "A pasta de trabalho está disponível." if has_project else "A pasta de trabalho configurada não está disponível."))
    mode, approval = settings.sandbox, settings.approval
    if mode not in SANDBOXES or approval not in APPROVALS:
        checks.append(_check("permissions", "Permissões do Gateway", "error", "O Gateway informa uma política de execução desconhecida."))
    elif mode != data["sandbox_mode"] or approval != data["approval_policy"]:
        checks.append(_check("permissions", "Permissões do Gateway", "warning", "As permissões do Gateway diferem da configuração salva."))
    else:
        approval_label = "Aprovação sob solicitação" if approval == "on-request" else "Nunca pedir aprovação"
        checks.append(_check("permissions", "Permissões do Gateway", "warning" if mode == "danger-full-access" else "ok",
                             f"{_SANDBOX_LABELS[mode]}. {approval_label}."))
    checks.extend(_app_server_checks(gateway, executable, updating=updating))
    return {"ok": True, "checks": checks}
