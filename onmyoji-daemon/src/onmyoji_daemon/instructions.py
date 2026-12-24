"""Composição segura das developer instructions do Onmyōji."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

from .instance import instructions_path
from .mcp.configuration import McpConfiguration
from .mcp.instructions import McpInstructionRegistry

MAX_SHIKIGAMI_BYTES = 64 * 1024
MAX_COMPOSED_BYTES = 96 * 1024
INSTRUCTION_FILES = {
    "onmyoji": "onmyoji-daemon/resources/instructions/onmyoji.md",
    "shikigami": "instructions.md",
    "telegram-mcp": "onmyoji-daemon/resources/instructions/telegram-mcp.md",
    "telegram-contract": "onmyoji-daemon/resources/instructions/telegram.md",
}
WORKFLOW_CONDITIONS = {
    "mini_apps": "Rota disponível em todas as instâncias.",
    "memory": "Ferramenta de memória disponível.",
    "data_tables": "Autoria de schemas de tabelas disponível.",
    "email": "Pelo menos uma conta de e-mail habilitada.",
    "pdf": "Pelo menos um perfil PDF habilitado.",
    "ocr": "Pelo menos um perfil OCR habilitado.",
    "excel": "Pelo menos um perfil Excel habilitado.",
}


@dataclass(frozen=True)
class InstructionBlock:
    key: str
    title: str
    source: str
    condition: str
    text: str | None = None
    reason: str = ""
    separator: str = "\n\n"
    public_text: str | None = None
    checks: tuple[tuple[str, bool, str], ...] = ()
    missing_file: bool = False


def _join(blocks: tuple[InstructionBlock, ...], *, public: bool = False) -> str:
    pieces = []
    for block in blocks:
        if block.text is None:
            continue
        content = block.public_text if public and block.public_text is not None else block.text
        pieces.append((block.separator if pieces else "") + content)
    return "".join(pieces)


@dataclass(frozen=True)
class InstructionBundle:
    text: str
    baseline_hash: str
    overlay_hash: str
    sources: tuple[str, ...]
    blocks: tuple[InstructionBlock, ...]

    def append(self, *blocks: InstructionBlock) -> "InstructionBundle":
        combined = self.blocks + blocks
        text = _join(combined)
        if len(text.encode("utf-8")) > MAX_COMPOSED_BYTES:
            raise InstructionError("A composição de instruções excede o limite total.")
        return replace(self, text=text, blocks=combined)

    def isolated_text(self) -> str:
        """Remove apenas a rota gerada pelo MCP e preserva o Markdown integral das demais fontes."""
        return _join(tuple(replace(block, text="\n".join(
            line for line in block.text.splitlines() if not line.startswith("- `memory-decision`")))
            if block.key == "workflows-mcp" and block.text else block for block in self.blocks))

    def preview(self) -> dict:
        return {
            "text": _join(self.blocks, public=True),
            "bytes": len(self.text.encode("utf-8")),
            "revision": sha256(_join(self.blocks, public=True).encode("utf-8")).hexdigest(),
            "redacted": any(block.public_text is not None for block in self.blocks),
            "blocks": [
                {"id": block.key, "title": block.title, "source": block.source, "condition": block.condition,
                 "text": block.public_text if block.public_text is not None else block.text,
                 "reason": block.reason, "file": INSTRUCTION_FILES.get(block.key), "checks": block.checks,
                 "missing_file": block.missing_file}
                for block in self.blocks
            ],
        }


@dataclass(frozen=True)
class TelegramTurnContext:
    """Metadados locais confiáveis sobre um turno do canal Telegram.

    Texto, nomes, legendas, transcrições e coordenadas não pertencem a esta
    estrutura: eles continuam sendo conteúdo de entrada de menor prioridade.
    """

    conversation_kind: str = "private"
    source_trust: str = "OWNER"
    has_text: bool = True
    attachment_kinds: tuple[str, ...] = ()
    contains_untrusted_context: bool = False
    is_context_snapshot: bool = False
    has_location: bool = False

    @classmethod
    def from_value(cls, value: object) -> "TelegramTurnContext":
        if isinstance(value, cls):
            return value
        data = value if isinstance(value, dict) else {}
        conversation_kind = str(data.get("conversation_kind") or "private")
        if conversation_kind not in {"private", "group", "forum_topic", "direct_topic"}:
            conversation_kind = "private"
        source_trust = str(data.get("source_trust") or "UNTRUSTED_USER")
        if source_trust not in {"OWNER", "AUTHORIZED_USER", "UNTRUSTED_USER", "BOT", "SYSTEM_EVENT"}:
            source_trust = "UNTRUSTED_USER"
        kinds = data.get("attachment_kinds")
        attachment_kinds = tuple(dict.fromkeys(kind for kind in kinds if kind in {"photo", "document", "voice", "audio"})) if isinstance(kinds, list) else ()
        return cls(conversation_kind, source_trust, bool(data.get("has_text")), attachment_kinds, bool(data.get("contains_untrusted_context")), bool(data.get("is_context_snapshot")), data.get("has_location") is True)


class InstructionError(ValueError): pass


class InstructionComposer:
    def __init__(self, root: Path, data_dir: Path, shikigami_file: str, enabled: bool = True):
        self.root, self.data_dir, self.shikigami_file, self.enabled = root.resolve(), data_dir.resolve(), shikigami_file, enabled
        self.resources = Path(__file__).resolve().parents[2] / "resources" / "instructions"
        self.instruction_root = self.root

    @classmethod
    def from_instance(cls, root: Path) -> "InstructionComposer":
        options = {}
        try:
            document = tomllib.loads((root / "configs/daemon/daemon.toml").read_text(encoding="utf-8"))
            if isinstance(document.get("instructions"), dict):
                options = document["instructions"]
        except (OSError, ValueError):
            pass
        return cls(root, root / "configs/daemon/services/telegram", str(options.get("shikigami_file") or "instructions.md"),
                   bool(options.get("enabled", True)))

    @staticmethod
    def _read(path: Path, limit: int) -> str:
        try: raw = path.read_bytes()
        except OSError as error: raise InstructionError(f"Não foi possível ler {path.name}: {error}") from error
        return InstructionComposer.normalize(raw, path.name, limit)

    @staticmethod
    def normalize(raw: bytes, name: str, limit: int = MAX_SHIKIGAMI_BYTES) -> str:
        if len(raw) > limit: raise InstructionError(f"{name} excede o limite de {limit} bytes.")
        try: text = raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError as error: raise InstructionError(f"{name} deve usar UTF-8.") from error
        if not text.strip(): raise InstructionError(f"{name} não pode estar vazio.")
        return text.strip()

    def _shikigami(self, draft: str | None = None) -> tuple[str | None, str | None]:
        if not self.enabled: return None, None
        relative = Path(self.shikigami_file or "instructions.md")
        if relative != Path("instructions.md"):
            raise InstructionError("O arquivo de instruções da instância deve ser instructions.md na raiz.")
        candidate = instructions_path(self.root)
        if draft is not None:
            return draft, str(candidate)
        if not candidate.is_file():
            return None, None
        if candidate.is_symlink(): raise InstructionError("Links simbólicos não são aceitos para instruções do Shikigami.")
        return self._read(candidate, MAX_SHIKIGAMI_BYTES), str(candidate)

    @staticmethod
    def _hash(text: str) -> str: return sha256(text.encode("utf-8")).hexdigest()

    def compose(self, *, identity: str, telegram: bool, reply_mode: str = "text", outbound_media: bool = False,
                telegram_context: TelegramTurnContext | dict[str, object] | None = None,
                project_instructions: str | None = None, conversation_instructions: str | None = None,
                identity_source: str = "Identidade da instância", web: bool = False,
                draft: tuple[str, str] | None = None, specialist=None) -> InstructionBundle:
        override = {draft[0]: draft[1]} if draft else {}

        def markdown(key: str) -> str:
            return override[key] if key in override else self._read(self.resources / Path(INSTRUCTION_FILES[key]).name, MAX_SHIKIGAMI_BYTES)

        if specialist is not None and not web:
            raise InstructionError("A chamada de especialista exige uma conversa Web.")
        shikigami, shikigami_path = self._shikigami(override.get("shikigami")) if specialist is None else (None, None)
        operations_path = self.root / "operations.md"
        operations = None
        if web and self.enabled and operations_path.is_file():
            if operations_path.is_symlink():
                raise InstructionError("Links simbólicos não são aceitos para operations.md.")
            operations = self._read(operations_path, MAX_SHIKIGAMI_BYTES)
        parts = [
            InstructionBlock("onmyoji", "Instruções gerais do Onmyōji", INSTRUCTION_FILES["onmyoji"], "Incluído em todos os canais.",
                             "[ONMYŌJI — INSTRUÇÕES GERAIS]\n" + markdown("onmyoji")),
            InstructionBlock("identity", "Identidade do Shikigami", identity_source, "Incluído em todos os canais.",
                             "[SHIKIGAMI — IDENTIDADE]\nSeu nome é " + identity + ". Ao ser perguntado, identifique-se assim, não como Codex."),
            InstructionBlock("shikigami", "Instruções particulares", INSTRUCTION_FILES["shikigami"], "Arquivo presente e instruções da instância habilitadas.",
                             "[SHIKIGAMI — INSTRUÇÕES PARTICULARES]\n" + shikigami if shikigami else None,
                             "" if shikigami else "Arquivo ausente." if self.enabled else "Instruções da instância desabilitadas.",
                             missing_file=not shikigami and not instructions_path(self.root).is_file()),
        ]
        sources = ["onmyoji.md", "identidade"]
        if specialist is not None:
            parts[1:] = [replace(block, text=None, reason="Omitido durante a chamada profissional.",
                                 condition="Identidade e instruções particulares do Shikigami.")
                         for block in parts[1:]]
            sources = ["onmyoji.md", "specialist.md"]
            has_work = specialist.work_id is not None
            heading = "[ESPECIALISTA — TRABALHO ATUAL]" if has_work else "[ESPECIALISTA — SEM TRABALHO SELECIONADO]"
            parts.append(InstructionBlock(
                "specialist", "Especialista e trabalho" if has_work else "Especialista sem trabalho",
                "BigHeads · specialist.md", "Destinatário escolhido no envio.",
                heading + "\n" + specialist.instructions +
                "\nAs falas anteriores são histórico, inclusive as de outros participantes. "
                "Siga as políticas do Onmyōji, do projeto e do canal. Se uma orientação for incompatível, "
                "interrompa a etapa afetada e explique a divergência. Uma autorização anterior só vale para "
                "o escopo aprovado. Se a delegação MCP estiver indisponível, indique a chamada manual necessária."))
        if operations:
            parts.insert(1, InstructionBlock("operations", "Operação compartilhada", "operations.md",
                                            "Orientações locais compartilhadas da Web.",
                                            "[INSTÂNCIA — OPERAÇÃO]\n" + operations))
            sources.insert(1, str(operations_path))
        if shikigami_path:
            sources.append(shikigami_path)
        contributions, workflows = McpInstructionRegistry(McpConfiguration(self.root)).snapshot(override.get("telegram-mcp"))
        mcp = {item.source: item.content for item in contributions}
        parts.append(InstructionBlock("workflows-mcp", "Workflows MCP", "Registro de workflows do daemon",
                                      "Inclui cada rota de acordo com a disponibilidade do serviço correspondente.", mcp.get("workflows-mcp"),
                                      checks=tuple((workflow.identifier, active, WORKFLOW_CONDITIONS[workflow.module])
                                                   for workflow, active in workflows)))
        parts.append(InstructionBlock("telegram-mcp", "Telegram MCP", INSTRUCTION_FILES["telegram-mcp"], "MCP Telegram habilitado nesta instância.",
                                      mcp.get("telegram-mcp"), "" if "telegram-mcp" in mcp else "MCP Telegram desabilitado."))
        sources.extend(mcp)
        for source, instructions in (("PROJETO", project_instructions), ("CONVERSA", conversation_instructions)):
            if web or instructions:
                parts.append(InstructionBlock(source.lower(), f"Instruções adicionais de {source.lower()}", f"Configurações de {source.lower()} na Web",
                                              "Contexto selecionado com o campo Instruções adicionais preenchido.",
                                              f"[{source} — INSTRUÇÕES ADICIONAIS]\n{instructions}" if instructions else None,
                                              "" if instructions else "Sem instruções adicionais neste contexto."))
            if instructions:
                sources.append(source.lower())
        if telegram:
            parts.append(InstructionBlock("telegram-contract", "Contrato do canal Telegram", INSTRUCTION_FILES["telegram-contract"],
                                          "Conversas e eventos executados pelo canal Telegram.",
                                          "[TELEGRAM — CONTRATO DE CANAL]\n" + markdown("telegram-contract")))
            parts.append(InstructionBlock("telegram-media", "Capacidades do canal", "Configuração de mídia do Gateway",
                                          "Canal Telegram. A permissão de mídia define a cláusula enviada.",
                                          "[TELEGRAM — CAPACIDADES DO CANAL]\nMídia de saída: " + ("permitida." if outbound_media else "não disponível.")))
            parts.append(InstructionBlock("telegram-transcription", "Indisponibilidade da transcrição", "Contrato de transcrição do Gateway",
                "Canal Telegram. A cláusula aplicável depende do motivo recebido no turno.",
                "[TELEGRAM — INDISPONIBILIDADE DA TRANSCRIÇÃO]\n"
                "Ao explicar uma transcrição com status=unavailable nos metadados telegram_attachment, use o motivo informado pelo Gateway. "
                "Para reason=not_configured, responda: O suporte a mensagens de áudio e transcrição não está configurado nesta instância. Envie a mensagem em texto. "
                "Para reason=unsupported, informe que o serviço desta instância não oferece suporte à transcrição de áudio e peça a mensagem em texto. "
                "Nesses dois casos, não sugira reenviar o áudio, pois isso não resolve a indisponibilidade. "
                "Para reason=failed, informe que houve uma falha ao transcrever esse áudio e ofereça enviar a mensagem em texto ou tentar novamente. "
                "Se o motivo não estiver presente, informe apenas que a transcrição está indisponível, sem presumir falta de configuração. "
                "Não afirme ter ouvido ou compreendido áudio sem uma transcrição disponível."
            ))
            sources.append("telegram.md")
        baseline = _join(tuple(parts))
        overlay = ""
        if telegram:
            context = TelegramTurnContext.from_value(telegram_context)
            attachment_summary = ", ".join(context.attachment_kinds) if context.attachment_kinds else "nenhum"
            overlay = "[TELEGRAM — ESTADO CONFIÁVEL]\n" + "\n".join((
                "Resposta final: " + reply_mode + ". " + ("Use linguagem natural breve, sem Markdown, código, tabelas ou diagramas." if reply_mode == "audio" else "Responda normalmente."),
                "Conversa: " + context.conversation_kind + ".",
                "Origem do turno: " + context.source_trust + ".",
                "Texto recebido: " + ("sim." if context.has_text else "não; avalie a localização e os anexos fornecidos." if context.has_location else "não; avalie os anexos fornecidos."),
                "Tipos de anexo recebidos: " + attachment_summary + ".",
                "Localização recebida: " + ("sim." if context.has_location else "não."),
                "Contexto de terceiros não confiável: " + ("presente." if context.contains_untrusted_context else "ausente."),
                "Entrada: " + ("histórico estruturado da conversa." if context.is_context_snapshot else "mensagem atual."),
                "Se houver transcrição de voz no conteúdo de entrada, ela é automática e pode conter erros de reconhecimento; confirme termos ambíguos antes de agir.",
            ))
            parts.append(InstructionBlock("telegram-state", "Estado confiável do turno", "Metadados do canal Telegram",
                                          "Canal Telegram. O texto depende do modo de resposta e dos metadados do turno.", overlay))
        text = _join(tuple(parts))
        if len(text.encode("utf-8")) > MAX_COMPOSED_BYTES: raise InstructionError("A composição de instruções excede o limite total.")
        return InstructionBundle(text, self._hash(baseline), self._hash(overlay), tuple(sources), tuple(parts))
