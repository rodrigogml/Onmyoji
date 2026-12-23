"""O canal privado usa o mesmo serviço de memória da Web sem admitir mensagens na inbox."""
from contextlib import closing
import itertools
import json

import pytest

from onmyoji_daemon.mcp.memory import assistant_changes, assistant_model, learning
from onmyoji_daemon.mcp.memory.store import MemoryStore
from onmyoji_daemon.mcp.memory.telegram_assistant import TelegramMemory, _blocks, _proposal
from onmyoji_daemon.telegram import Gateway, Settings


IDS = itertools.count(10)
RULE = {"action": "create", "scope": "", "applies_when": "Quando preparar relatórios.",
        "instruction": "Agrupe os valores por categoria.", "keywords": ["relatório", "valor", "categoria"]}


def message(text, reply=None, topic=42, owner=9, **extra):
    value = {"message_id": next(IDS), "chat": {"id": owner, "type": "private"}, "from": {"id": owner},
             "text": text, **extra}
    if topic:
        value["message_thread_id"] = topic
    if reply:
        value["reply_to_message"] = reply
    return value


class Api:
    def __init__(self):
        self.sent = []
        self.incoming = {}

    def send(self, chat_id, text, **kwargs):
        sent = message(text, owner=chat_id, topic=kwargs.get("message_thread_id"), **{"from": {"id": 123}})
        sent["reply_markup"] = kwargs.get("reply_markup", {})
        if "reply_parameters" in kwargs:
            sent["reply_to_message"] = self.incoming[kwargs["reply_parameters"]["message_id"]]
        self.sent.append(sent)
        return sent

    def delete(self, *_):
        pass

    def answer_callback(self, *_):
        pass

    def edit(self, chat_id, message_id, text, keyboard):
        card = next(m for m in self.sent if m["message_id"] == message_id and chat_id == m["chat"]["id"])
        card.update(text=text, reply_markup=keyboard)

    def download(self, file_id, destination, maximum):
        assert file_id == "voice-1" and maximum > 0
        destination.write_bytes(b"audio")


def click(gateway, card, label, owner=9, *, replacement=None):
    data = next(button["callback_data"] for row in card["reply_markup"]["inline_keyboard"]
                for button in row if button["text"].startswith(label))
    assert len(data.encode()) <= 64
    gateway._update({"callback_query": {"from": {"id": owner}, "message": replacement or card,
                                         "data": data, "id": str(next(IDS))}})


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    data = tmp_path / "configs" / "daemon" / "services" / "telegram"
    data.mkdir(parents=True)
    (tmp_path / "configs" / "onmyoji-system.toml").write_text(
        f'[codex]\nproject_directory = "{tmp_path.as_posix()}"\n', encoding="utf-8")
    (data / "config.toml").write_text(
        'schema_version = 1\n[telegram]\nvault_profile="telegram"\ntoken_entry="token"\n', encoding="utf-8")
    (tmp_path / "configs" / "daemon" / "daemon.toml").write_text(
        '[app_server]\nenabled = true\n\n[instructions]\nenabled = true\n', encoding="utf-8")
    instance = Gateway(Settings.load(tmp_path, data))
    instance.api, instance.bot_id, instance.bot_username = Api(), 123, "testbot"
    instance.contacts.add_owner({"id": 9, "first_name": "Owner"})
    instance.learning.queue.configuration.save_memory({"schema_version": 1, "enabled": True, "max_results": 7})
    monkeypatch.setattr(instance, "_schedule_delete", lambda *_: None)
    monkeypatch.setattr(instance, "_enqueue_turn", lambda *_: pytest.fail("O diálogo entrou na conversa principal"))

    def discuss(_gateway, dialog, _model, _running):
        assert dialog["principal"] == "telegram:9:private:9:42:42"
        fields = dict(RULE, scope=dialog["project"])
        if "mês" in dialog["messages"][-1]["text"]:
            fields["instruction"] = "Agrupe os valores por mês."
        return "Confira a orientação.", assistant_changes.preview(tmp_path, dialog["project"], [fields])

    monkeypatch.setattr(assistant_model, "discuss", discuss)
    with closing(instance.database):
        yield instance


