"""Consulta administrativa da composição e edição das fontes Markdown conhecidas."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from .channel_instructions import compose_telegram, compose_web, event_blocks
from .instance import identity_with_source
from .instructions import INSTRUCTION_FILES, InstructionComposer, InstructionError, TelegramTurnContext
from .rpc import RpcError
from .setup_initial import InitialSetupError, initial_installation_lock
from .skill_editor import SkillEditorError, encode_edited_text, read_file_bytes, resolve_entry, revision_bytes, write_atomic


CHANNELS = {"web", "telegram", "console", "event"}
SCENARIOS = {"conversation", "telegram-event", "event", "mail-restricted", "mail-full"}
MAX_EDITOR_BYTES = 128 * 1024


def _scope(params: dict) -> tuple[str, str, str, str, str]:
    channel, project, conversation, query, scenario = (
        params.get(key, default) for key, default in (("channel", "web"), ("project", ""), ("conversation", ""),
                                                       ("query", ""), ("scenario", "conversation"))
    )
    if (not all(isinstance(value, str) for value in (channel, project, conversation, query, scenario))
            or channel not in CHANNELS or scenario not in SCENARIOS
            or len(project) > 64 or len(conversation) > 96 or len(query) > 120):
        raise RpcError("Contexto de instruções inválido.", "invalid_context")
    if (project and channel != "web" or conversation and channel not in {"web", "telegram"}
            or query and channel != "web" or scenario != "conversation" and channel not in {"telegram", "event"}
            or channel == "telegram" and scenario not in {"conversation", "telegram-event"}
            or channel == "event" and scenario == "telegram-event"):
        raise RpcError("O contexto selecionado não corresponde ao canal.", "invalid_context")
    return channel, project, conversation, query, scenario


def _event(scenario: str) -> dict:
    return {"simulated": True, "monitor_account": scenario.startswith("mail-"),
            "turn_access": "full" if scenario == "mail-full" else "restricted"}


def _specialist_preview(root, params, project=None):
    from .specialists import SpecialistCatalog, SpecialistError

    catalog = SpecialistCatalog(root)
    selection = params.get("participant", "")
    try:
        options = []
        choices = {}
        cards = catalog.list(project)["specialists"]
        for row in cards:
            local = row.get("specialist_project_id")
            prefix = f"project:{local}:" if local else ""
            origin = " · Projeto" if local else " · Global" if project and project.get("specialists_folder") else ""
            for work in [None, *row["works"]]:
                work_id = work["work_id"] if work else None
                key = prefix + row["specialist_id"] + ("/" + work_id if work_id else "")
                title = work["description"] if work else "Sem trabalho"
                options.append({"id": key, "title": row["name"] + origin + " · " + title})
                choices[key] = (row["specialist_id"], work_id, project if local else None)
        if not isinstance(selection, str) or selection and selection not in choices:
            raise RpcError("Seleção de especialista inválida.", "invalid_context")
        invocation = catalog.resolve(*choices[selection]) if selection else None
        return invocation, options
    except ImportError as error:
        if selection:
            raise RpcError("O runtime precisa das dependências do daemon para validar o catálogo.", "service_unavailable") from error
        return None, []
    except SpecialistError as error:
        if selection:
            raise RpcError(str(error), "invalid_context") from error
        return None, []


def gateway_preview(gateway, params: dict) -> dict:
    """Usa a configuração carregada pelo Gateway sem abrir thread ou gravar estado."""
    channel, project_id, conversation, query, scenario = _scope(params)
    if channel == "web":
        return _gateway_web(gateway, project_id, conversation, query, params)
    if channel != "telegram":
        return offline_preview(gateway.settings.root, params)
    channels = {row["id"]: row["name"] for row in gateway._channels_list()}
    for owner in sorted(gateway.contacts.owners()):
        channels.setdefault(str(owner), f"Conversa privada · {owner}")
    if conversation and conversation not in channels:
        raise RpcError("Conversa Telegram não cadastrada.", "not_found")
    event = _event(scenario) if scenario == "telegram-event" else None
    context = TelegramTurnContext(conversation_kind=gateway._conversation_kind(conversation),
                                  source_trust="SYSTEM_EVENT" if event else "OWNER")
    bundle = compose_telegram(gateway.instructions, identity=gateway.identity, identity_source=gateway.identity_source,
                              settings=gateway.settings, capabilities=gateway.capabilities, reply_mode=gateway._preview_reply_mode(conversation),
                              context=context, event=event)
    return {**bundle.preview(), "conversations": [{"id": key, "title": label} for key, label in channels.items()],
            "notice": "Os metadados do turno Telegram são simulados. O modo de resposta vem da conversa selecionada, quando houver."}


def _gateway_web(gateway, project_id: str, identifier: str, query: str, params: dict) -> dict:
    from .agent_notification.monitor import web_recipient
    from .web_conversations.repository import WebConversationError

    try:
        owner = web_recipient(gateway.settings.root)["id"]
    except RpcError:
        if project_id or identifier:
            raise
        return {**gateway._web_instruction_bundle("", None, None).preview(),
                "notice": "Habilite o canal Web e configure a conta administrativa para selecionar projetos e conversas existentes."}

    try:
        projects = [{"id": project["id"], "title": project["name"]} for project in gateway.store.projects.list(owner) if not project["archived"]]
        project, instructions = None, None
        if identifier:
            conversation, context = gateway.store.web.instruction_context(owner, identifier)
            project = context.get("web_project")
            project_id = conversation["project_id"] or ""
            instructions = context.get("web_instructions")
        elif project_id:
            project = gateway.store.projects.get(owner, project_id)
        catalog = gateway.store.web_catalog(owner, q=query, limit=50, project=project_id or None)
    except WebConversationError as error:
        raise RpcError(str(error), error.code) from error
    conversations = [{"id": row["id"], "title": row["title"]} for row in catalog["conversations"]]
    if identifier and not any(row["id"] == identifier for row in conversations):
        conversations.insert(0, {"id": identifier, "title": conversation["title"]})
    source = project
    if source and source.get("workspace") is None:
        source = {**source, "workspace": str(gateway.settings.project)}
    invocation, participants = _specialist_preview(gateway.settings.root, params, source)
    bundle = gateway._web_instruction_bundle(f"web:{identifier}" if identifier else "", project, instructions,
                                             **({"specialist": invocation} if invocation else {}))
    return {**bundle.preview(), "projects": projects, "conversations": conversations, "project": project_id,
            "more": bool(catalog["next_cursor"]), "participants": participants}


def offline_preview(root: Path, params: dict) -> dict:
    channel, project, conversation, _query, scenario = _scope(params)
    if project or conversation:
        raise RpcError("O Gateway precisa estar em execução para consultar este contexto.", "service_unavailable")
    composer = InstructionComposer.from_instance(root)
    name, source = identity_with_source(root)
    common = {"identity": name, "identity_source": source}
    participants = []
    if channel == "web":
        invocation, participants = _specialist_preview(root, params)
        bundle = compose_web(composer, **common, specialist=invocation)
        notice = "Prévia pela configuração em disco. Inicie o Gateway para selecionar projetos e conversas."
    elif channel == "telegram":
        from .codex_capabilities import CapabilitySet
        from .telegram import Settings

        try:
            settings = Settings.load(root, root / "configs/daemon/services/telegram", verify_vault=False)
            capabilities = CapabilitySet.from_instance(root, settings.executable, settings.project)
        except (OSError, ValueError):
            settings = SimpleNamespace(agent_outbound_media=False, busy_input_policy="queue", post_turn_results=False)
            capabilities = CapabilitySet()
        event = _event(scenario) if scenario == "telegram-event" else None
        context = TelegramTurnContext(source_trust="SYSTEM_EVENT" if event else "OWNER")
        bundle = compose_telegram(composer, **common, settings=settings, capabilities=capabilities,
                                  reply_mode="text", context=context, event=event)
        notice = "Prévia sem Gateway ativo. Usa a configuração em disco quando disponível e simula um turno privado em texto."
    else:
        bundle = composer.compose(**common, telegram=False)
        notice = "Prévia pela configuração em disco ao abrir o console."
        if channel == "event":
            bundle = bundle.append(*event_blocks(_event(scenario)))
            notice = "Cenário simulado de evento do Gateway."
    return {**bundle.preview(), "notice": notice, "participants": participants}


def _file_path(root: Path, key: object) -> Path:
    if not isinstance(key, str) or key not in INSTRUCTION_FILES:
        raise RpcError("Fonte de instruções desconhecida.", "not_found")
    path = resolve_entry(root, INSTRUCTION_FILES[key], must_exist=False)
    if path.is_dir():
        raise RpcError("A fonte de instruções deve ser um arquivo local da instância.", "unsafe_path")
    return path


def _read_file(path: Path) -> tuple[bytes | None, str]:
    try:
        raw = read_file_bytes(path, MAX_EDITOR_BYTES)
    except SkillEditorError as error:
        if error.code == "not_found":
            return None, "absent"
        raise
    return raw, revision_bytes(raw)


def _document(root: Path, key: str, raw: bytes | None, revision: str) -> dict:
    path = INSTRUCTION_FILES[key]
    content = raw
    if raw is None and key == "shikigami":
        template = root / "shikigami-template/instructions.md"
        if template.is_file() and template.resolve() == template:
            sample, _revision = _read_file(template)
            if sample is not None:
                content = sample.decode("utf-8-sig").replace("{{SHIKIGAMI_NAME}}", identity_with_source(root)[0]).encode("utf-8")
    text = (content or b"").decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    return {"path": path, "revision": revision, "text": text, "exists": raw is not None, "base": key != "shikigami"}


def edit_file(root: Path, action: str, fields: dict) -> dict:
    key = fields.get("file")
    path = _file_path(root, key)
    if action == "file":
        return _document(root, key, *_read_file(path))

    content = fields.get("text")
    if not isinstance(content, str) or "\x00" in content:
        raise RpcError("O conteúdo precisa ser Markdown em UTF-8.", "invalid_content")
    resolve_entry(root, "tmp", must_exist=False)
    with initial_installation_lock(root, filename="developer-instructions.lock"):
        path = _file_path(root, key)
        original, revision = _read_file(path)
        if fields.get("revision") != revision:
            raise RpcError("O arquivo mudou no disco. Reabra a versão atual antes de salvar.", "stale_revision")
        proposed = encode_edited_text(content, original)
        normalized = InstructionComposer.normalize(proposed, path.name)
        composer = InstructionComposer.from_instance(root)
        name, source = identity_with_source(root)
        composer.compose(identity=name, identity_source=source, telegram=True, draft=(key, normalized))
        if proposed != original:
            try:
                write_atomic(root, path, proposed, previous=original)
            except SkillEditorError as error:
                if error.code in {"already_exists", "stale_revision"}:
                    raise RpcError("O arquivo mudou no disco. Reabra a versão atual antes de salvar.", "stale_revision") from error
                raise
    return _document(root, key, proposed, revision_bytes(proposed))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("action", choices=("preview", "file", "save"))
    args = parser.parse_args()
    root = args.home.resolve()
    try:
        fields = json.load(sys.stdin)
        if not isinstance(fields, dict):
            raise RpcError("Dados de instruções inválidos.", "invalid_context")
        data = offline_preview(root, fields) if args.action == "preview" else edit_file(root, args.action, fields)
        result = {"ok": True, "data": data}
    except (RpcError, InstructionError, InitialSetupError, SkillEditorError, OSError, ValueError) as error:
        code = getattr(error, "code", None) or ("unavailable" if isinstance(error, OSError) else "invalid_content")
        message = "Não foi possível acessar a fonte de instruções." if isinstance(error, OSError) else str(error)
        result = {"ok": False, "error": {"code": code, "message": message}}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
