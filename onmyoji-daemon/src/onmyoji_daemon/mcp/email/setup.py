"""Menus de contas de e-mail usando a interface comum do setup MCP."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import tomllib

from ...agent_notification.monitor import FULL_TURN, RESTRICTED_TURN, monitor_rpc
from ...rpc import RpcError
from .contracts import EmailError, digest
from .monitor_filter import FILTER_FIELDS, FILTER_POLICIES, validate_filter
from .scheduling import interval_seconds
from .oauth import EmailOAuth
from ..callback_client import invoke_oauth
from ..runtime import mcp_runtime_python
from setupOnmyoji import vault_entry_path


def run_admin(config, ui, name, action, connection="incoming"):
    """Instala dependências somente no ambiente MCP e herda o terminal do setup."""
    ui.note(ui.ensure_mcp_runtime(config.root))
    source = str(Path(__file__).resolve().parents[3])
    environment = {**os.environ, "PYTHONPATH": source, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    command = [str(mcp_runtime_python(config.root)), "-B", "-m", "onmyoji_daemon.mcp.email.admin", "--onmyoji-root", str(config.root), "--account", name, "--action", action, "--connection", connection]
    completed = subprocess.run(command, env=environment, check=False)
    ui.result(completed.returncode == 0, "Operação de e-mail concluída." if completed.returncode == 0 else "Operação de e-mail não concluída.")


def run_monitor_admin(config, ui, name, *, rebaseline=False, preview=None):
    """Executa a manutenção da checagem pelo runtime MCP."""
    ui.note(ui.ensure_mcp_runtime(config.root))
    source = str(Path(__file__).resolve().parents[3])
    environment = {**os.environ, "PYTHONPATH": source, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    command = [str(mcp_runtime_python(config.root)), "-B", "-m", "onmyoji_daemon.mcp.email.monitor", "--onmyoji-root", str(config.root), "--account", name]
    if preview is not None:
        command.extend(("--preview", preview))
        ui.note("A amostra é avaliada sem entrega. Ela disponibiliza somente os metadados dos anexos.")
    else:
        command.append("--rebaseline" if rebaseline else "--status")
    completed = subprocess.run(command, env=environment, check=False)
    ui.result(completed.returncode == 0, "Estado da checagem consultado." if completed.returncode == 0 else "Não foi possível consultar a checagem.")


def edit_endpoint(config, ui, current, kind, account_name, reuse_auth=None):
    value = copy.deepcopy(current or {})
    protocols = {"IMAP": "imap", "POP3": "pop3"} if kind == "incoming" else {"SMTP": "smtp"}
    selected = ui.flow_choice("Protocolo", list(protocols), next((label for label, code in protocols.items() if code == value.get("protocol")), next(iter(protocols))))
    if not selected: return None
    protocol = protocols[selected]
    host = ui.ask("Servidor", value.get("host", ""), True)
    security = ui.flow_choice("Transporte", ["TLS direto", "STARTTLS obrigatório"], "TLS direto" if value.get("security", "tls") == "tls" else "STARTTLS obrigatório")
    if not host or not security: return None
    security = "tls" if security == "TLS direto" else "starttls"
    default_port = {("imap", "tls"): 993, ("imap", "starttls"): 143, ("pop3", "tls"): 995, ("pop3", "starttls"): 110, ("smtp", "tls"): 465, ("smtp", "starttls"): 587}[protocol, security]
    port = ui.ask("Porta", str(value.get("port", default_port)), True)
    username = ui.ask("Login da caixa (pode diferir do endereço)", value.get("username", ""), True)
    if not port or not username: return None
    if reuse_auth is not None:
        return {"protocol": protocol, "host": host, "port": int(port), "security": security, "username": username, "auth": copy.deepcopy(reuse_auth)}
    default_auth = "OAuth2 Google" if value.get("auth", {}).get("provider") == "google" else "OAuth2 Microsoft" if value.get("auth", {}).get("provider") == "microsoft" else "Senha ou senha de aplicativo"
    mode = ui.flow_choice("Autenticação", ["Senha ou senha de aplicativo", "OAuth2 Google", "OAuth2 Microsoft"], default_auth)
    if not mode: return None
    auth = value.get("auth", {})
    vault = ui.select("Perfil de vault MCP", config.vault_profile_names(), auth.get("credential_profile", ""))
    if not vault: return None
    definition = "Incoming" if kind == "incoming" else "SMTP"
    entry = ui.ask("Entrada KeePass dedicada", auth.get("credential_entry_path", vault_entry_path(config.root, "MCP", "Email", account_name, definition)), True)
    if not entry: return None
    if mode == "Senha ou senha de aplicativo":
        credential = ui.configure_vault_entry_fields(config, vault, entry, "E-mail", [("password_field", "Senha ou senha de aplicativo", "password")])
        if credential is None: return None
        auth = {"mode": "password", "credential_profile": vault, "credential_entry_path": credential[0], **credential[1]}
    else:
        provider = "google" if mode == "OAuth2 Google" else "microsoft"
        local_callback = "Local (navegador nesta máquina)"
        remote_callback = "Serviço de Callbacks (HTTPS público)"
        callback = ui.flow_choice("Callback OAuth", [local_callback, remote_callback], local_callback)
        if not callback: return None
        client_type = ui.flow_choice("Tipo do cliente cadastrado no provedor", ["Público / Desktop", "Confidencial / Web"], "Confidencial / Web" if callback == remote_callback else "Público / Desktop")
        if not client_type: return None
        ui.note("Use entrada dedicada: Client ID em username e Client Secret em password. As notas são reservadas ao estado OAuth.")
        fields = [("client_id_field", "Client ID", "username")]
        if client_type == "Confidencial / Web": fields.append(("client_secret_field", "Client Secret", "password"))
        credential = ui.configure_vault_entry_fields(config, vault, entry, "OAuth de e-mail", fields)
        if credential is None: return None
        if credential[1].get("client_id_field") != "username" or credential[1].get("client_secret_field", "password") != "password":
            raise EmailError("invalid_credential_fields", "Use username para Client ID e password para Client Secret.")
        from ..credentials import KeePassCredentialResolver
        client_id = KeePassCredentialResolver(config.root).resolve(vault, credential[0], "username")
        auth = {"mode": "oauth2", "credential_profile": vault, "credential_entry_path": credential[0], "provider": provider,
                "client_id": client_id, "client_type": "public" if client_type == "Público / Desktop" else "confidential", "client_secret_field": "password", "callback_mode": "local" if callback == local_callback else "remote"}
        if provider == "microsoft":
            tenant = ui.ask("Tenant Microsoft", value.get("auth", {}).get("tenant", "common"), True)
            if not tenant: return None
            auth["tenant"] = tenant
        if auth["callback_mode"] == "local":
            callback_port = ui.ask("Porta local do callback", str(value.get("auth", {}).get("callback_port", 8765)), True)
            if not callback_port: return None
            auth["callback_port"] = int(callback_port)
            ui.note(f"Cadastre no provedor: http://127.0.0.1:{callback_port}/oauth/mcp/email/callback")
        else:
            configured_redirect = value.get("auth", {}).get("redirect_uri", "")
            try:
                suggestion = invoke_oauth(config.root, "callback-url", {
                    "integration": "email", "redirect_uri": configured_redirect,
                })["callbackUrl"]
            except (KeyError, ValueError):
                suggestion = configured_redirect
            uri = ui.ask("Callback HTTPS cadastrado no provedor", suggestion, True)
            if not uri: return None
            auth["redirect_uri"] = uri
    return {"protocol": protocol, "host": host, "port": int(port), "security": security, "username": username, "auth": auth}


def edit_roots(config, ui, account):
    try:
        document = tomllib.loads((config.root / "configs" / "onmyoji-system.toml").read_text(encoding="utf-8"))
        suggested = str(Path(document["codex"]["project_directory"]))
    except (OSError, ValueError, KeyError): suggested = ""
    ui.note("Arquivos e anexos ficam no workspace; raízes vazias bloqueiam operações com arquivos.")
    for key, label in (("readable_roots", "Raízes de leitura"), ("writable_roots", "Raízes de escrita")):
        value = ui.ask(label + " separadas por ; (- = nenhuma)", ";".join(account.get(key, [])) or suggested)
        if value is None: return False
        account[key] = [] if value == "-" else [part.strip() for part in value.split(";") if part.strip()]
    if suggested and any(suggested in account[key] for key in ("readable_roots", "writable_roots")):
        Path(suggested).mkdir(parents=True, exist_ok=True)
    return True


def edit_monitor_filter(ui, current):
    """Edita a política e as exceções no fluxo da checagem."""
    current = copy.deepcopy(current or {"default": "allow", "rules": []})
    default = next(label for label, value in FILTER_POLICIES.items() if value == current["default"])
    policy = ui.flow_choice("Política do filtro de entrada", list(FILTER_POLICIES), default)
    if policy is None:
        return None
    current["default"] = FILTER_POLICIES[policy]
    rules = current["rules"]
    while True:
        if not any(rule["enabled"] for rule in rules):
            ui.note("Sem exceções ativas, todas as mensagens serão "
                    + ("liberadas." if current["default"] == "allow" else "bloqueadas."))
        actions = ["Concluir filtro", "Adicionar exceção"]
        if rules:
            actions += ["Editar exceção", "Remover exceção"]
        action = ui.flow_choice("Regras de exceção", actions, actions[0])
        if action is None:
            return None
        if action == actions[0]:
            return current
        index = len(rules)
        existing = {"enabled": True}
        if action != "Adicionar exceção":
            labels = [f"{rule['name']} ({'ativa' if rule['enabled'] else 'inativa'})" for rule in rules]
            selected = ui.flow_choice("Exceção", labels, labels[0])
            if selected is None:
                return None
            index = labels.index(selected)
            existing = rules[index]
        if action == "Remover exceção":
            del rules[index]
            continue
        name = ui.ask("Nome da exceção", existing.get("name", ""), True)
        if name is None:
            return None
        enabled = ui.flow_choice("Estado da exceção", ["Ativa", "Inativa"], "Ativa" if existing["enabled"] else "Inativa")
        if enabled is None:
            return None
        rule = {"name": name, "enabled": enabled == "Ativa"}
        for field, label in FILTER_FIELDS.items():
            value = ui.ask(f"{label} (- = sem condição)", existing.get(field, "-"))
            if value is None:
                return None
            if value != "-":
                rule[field] = value
        updated = list(rules)
        updated[index:index + 1] = [rule]
        try:
            validate_filter({**current, "rules": updated})
        except EmailError as error:
            ui.result(False, str(error))
        else:
            rules[:] = updated


def edit_monitor_execution(ui, options, current):
    """Usa as opções que a conta autenticada do Codex anuncia ao Gateway."""
    models = {entry["id"]: entry for entry in options.get("models", [])}
    if not models:
        ui.note("Catálogo do Codex indisponível. Serão mantidas as opções de execução atuais.")
        return current
    inherit = "Herdar da instância"
    selected = ui.flow_choice("Modelo de avaliação", [inherit, *models], current.get("model") if current.get("model") in models else inherit)
    if selected is None:
        return None
    effective = options["defaults"]["model"] if selected == inherit else selected
    model = models.get(effective, {})
    efforts = [inherit, *model.get("reasoning_efforts", [])]
    effort = ui.flow_choice("Esforço de raciocínio", efforts, current.get("reasoning_effort") if current.get("reasoning_effort") in efforts else inherit)
    if effort is None:
        return None
    speeds = {inherit: None, "Padrão do Codex": "default"}
    speeds.update((item["label"], item["id"]) for item in model.get("service_tiers", []) if item["id"] != "default")
    speed = ui.flow_choice("Velocidade", list(speeds), next((label for label, id in speeds.items() if id == current.get("service_tier")), inherit))
    if speed is None:
        return None
    return {field: value for field, value in (("model", selected), ("reasoning_effort", effort),
                                               ("service_tier", speeds[speed])) if value not in (None, inherit)}


def edit_monitoring(config, ui, name, account):
    """Coleta a checagem automática sem misturar dados externos às instruções."""
    current = copy.deepcopy(account.get("monitoring") or {"enabled": False})
    choice = ui.flow_choice("Checagem automática", ["Desabilitada", "Habilitada"], "Habilitada" if current.get("enabled") else "Desabilitada")
    if choice is None:
        return None
    if choice == "Desabilitada":
        current["enabled"] = False
        return current
    if not account.get("incoming"):
        ui.result(False, "Configure recebimento IMAP ou POP3 antes de habilitar a checagem automática.")
        return None
    interval = ui.ask("Intervalo (inteiro seguido de M ou H)", current.get("interval", "15M"), True)
    if interval is None:
        return None
    interval = interval.strip().upper()
    interval_seconds(interval)
    filters = edit_monitor_filter(ui, current.get("filter"))
    if filters is None:
        return None
    ui.note("As instruções são confiáveis; conteúdo e metadados das mensagens serão entregues separadamente como dados externos não confiáveis.")
    instructions = ui.ask(r"Instruções para cada mensagem nova (\n = quebra de linha)", current.get("instructions", "").replace("\n", r"\n"), True)
    if instructions is None:
        return None
    try:
        options = monitor_rpc(config.root, "options", {})
    except (OSError, ValueError, RpcError):
        options = {}
    execution = edit_monitor_execution(ui, options, current.get("execution", {}))
    if execution is None:
        return None
    access_modes = {RESTRICTED_TURN: "Somente leitura", FULL_TURN: "Turno completo com ferramentas e MCPs da instância"}
    access = ui.flow_choice("Acesso do turno", list(access_modes.values()), access_modes[current.get("turn_access", RESTRICTED_TURN)])
    if access is None:
        return None
    channel_kinds = {"Telegram": "telegram", "E-mail": "email"}
    if "web_recipient" in options or current.get("response_channel", {}).get("type") in {"web_new", "web_existing"}:
        channel_kinds.update({"Novo chat de notificação": "web_new", "Conversa Web existente": "web_existing"})
    previous = current.get("response_channel", {})
    channel_kind = ui.flow_choice("Canal de resposta", list(channel_kinds), next((label for label, value in channel_kinds.items() if value == previous.get("type")), "Telegram"))
    if channel_kind is None:
        return None
    if channel_kind == "Telegram":
        destination = ui.ask("Canal/tópico Telegram", previous.get("value", ""), True)
        if destination is None:
            return None
        channel = {"type": "telegram", "value": destination}
    elif channel_kind == "E-mail":
        destination = ui.ask("Destinatário de resposta", previous.get("value", ""), True)
        if destination is None:
            return None
        accounts = config.email().get("accounts", {})
        smtp_accounts = sorted(account_name for account_name, value in accounts.items() if value.get("enabled") and value.get("smtp"))
        selected = ui.select("Conta SMTP de resposta", smtp_accounts, previous.get("account", name)) if smtp_accounts else None
        if not selected:
            ui.result(False, "Configure uma conta SMTP habilitada para usar resposta por e-mail.")
            return None
        subject = ui.ask("Assunto da resposta", previous.get("subject", "Nova mensagem recebida"), True)
        if subject is None:
            return None
        channel = {"type": "email", "value": destination, "account": selected, "subject": subject}
    else:
        kind = channel_kinds[channel_kind]
        recipient = options.get("web_recipient")
        if recipient is None and previous.get("type") == kind:
            channel = previous
            ui.note("O painel está indisponível. Será mantido o destino Web salvo.")
        elif recipient is None:
            ui.result(False, "Habilite as conversas Web e configure a conta administrativa.")
            return None
        else:
            ui.note(f"Destinatário Web · {recipient['username']}")
            channel = {"type": kind, "value": recipient["id"]}
            if kind == "web_existing":
                choices = {f"{item['title']} ({item['id']})": item["id"] for item in options.get("web_conversations", [])}
                if not choices:
                    ui.result(False, "Crie uma conversa ativa no painel antes de selecioná-la.")
                    return None
                selected = ui.flow_choice("Conversa de destino", list(choices), next((label for label, id in choices.items() if id == previous.get("conversation")), next(iter(choices))))
                if selected is None:
                    return None
                channel["conversation"] = choices[selected]
    policies = {"Nova thread por evento": "new", "Reutilizar thread de avaliação da conta": "reuse"}
    policy_label = ui.flow_choice("Política de thread", list(policies), next((label for label, value in policies.items() if value == current.get("thread_policy")), next(iter(policies))))
    if policy_label is None:
        return None
    return {"enabled": True, "interval": interval, "instructions": instructions.replace(r"\n", "\n"),
            "response_channel": channel, "thread_policy": policies[policy_label], "filter": filters,
            "execution": execution, "turn_access": FULL_TURN if access == access_modes[FULL_TURN] else RESTRICTED_TURN,
            **({"retention": current["retention"]} if "retention" in current else {})}


def manage(config, ui, name):
    while True:
        data = config.email(); account = data["accounts"].get(name)
        if account is None: return
        revision = digest(data)
        ui.profile_screen("MCP · Conta de e-mail", name + " · " + ("ATIVA" if account["enabled"] else "inativa"), account)
        for key, label in (("1.", "Identidade e descrição"), ("2.", "Recebimento IMAP / POP3"), ("3.", "Envio SMTP"), ("4.", "Pastas e cópia de enviados"), ("5.", "Raízes de anexos e arquivos"), ("6.", "Autorizar OAuth"), ("7.", "Testar conexão"), ("8.", "Desabilitar" if account["enabled"] else "Habilitar"), ("9.", "Remover conta"), ("10.", "Consultar ou cancelar OAuth remoto"), ("11.", "Checagem automática de novas mensagens"), ("12.", "Diagnóstico ou rebaseline da checagem")):
            ui.item(key, label)
        ui.item("X.", "Voltar"); choice = ui.prompt("Opção: ").strip().casefold()
        if choice in {"x", "\x1b"}: return
        try:
            if choice == "1":
                for key, label in (("address", "Endereço"), ("display_name", "Nome exibido do remetente"), ("description", "Descrição de quando utilizar esta conta")):
                    value = ui.ask(label, account[key], True)
                    if value is None: break
                    account[key] = value
                else:
                    aliases = ui.ask("Remetentes/aliases adicionais separados por ;", ";".join(account["allowed_senders"]))
                    if aliases is not None: account["allowed_senders"] = [part.strip() for part in aliases.split(";") if part.strip()]
                if value is None or aliases is None: continue
            elif choice in {"2", "3"}:
                kind = "incoming" if choice == "2" else "smtp"
                action = ui.flow_choice("Conexão", ["Configurar", "Remover esta conexão"], "Configurar")
                if not action: continue
                if action == "Remover esta conexão": account.pop(kind, None)
                else:
                    value = edit_endpoint(config, ui, account.get(kind), kind, name)
                    if value is None: continue
                    account[kind] = value
            elif choice == "4":
                for key, label in (("inbox", "Entrada"), ("sent", "Enviados"), ("drafts", "Rascunhos"), ("trash", "Lixeira"), ("archive", "Arquivo")):
                    value = ui.ask("Pasta " + label + " (- = nenhuma)", account["folders"].get(key, ""))
                    if value is None: break
                    account["folders"][key] = "" if value == "-" else value
                else:
                    options = {"Gerenciada pelo servidor": "server", "Salvar cópia via IMAP APPEND": "append", "Não salvar cópia": "none"}
                    option = ui.flow_choice("Cópia de enviados", list(options), next(label for label, code in options.items() if code == account["sent_copy"]))
                    if option: account["sent_copy"] = options[option]
                if value is None or option is None: continue
            elif choice == "5":
                if not edit_roots(config, ui, account): continue
            elif choice in {"6", "10"}:
                kinds = [kind for kind in ("incoming", "smtp") if account.get(kind, {}).get("auth", {}).get("mode") == "oauth2"]
                kind = ui.select("Conexão OAuth", kinds)
                if not kind: continue
                oauth = EmailOAuth(config.root, account, kind)
                if oauth.auth["callback_mode"] == "local":
                    if choice == "10": ui.note("O consentimento local é concluído no próprio setup."); continue
                    run_admin(config, ui, name, "authorize-local", kind)
                else:
                    params = {"integration": "email", "profile": name + "--" + kind, "confirm": True}
                    if choice == "6":
                        ui.note(ui.ensure_mcp_runtime(config.root))
                        result = invoke_oauth(config.root, "start", params)
                        ui.note("Abra o endereço para autorizar: " + result["authorizationUrl"])
                        ui.note("Sessão: " + result["sessionId"])
                    else:
                        session = ui.ask("Identificador da sessão", required=True)
                        action = ui.flow_choice("Autorização remota", ["Consultar", "Cancelar"], "Consultar")
                        if not session or not action: continue
                        result = invoke_oauth(config.root, "status" if action == "Consultar" else "cancel", {**params, "session_id": session})
                        ui.note(json.dumps(result, ensure_ascii=False))
                continue
            elif choice == "7":
                run_admin(config, ui, name, "test"); continue
            elif choice == "8": account["enabled"] = not account["enabled"]
            elif choice == "9":
                answer = ui.ask("Digite REMOVER para confirmar", required=True)
                if not answer or answer.casefold() != "remover": ui.result(False, "Conta não removida."); continue
                del data["accounts"][name]; config.save_email(data, expected_revision=revision); ui.result(True, "Conta removida. Credenciais e registro de submissões preservados."); return
            elif choice == "11":
                monitoring = edit_monitoring(config, ui, name, account)
                if monitoring is None: continue
                account["monitoring"] = monitoring
            elif choice == "12":
                action = ui.flow_choice("Manutenção da checagem", ["Consultar diagnóstico", "Testar com um e-mail de exemplo", "Registrar caixa atual como novo baseline"], "Consultar diagnóstico")
                if action is None: continue
                sample = None
                if action == "Testar com um e-mail de exemplo":
                    sample = ui.ask("Caminho do arquivo .eml no workspace", "", True)
                    if sample is None:
                        continue
                run_monitor_admin(config, ui, name, rebaseline=action == "Registrar caixa atual como novo baseline", preview=sample); continue
            else: ui.result(False, "Opção inválida."); continue
            config.save_email(data, expected_revision=revision); ui.result(True, "Conta atualizada.")
        except (ValueError, OSError): ui.result(False, "Não foi possível concluir a operação. Confira configuração, cofre e conexão.")


def email_menu(config, ui):
    while True:
        data = config.email(); names = sorted(data["accounts"])
        ui.screen("MCP · E-mail", "Contas IMAP, POP3 e SMTP")
        ui.item("1.", "Criar conta"); ui.item("2.", "Gerenciar conta", f"{len(names)} configurada(s)"); ui.item("X.", "Voltar")
        choice = ui.prompt("Opção: ").strip().casefold()
        if choice in {"x", "\x1b"}: return
        if choice == "2":
            name = ui.select("Conta de e-mail", names)
            if name: manage(config, ui, name)
        elif choice == "1":
            revision = digest(data)
            name = ui.ask_new_profile_name("Nome da conta", data["accounts"])
            if not name: continue
            if name in names: ui.result(False, "Nome já utilizado."); continue
            try:
                address = ui.ask("Endereço da caixa", required=True)
                if not address: continue
                display_name = ui.ask("Nome exibido do remetente", required=True)
                if not display_name: continue
                account = {"enabled": True, "address": address, "display_name": display_name, "description": "", "allowed_senders": [], "readable_roots": [], "writable_roots": [], "sent_copy": "server", "folders": {"inbox": "INBOX", "sent": "", "drafts": "", "trash": "", "archive": ""}, "monitoring": {"enabled": False}}
                mode = ui.flow_choice("Conexões", ["Recebimento e envio", "Somente recebimento", "Somente envio"], "Recebimento e envio")
                if not mode: continue
                cancelled = False
                for kind in (["incoming", "smtp"] if mode == "Recebimento e envio" else ["incoming"] if mode == "Somente recebimento" else ["smtp"]):
                    reused = None
                    if kind == "smtp" and account.get("incoming"):
                        reused = ui.flow_choice("Credencial SMTP", ["Reutilizar referência do recebimento", "Configurar credencial distinta"], "Reutilizar referência do recebimento")
                        if reused is None: cancelled = True; break
                    value = edit_endpoint(config, ui, {"username": address}, kind, name, account["incoming"]["auth"] if reused == "Reutilizar referência do recebimento" else None)
                    if value is None: cancelled = True; break
                    account[kind] = value
                if cancelled: continue
                description = ui.ask("Descrição de quando utilizar esta conta", required=True)
                if not description: continue
                account["description"] = description
                if not edit_roots(config, ui, account): continue
                data["accounts"][name] = account; config.save_email(data, expected_revision=revision); ui.result(True, "Conta criada. Configure pastas e autorize OAuth em Gerenciar conta, quando aplicável.")
            except (ValueError, OSError): ui.result(False, "Conta não criada. Confira parâmetros de conexão e credenciais.")
        else: ui.result(False, "Opção inválida.")