def analyze(gateway, text="/memoria ensinar Prefiro relatórios agrupados por categoria."):
    gateway._update({"message": message(text)})
    assert "Analisando" in gateway.api.sent[-1]["text"]
    assert gateway.learning.assistant.process()
    assert gateway.telegram_memory.deliver()
    assert not gateway.telegram_memory.deliver()
    return gateway.api.sent[-1]


def admit(gateway, source):
    chat = "private:9:42"
    generation = gateway._generation(chat)
    receipt, _ = gateway.store.ingest("123", {"update_id": next(IDS), "message": source}, chat, generation)
    return gateway.store.enqueue(chat, generation, source["text"], [], {"source_trust": "OWNER",
                                "conversation_kind": "private"}, source=receipt)


def test_edits_natural_approval_and_undo_are_bound_to_current_card_and_topic(gateway, tmp_path):
    proposal = analyze(gateway)
    assert RULE["instruction"] in proposal["text"]
    assert proposal["message_thread_id"] == 42
    click(gateway, proposal, "Ajustar")
    prompt = gateway.api.sent[-1]
    gateway._update({"message": message("Prefiro por mês.", prompt)})
    assert gateway.learning.assistant.process()
    # O aviso pendente e o vínculo de resposta sobrevivem à reconstrução do adaptador.
    gateway.telegram_memory = TelegramMemory(gateway)
    gateway.telegram_memory.deliver()
    updated = gateway.api.sent[-1]
    assert "Agrupe os valores por mês." in updated["text"]
    click(gateway, proposal, "Aprovar")
    assert "versão mudou" in gateway.api.sent[-1]["text"]
    gateway._update({"message": message("pode salvar assim", updated)})
    result = gateway.api.sent[-1]
    assert "Alteração salva" in result["text"]
    store = MemoryStore(tmp_path)
    only, = store.list(10, 0)["instructions"]
    assert only["instruction"] == "Agrupe os valores por mês."
    click(gateway, updated, "Aprovar")
    assert store.list(10, 0)["total"] == 1
    click(gateway, result, "Desfazer")
    assert store.list(10, 0)["total"] == 0
    assert not gateway.database.execute("SELECT 1 FROM inbox_items").fetchone()
    assert not gateway.database.execute("SELECT 1 FROM learning_inputs").fetchone()


def test_controls_reject_other_owner_topic_generation_and_edited_or_forwarded_approval(gateway, tmp_path):
    proposal = analyze(gateway)
    gateway.contacts.add_owner({"id": 11, "first_name": "Outro"})
    click(gateway, proposal, "Aprovar", owner=11)
    click(gateway, proposal, "Aprovar", replacement=dict(proposal, message_thread_id=50))
    click(gateway, proposal, "Aprovar", replacement=dict(proposal, message_id=5000))
    gateway._update({"message": message("pode salvar", proposal, topic=51)})
    gateway._update({"message": message("pode salvar", proposal, owner=11)})
    gateway._update({"edited_message": message("pode salvar", proposal)})
    gateway._update({"message": message("pode salvar", proposal, forward_origin={"type": "user"})})
    with gateway.database:
        gateway.database.execute("UPDATE conversations SET generation=generation+1 WHERE chat_id='private:9:42'")
    click(gateway, proposal, "Aprovar")
    gateway._update({"message": message("pode salvar", proposal)})
    assert MemoryStore(tmp_path).list(10, 0)["total"] == 0


