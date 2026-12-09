"""Edita a checagem de entrada pelo painel com as mesmas regras do configurador."""
from __future__ import annotations

import json
import re

from ...agent_notification.monitor import EXECUTION_FIELDS, FULL_TURN, RESTRICTED_TURN, WEB_CHANNELS, monitor_rpc, web_recipient
from ...rpc import RpcError, call
from .contracts import EmailError, require
from .monitor_filter import validate_filter
from .retention import KEEP, validate_retention
from .scheduling import interval_seconds, schedule_id


def _gateway_options(root):
    try:
        return monitor_rpc(root, "options", {})
    except (OSError, ValueError, RpcError):
        return {}


def monitor_editor(config, name, document, revision):
    """Carrega apenas os campos e as opções necessários para editar uma conta."""
    from ...supervisor import endpoint

    accounts = document["accounts"]
    account = accounts[name]
    require(bool(account.get("incoming")), "incoming_required", "Configure o recebimento IMAP ou POP3 para usar a checagem automática.")
    options = _gateway_options(config.root)
    monitoring = {key: value for key, value in account.get("monitoring", {}).items() if key != "activated_at"}
    channel = monitoring.get("response_channel", {})
    if channel.get("type") in WEB_CHANNELS:
        monitoring["response_channel"] = {key: value for key, value in channel.items() if key != "value"}
    status = {}
    try:
        address = endpoint(config.root)
        scheduler = call(*address, "status", {"service": "task-scheduler"})
        status["scheduler_running"] = scheduler.get("state") == "running"
        if status["scheduler_running"]:
            try:
                status["next_run_at"] = call(*address, "task.get", {"id": schedule_id(name)}).get("next_run_at")
            except RpcError:
                pass  # A primeira ativação ainda pode aguardar a leitura do agendador.
        gateway = call(*address, "notification.status", {})
        managed = "execution" in monitoring or monitoring.get("turn_access") == FULL_TURN or monitoring.get("retention", KEEP) != KEEP
        status["ingress_enabled"] = (gateway.get("email_monitor_enabled", gateway.get("enabled"))
                                     if managed else gateway.get("enabled")) is True
    except (OSError, ValueError, RpcError):
        pass
    try:
        recipient = web_recipient(config.root)["username"]
    except RpcError:
        recipient = None
    return {"name": name, "revision": revision, "account_enabled": account["enabled"], "monitoring": monitoring,
            "smtp_accounts": sorted(key for key, item in accounts.items() if item.get("enabled") and item.get("smtp")),
            "web_recipient": recipient, "web_conversations": [{"id": item["id"], "title": item["title"]}
                for item in options.get("web_conversations", []) if not item.get("archived") and not item.get("sync_pending")],
            "models": options.get("models", []), "defaults": options.get("defaults", {}), "status": status}