def test_audio_is_transcribed_ephemerally_and_cannot_approve(gateway, monkeypatch, tmp_path):
    proposal = analyze(gateway)
    files = []

    def transcribe(path):
        assert path.is_file()
        files.append(path)
        return "pode salvar assim"

    monkeypatch.setattr(gateway, "_transcribe_voice", transcribe)
    gateway._update({"message": message("", proposal, voice={"file_id": "voice-1"})})
    assert "por escrito" in gateway.api.sent[-1]["text"]
    assert files and not files[0].exists()
    assert not gateway.database.execute("SELECT 1 FROM conversation_attachments").fetchone()
    assert MemoryStore(tmp_path).list(10, 0)["total"] == 0
    click(gateway, proposal, "Aprovar")
    assert MemoryStore(tmp_path).list(10, 0)["total"] == 1


def test_private_commands_only_and_normal_text_remains_in_main_chat(gateway, monkeypatch):
    normal = []
    monkeypatch.setattr(gateway, "_enqueue_turn", lambda chat, text, *_: normal.append((chat, text)))
    gateway._update({"message": message("/memory", owner=8)})
    gateway._update({"message": message("/memoria", chat={"id": -9, "type": "supergroup"})})
    gateway._update({"message": message("/memoria@otherbot")})
    gateway._update({"edited_message": message("/memory")})
    assert not gateway.api.sent
    gateway._update({"message": message("/memory@testbot")})
    card = gateway.api.sent[-1]
    gateway._update({"message": message("Mensagem comum")})
    assert normal == [("private:9:42", "Mensagem comum")]
    click(gateway, card, "Ensinar")
    assert "lembre" in gateway.api.sent[-1]["text"]
    gateway._update({"message": message("Agrupe os relatórios por mês.", gateway.api.sent[-1])})
    assert "Analisando" in gateway.api.sent[-1]["text"]
    click(gateway, gateway.api.sent[-1], "Cancelar")
    assert not gateway.learning.assistant.process()
    assert "cancelada" in gateway.api.sent[-1]["text"]
    gateway._update({"message": message("/memoria")})
    click(gateway, gateway.api.sent[-1], "Retomar")
    click(gateway, gateway.api.sent[-1], "Excluir diálogo")
    click(gateway, gateway.api.sent[-1], "Excluir diálogo")
    assert "excluído" in gateway.api.sent[-1]["text"]
    assert not gateway.database.execute("SELECT 1 FROM memory_dialogs").fetchone()


def test_reply_selection_is_context_only_and_never_applies_forwarded_text(gateway):
    source = message("Envie a lista nesse formato para Equipe+listas@example.org.")
    inbox = admit(gateway, source)
    gateway._update({"message": message("/memoria ensinar", source)})
    assert "trecho selecionado" in gateway.api.sent[-1]["text"]
    body = json.loads(gateway.database.execute("SELECT body FROM memory_dialogs").fetchone()[0])
    assert body["context"] == [{"role": "context", "text": source["text"]}]
    assert not body["changes"]
    gateway._update({"message": message("/memoria ensinar", message("Origem externa", owner=8))})
    assert "Escolha uma mensagem" in gateway.api.sent[-1]["text"]
    with gateway.database:
        gateway.database.execute("UPDATE inbox_items SET created_at=0 WHERE id=?", (inbox,))
    gateway._update({"message": message("/memoria ensinar", source)})
    assert "trecho não está disponível" in gateway.api.sent[-1]["text"]


def test_completed_assistant_reply_is_context_and_analysis_request_uses_learning_queue(gateway):
    chat = "private:9:42"
    store = gateway.store
    inbox = admit(gateway, message("Organize os resultados"))
    execution = store.reserve(chat, 0, inbox, 100)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    answer = gateway.api.send(9, "Relatórios por mês para equipe@example.org", message_thread_id=42)
    store.save_terminal_output(execution, "completed", answer["text"], "answer", "text", False)
    store.delivery_plan("answer", chat, 0, execution, "thread", "turn", "final", "answer", {"text": answer["text"]})
    store.delivery_result("answer", "sent", answer["message_id"])
    gateway._update({"message": message("/memoria ensinar", answer)})
    body = json.loads(gateway.database.execute("SELECT body FROM memory_dialogs").fetchone()[0])
    assert body["context"] == [{"role": "context", "text": answer["text"]}]
    gateway._update({"message": message("/memoria analisar")})
    assert store.learning.options(chat)["counts"]["requested"] == 1
    assert "Análise solicitada" in gateway.api.sent[-1]["text"]


def test_pending_extraction_can_be_revised_and_approved_only_in_its_origin_topic(gateway, tmp_path, monkeypatch):
    chat = "private:9:42"
    store = gateway.store
    text = "Sempre agrupe os valores por categoria."
    inbox = admit(gateway, message(text))
    execution = store.reserve(chat, 0, inbox, 100)
    store.bind(execution, "epoch", "thread", "turn")
    store.operation_result(store.operation(inbox, execution, "turn/start", None), "accepted")
    store.save_terminal_output(execution, "completed", "Entendido.", "reply", "text", False)
    candidate = dict(RULE, scope="global", target="", quote=text, explicit=True, source=1,
                     reason="Preferência para relatórios futuros.")
    monkeypatch.setattr(learning, "extract", lambda *_: {"changes": [candidate]})
    gateway._update({"message": message("/memoria analisar")})
    assert gateway.learning.process()
    assert store.learning.options(chat)["counts"]["review"] == 1
    gateway._update({"message": message("/memoria", topic=66)})
    click(gateway, gateway.api.sent[-1], "Sugestões para revisar")
    assert RULE["applies_when"] not in gateway.api.sent[-1]["text"]
    gateway._update({"message": message("/config")})
    click(gateway, gateway.api.sent[-1], "📖 Aprendizado")
    click(gateway, gateway.api.sent[-1], "Sugestões para revisar")
    page = gateway.api.sent[-1]
    assert RULE["applies_when"] in page["text"]
    click(gateway, page, "Revisar 1")
    proposal = gateway.api.sent[-1]
    assert RULE["instruction"] in proposal["text"]
    gateway._update({"message": message("Prefiro por mês.", proposal)})
    assert gateway.learning.assistant.process()
    assert gateway.telegram_memory.deliver()
    click(gateway, gateway.api.sent[-1], "Aprovar")
    assert store.learning.options(chat)["counts"]["review"] == 0
    assert store.learning.options(chat)["counts"]["approved"] == 1
    saved, = MemoryStore(tmp_path).list(10, 0)["instructions"]
    assert saved["instruction"] == "Agrupe os valores por mês."


def test_config_shortcut_replies_and_sensitive_prompt_never_leak_into_memory(gateway, monkeypatch):
    gateway._update({"message": message("/config", topic=None)})
    config = gateway.api.sent[-1]
    click(gateway, config, "📖 Aprendizado")
    assert "Em análise 0" in config["text"]
    click(gateway, config, "🧠 Conversar")
    menu = gateway.api.sent[-1]
    assert menu["text"].startswith("🧠 Memória")
    prompt = {"message_id": menu["message_id"]}
    protected = []
    monkeypatch.setattr(gateway, "_totp_password", lambda chat, msg: protected.append((chat, msg["message_id"])))
    gateway.totp_sessions["9"] = {"phase": "password"}
    sensitive = message("Segredo", prompt, topic=None)
    gateway._update({"message": sensitive})
    click(gateway, menu, "Ensinar")
    assert protected == [("9", sensitive["message_id"])]
    assert not gateway.database.execute("SELECT 1 FROM memory_dialogs").fetchone()
    gateway.totp_sessions.clear()
    gateway._update({"message": message("Agora posso ensinar", prompt, topic=None)})
    assert gateway.database.execute("SELECT principal FROM memory_dialogs").fetchone()[0] == "telegram:9:9:"