def monitoring_from_form(root, accounts, account, form):
    """Valida campos do diálogo e resolve o proprietário Web no servidor."""
    require(bool(account.get("incoming")), "incoming_required", "Configure o recebimento IMAP ou POP3 para usar a checagem automática.")
    require(form.get("enabled") in ("0", "1"), "invalid_monitoring", "Selecione o estado da checagem automática.")
    enabled = form["enabled"] == "1"
    require(not enabled or account["enabled"], "account_inactive", "Ative a conta de e-mail antes de habilitar a checagem.")
    interval = form.get("interval", "")
    interval_seconds(interval)
    instructions = form.get("instructions", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    require(len(instructions) <= 10000 and all(ord(char) >= 32 and ord(char) != 127 or char in "\t\n" for char in instructions)
            and (bool(instructions) or not enabled), "invalid_monitoring", "Informe as instruções da checagem com até 10.000 caracteres.")
    policy = form.get("thread_policy")
    require(policy in ("new", "reuse"), "invalid_monitoring", "Selecione uma política de thread.")
    try:
        rules = json.loads(form.get("filter_rules", "[]"))
    except (ValueError, RecursionError) as error:
        raise EmailError("invalid_filter", "Confira as exceções do filtro de entrada.") from error
    filters = {"default": form.get("filter_default"), "rules": rules}
    validate_filter(filters)

    previous = account.get("monitoring", {})
    retention = previous.get("retention", KEEP)
    if "retention_mode" in form:
        retention = {"mode": form["retention_mode"]}
        if retention["mode"] == "after_days":
            days = form.get("retention_days", "")
            require(isinstance(days, str) and re.fullmatch(r"[0-9]{1,5}", days) is not None,
                    "invalid_retention", "Informe o prazo de retenção em dias.")
            retention["days"] = int(days)
        validate_retention(retention)
    turn_access = form.get("turn_access", previous.get("turn_access", RESTRICTED_TURN))
    require(turn_access in (RESTRICTED_TURN, FULL_TURN), "invalid_monitoring", "Selecione o acesso do turno da checagem.")
    execution = {field: form[field] for field in EXECUTION_FIELDS if form.get(field)}
    kind = form.get("channel_type")
    require(kind in ("telegram", "email", "web_new", "web_existing"), "invalid_destination", "Selecione o destino da resposta.")
    channel = {"type": kind}
    if kind in WEB_CHANNELS:
        try:
            channel["value"] = web_recipient(root)["id"]
        except RpcError as error:
            saved_channel = previous.get("response_channel", {})
            if enabled or saved_channel.get("type") != kind:
                raise EmailError(error.code, str(error)) from error
            channel["value"] = saved_channel["value"]
        if kind == "web_existing":
            channel["conversation"] = form.get("conversation", "")
            require(not enabled or bool(channel["conversation"]), "invalid_destination", "Selecione uma conversa Web.")
    else:
        channel["value"] = form.get("destination", "")
        require(not enabled or bool(channel["value"]), "invalid_destination", "Informe o destino da resposta.")
        if kind == "email":
            require(not enabled or re.fullmatch(r"[^\s<>@]+@[^\s<>@]+", channel["value"]) is not None, "invalid_destination",
                    "Informe um endereço válido para receber a resposta.")
            smtp = accounts.get(form.get("smtp_account"), {})
            require(not enabled or bool(smtp.get("smtp") and smtp.get("enabled")), "smtp_required",
                    "Selecione uma conta SMTP ativa para enviar a resposta.")
            channel.update(account=form.get("smtp_account", ""), subject=form.get("subject", ""))
            require(not enabled or bool(channel["subject"]), "invalid_destination", "Informe o assunto da resposta por e-mail.")
    check_execution = bool(execution) and execution != previous.get("execution", {})
    check_conversation = kind == "web_existing" and bool(channel["conversation"]) and (
        channel != previous.get("response_channel", {}) or enabled and not previous.get("enabled"))
    if check_execution or check_conversation:
        options = _gateway_options(root)
        if check_conversation:
            require(any(item["id"] == channel["conversation"] and not item.get("archived") and not item.get("sync_pending")
                        for item in options.get("web_conversations", [])), "invalid_destination", "Escolha uma conversa Web ativa da lista.")
        if check_execution:
            models = {item["id"]: item for item in options.get("models", [])}
            require(bool(models), "model_catalog_unavailable", "O catálogo de modelos está indisponível. Reabra a checagem ou use os padrões da instância.")
            model = models.get(execution.get("model", options.get("defaults", {}).get("model")))
            require(model is not None, "invalid_model", "Selecione um modelo disponível.")
            require("reasoning_effort" not in execution or execution["reasoning_effort"] in model["reasoning_efforts"],
                    "invalid_model", "Selecione um esforço de raciocínio compatível com o modelo.")
            speeds = {item["id"] for item in model["service_tiers"]} | {"default"}
            require("service_tier" not in execution or execution["service_tier"] in speeds, "invalid_model",
                    "Selecione uma velocidade compatível com o modelo.")
    return {"enabled": enabled, "interval": interval, "instructions": instructions, "thread_policy": policy,
            "filter": filters, "execution": execution, "response_channel": channel, "turn_access": turn_access,
            "retention": retention}