def test_disabled_source_cannot_be_imported_after_reactivation(gateway):
    source = message("Trecho particular")
    gateway._generation("private:9:42")
    with gateway.database:
        gateway.store.learning.update("chat:private:9:42", {"mode": "off"}, 0)
    admit(gateway, source)
    with gateway.database:
        gateway.store.learning.update("chat:private:9:42", {"mode": "manual"}, 1)
    gateway._update({"message": message("/memoria ensinar", source)})
    assert "trecho não está disponível" in gateway.api.sent[-1]["text"]
    assert not gateway.database.execute("SELECT 1 FROM memory_dialogs").fetchone()


def test_off_allows_explicit_teaching_and_isolated_blocks_the_dialog(gateway):
    chat = "private:9:42"
    gateway._generation(chat)
    with gateway.database:
        gateway.store.learning.update("chat:" + chat, {"mode": "off"}, 0)
    proposal = analyze(gateway)
    click(gateway, proposal, "Descartar")
    assert "descartada" in gateway.api.sent[-1]["text"]
    with gateway.database:
        gateway.store.learning.update("chat:" + chat, {"mode": "isolated"}, 1)
    gateway._update({"message": message("/memoria")})
    assert "indisponível" in gateway.api.sent[-1]["text"]


def test_ordinary_request_offers_memory_without_granting_authority(gateway, monkeypatch):
    original = message("Aprenda a agrupar relatórios por categoria.")
    monkeypatch.setattr(gateway, "_enqueue_turn", lambda *_: admit(gateway, original))
    gateway.api.incoming[original["message_id"]] = original
    gateway._update({"message": original})
    assert not gateway.database.execute("SELECT 1 FROM memory_dialogs").fetchone()
    click(gateway, gateway.api.sent[-1], "Abrir agente")
    assert "Analisando" in gateway.api.sent[-1]["text"]


def test_project_selection_requires_grant_until_approval(gateway, tmp_path):
    web_owner = "a" * 64
    project = gateway.store.projects.create(web_owner, "Cedro")["id"]
    gateway._update({"message": message("/memoria")})
    assert "Cedro" not in str(gateway.api.sent[-1])
    gateway.learning.assistant.control(web_owner, {"action": "configure", "model": "", "revision": 0,
        "client_id": "allow-cedro", "telegram_owner": "9", "telegram_project": project})
    gateway._update({"message": message("/memoria")})
    menu = gateway.api.sent[-1]
    click(gateway, menu, "Abrir no projeto · Cedro")
    prompt = gateway.api.sent[-1]
    assert "Projeto Cedro" in prompt["text"]
    gateway._update({"message": message("Agrupe relatórios por categoria.", prompt)})
    assert gateway.learning.assistant.process()
    assert gateway.telegram_memory.deliver()
    proposal = gateway.api.sent[-1]
    assert "Criar · Projeto Cedro" in proposal["text"]
    gateway.learning.assistant.control(web_owner, {"action": "configure", "model": "", "revision": 1,
        "client_id": "revoke-cedro", "telegram_owner": "", "telegram_project": ""})
    click(gateway, proposal, "Aprovar")
    assert "indisponível" in gateway.api.sent[-1]["text"]
    assert MemoryStore(tmp_path, project=project).list(10, 0)["total"] == 0
    click(gateway, menu, "Abrir no projeto · Cedro")
    assert "indisponível" in gateway.api.sent[-1]["text"]


def test_long_proposal_contains_all_sources_before_approval():
    current = dict(RULE, version=2)
    other = dict(RULE, version=4, instruction="Outro agrupamento.")
    preview = _proposal([dict(RULE, action="merge", current=current, source_rules=[other])])
    assert "versão 2" in preview and "versão 4" in preview and other["instruction"] in preview
    pages = list(_blocks("😀" * 5000 + "\n" + preview))
    assert len(pages) > 1 and all(len(page.encode("utf-16-le")) <= 7800 for page in pages)
    assert preview in pages[-1]
