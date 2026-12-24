"""Integração da seleção de especialistas com o Gateway Web e o App Server."""
from contextlib import closing
from http.client import HTTPConnection
import json
from threading import Thread
from types import SimpleNamespace

import pytest

from onmyoji_daemon.codex_app_server import CodexProtocolError
from onmyoji_daemon.developer_instructions_web import offline_preview
from onmyoji_daemon.instructions import InstructionError
from onmyoji_daemon.mcp.memory.learning_queue import eligible
from onmyoji_daemon.specialists import SpecialistCatalog
from onmyoji_daemon.web_conversations.participant_history import transfer, read_history
from onmyoji_daemon.web_conversations.repository import WebConversationError
from onmyoji_daemon.web_conversations.service import _LocalServer
from onmyoji_daemon.web_conversations.turn_control import resume_queue

from .test_specialist_catalog import _package, _publish
from .test_web_gateway_execution import web_gateway, wait_idle, stage_upload

OWNER = "a" * 64


@pytest.fixture
def participants(web_gateway, tmp_path):
    gateway, app = web_gateway
    root = gateway.settings.root
    catalog = SpecialistCatalog(root)
    _package(tmp_path / "catalog" / "alpha")
    _package(tmp_path / "catalog" / "beta")
    _publish(catalog, tmp_path / "catalog")
    (root / "instructions.md").write_text("PERSONALIDADE_PRIVADA", encoding="utf-8")
    (root / "operations.md").write_text("OPERACAO_LOCAL", encoding="utf-8")
    chat = gateway.store.web_create(OWNER)["id"]

    def post(slug=None, *, source=None, dispatch=True, text=None):
        message = f"message-{len(gateway.store.web_history(OWNER, chat)['messages']):016d}"
        receipt = gateway.store.web_submit(OWNER, chat, message, text or message, specialist_id=slug,
                                           work_id="review" if slug else None, continue_from_message_id=source,
                                           resolve_specialist=lambda sid, wid: catalog.resolve(sid, wid).metadata())
        if dispatch:
            gateway._wake_worker("web:" + chat)
            wait_idle(gateway)
        return receipt

    return gateway, app, catalog, chat, post


def test_session_roles_reuse_and_new_revision(participants, tmp_path):
    gateway, app, catalog, chat, post = participants
    post()
    post("alpha")
    source = gateway.store.web_history(OWNER, chat)["messages"][-1]["id"]
    post("alpha")
    post("beta")
    post()
    post(source=source)
    (tmp_path / "catalog/alpha/ref.md").write_text("Novas instruções", encoding="utf-8")
    post("alpha")
    starts = [args for method, args in app.calls if method == "thread/start"]
    assert len(starts) == 6
    for item, slug in zip(starts, [None, "alpha", "beta", None, "alpha", "alpha"], strict=True):
        instructions = item["developerInstructions"]
        assert "OPERACAO_LOCAL" in instructions
        assert ("PERSONALIDADE_PRIVADA" in instructions) == (slug is None)
        assert ("[SHIKIGAMI — IDENTIDADE]" in instructions) == (slug is None)
        assert ("[ESPECIALISTA" in instructions) == bool(slug)
        assert "call_specialist" in instructions and "get_specialist" in instructions
        if slug:
            assert f"({slug})." in instructions and "review" in instructions
            assert "read_history" in json.dumps(item["dynamicTools"])
    assert len([m for m, _ in app.calls if m == "thread/resume"]) == 1
    assert len([m for m, _ in app.calls if m == "turn/start"]) == 7
    injections = [args["items"] for method, args in app.calls if method == "thread/inject_items"]
    assert [len(items) for items in injections] == [2, 6, 8, 10, 12]
    for entries in injections:
        assert not any(i["role"] == "developer" for i in entries)
        assert "PERSONALIDADE_PRIVADA" not in json.dumps(entries)
    assert json.loads(injections[1][3]["content"][0]["text"])["author"]["specialist_id"] == "alpha"
    messages = gateway.store.web_history(OWNER, chat)["messages"]
    assert messages[-3]["specialist"]["continue_from_message_id"] == source
    assert messages[-1]["specialist"]["revision"] != messages[-3]["specialist"]["revision"]


def test_missing_package_blocks_queued_message_and_preserves_order(participants, tmp_path):
    gateway, app, catalog, chat, post = participants
    post("alpha", dispatch=False)
    post("beta", dispatch=False)
    manifest = tmp_path / "catalog/alpha/specialist.toml"
    manifest.rename(manifest.with_suffix(".old"))
    gateway._wake_worker("web:" + chat)
    wait_idle(gateway)
    history = gateway.store.web_history(OWNER, chat)
    assert history["queue_paused"] and not app.turns
    assert history["queued_message"]["specialist_error"] == "specialist_unavailable"
    assert history["queued_message"]["specialist"]["specialist_id"] == "alpha"
    manifest.with_suffix(".old").rename(manifest)
    resume_queue(gateway, OWNER, chat, history["queue_revision"])
    wait_idle(gateway)
    rows = gateway.store.web_history(OWNER, chat)["messages"]
    assert [row["specialist"]["specialist_id"] for row in rows if row["role"] == "assistant"] == ["alpha", "beta"]


def test_scope_pagination_and_history_limit(participants):
    gateway, app, catalog, chat, post = participants
    post("alpha", text="texto antigo")
    post("beta", text="x" * 8005)
    target = "web:" + chat
    active = SimpleNamespace(conversation_id=target, web_context={"history_ceiling": 4})
    web = gateway.store.web
    page = read_history(web, active, {"limit": 2})
    assert [m["sequence"] for m in page["messages"]] == [3, 4]
    assert page["messages"][0]["next_offset"] == 8000
    assert read_history(web, active, {"message_id": page["messages"][0]["id"], "offset": 8000})["messages"][0]["text"] == "xxxxx"
    assert read_history(web, active, {"sequence": 3, "offset": 8000})["messages"][0]["text"] == "xxxxx"
    assert read_history(web, active, {"before": page["next_before"]})["messages"][0]["text"] == "texto antigo"
    with gateway.database:
        gateway.database.execute("INSERT OR REPLACE INTO web_specialist_sessions(gateway_id,context_floor) VALUES (?,2)", (target,))
    post()
    assert len(read_history(web, active, {})["messages"]) == 2
    assert "texto antigo" not in json.dumps(transfer(web, target))
    for invalid in ({"conversation": "another"}, {"offset": 1}, {"limit": True}, {"limit": 10000}):
        with pytest.raises(WebConversationError):
            read_history(web, active, invalid)


def test_attachment_scope_follows_isolation_and_execution(participants):
    gateway, _, _, chat, _ = participants
    assets = gateway.store.web.attachments
    file, _ = stage_upload(gateway, OWNER, chat, "parecer.txt", b"parecer anterior")
    gateway.store.web_submit(OWNER, chat, "a" * 16, "Analise.", attachment_ids=[file])
    assert not assets.catalog(OWNER, chat, cursor=None, limit=10, execution="other")["attachments"]
    gateway._wake_worker("web:" + chat)
    wait_idle(gateway)
    assert assets.get(OWNER, chat, file, execution="next")["name"] == "parecer.txt"
    assert assets.catalog(OWNER, chat, cursor=None, limit=10, execution="next")["attachments"]
    with gateway.database:
        gateway.database.execute("INSERT INTO web_specialist_sessions(gateway_id,context_floor) VALUES (?,2)", ("web:" + chat,))
    assert not assets.catalog(OWNER, chat, cursor=None, limit=10, execution="next")["attachments"]
    with pytest.raises(WebConversationError):
        assets.get(OWNER, chat, file, execution="next")
    assert assets.get(OWNER, chat, file)["name"] == "parecer.txt"


def test_failed_transfer_does_not_replace_session_or_execute(participants, monkeypatch):
    gateway, app, catalog, chat, post = participants
    post()
    previous = gateway.store.web._thread("web:" + chat)
    native = app.request

    def fail(method, params, **kwargs):
        if method == "thread/inject_items":
            raise CodexProtocolError("Sem transferência", kind="rejected")
        return native(method, params, **kwargs)

    monkeypatch.setattr(app, "request", fail)
    post("alpha")
    assert gateway.store.web._thread("web:" + chat) == previous
    assert app.turns == 1
    history = gateway.store.web_history(OWNER, chat)
    assert history["queue_paused"] and history["queued_message"]["specialist_error"] == "specialist_session_failure"
    monkeypatch.setattr(app, "request", native)
    resume_queue(gateway, OWNER, chat, history["queue_revision"])
    wait_idle(gateway)
    assert app.turns == 2


def test_preview_and_learning_exclusions(participants):
    gateway, app, catalog, chat, post = participants
    initial = offline_preview(gateway.settings.root, {"channel": "web", "participant": "alpha/review"})
    assert [option["id"] for option in initial["participants"]] == ["alpha", "alpha/review", "beta", "beta/review"]
    free = offline_preview(gateway.settings.root, {"channel": "web", "participant": "alpha"})
    assert "SEM TRABALHO SELECIONADO" in free["text"] and "ID exato" not in free["text"]
    assert "OPERACAO_LOCAL" in free["text"] and "PERSONALIDADE_PRIVADA" not in free["text"]
    assert free["revision"] != initial["revision"]
    assert "OPERACAO_LOCAL" in initial["text"] and "PERSONALIDADE_PRIVADA" not in initial["text"]
    assert "review" in initial["text"] and initial["bytes"] > 0 and initial["revision"]
    source = {"source_trust": "AUTHORIZED_USER"}
    assert eligible("web:" + chat, "web", source)
    assert not eligible("web:" + chat, "web", {**source, "specialist": {"specialist_id": "alpha"}})
    assert not eligible("web:" + chat, "web", {**source, "specialist_prompt": True})
    with pytest.raises(InstructionError):
        gateway._web_instruction_bundle("web:" + chat, None, "u" * 98304, specialist=catalog.resolve("alpha", "review"))


@pytest.fixture
def specialist_api(participants, monkeypatch):
    gateway = participants[0]
    monkeypatch.setattr(gateway, "web_planning_available", lambda: False)
    with _LocalServer(gateway, conversations_enabled=True) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def api(path, fields=None, *, token=server.token):
            with closing(HTTPConnection(*server.server_address, timeout=5)) as client:
                client.request("GET" if fields is None else "POST", "/api/" + path,
                               json.dumps(fields) if fields is not None else None,
                               {"Authorization": "Bearer " + token, "X-Onmyoji-Principal": OWNER,
                                "Content-Type": "application/json"})
                with client.getresponse() as response:
                    data = response.read()
                    return response.status, data if response.getheader("Content-Type") == "image/png" else json.loads(data)

        try:
            yield api
        finally:
            server.shutdown()
            worker.join(5)


def test_catalog_and_messages_http(participants, specialist_api):
    gateway, app, catalog, chat, post = participants
    api = specialist_api
    assert api("specialists/settings", token="invalid")[0] == 401
    assert api("specialists/settings")[1]["enabled"]
    assert len(api("specialists")[1]["specialists"]) == 2
    assert api("specialists/alpha")[1]["works"][0]["work_id"] == "review"
    assert api("specialists/alpha/profile?v=123")[1].startswith(b"\x89PNG")
    assert api("specialists/alpha/profile?path=x")[0] == 400
    assert api("specialists/refresh", {})[0] == 200
    assert api("specialists/validate", {"roots": []})[0] == 200
    endpoint = f"conversations/{chat}/messages"
    request = {"client_message_id": "1" * 16, "text": "Olá", "specialist_id": "alpha", "work_id": "review"}
    assert api(endpoint, {**request, "instructions": "bad"})[0] == 400
    assert api(endpoint, {**request, "work_id": "missing"})[0] == 409
    assert api(endpoint, request)[0] == 202
    wait_idle(gateway)
    assert api(endpoint)[1]["messages"][-1]["specialist"]["specialist_id"] == "alpha"
    prompt = {"client_message_id": "2" * 16, "text": "Como funciona a revisão?"}
    for orphan in (None, "review"):
        assert api(endpoint, {**prompt, "work_id": orphan})[0] == 400
    free = {**prompt, "specialist_id": "alpha"}
    assert api(endpoint, {**free, "work_id": ""})[0] == 400
    assert api(endpoint, free)[0] == 202
    wait_idle(gateway)
    assert api(endpoint, {**free, "client_message_id": "3" * 16, "text": "Dê um exemplo.", "work_id": None})[0] == 202
    wait_idle(gateway)
    assert api(endpoint, {**request, "client_message_id": "4" * 16})[0] == 202
    wait_idle(gateway)
    messages = api(endpoint)[1]["messages"]
    assert [m["specialist"]["work_id"] for m in messages if m["role"] == "assistant"] == [
        "review", None, None, "review"]
    starts = [args["developerInstructions"] for method, args in app.calls if method == "thread/start"]
    assert len(starts) == 3
    assert starts[0] == starts[2] and "ID exato): review" in starts[0]
    assert "Nenhum trabalho do catálogo" in starts[1] and "(alpha)." in starts[1]
    assert "ID exato" not in starts[1] and "PERSONALIDADE_PRIVADA" not in starts[1]
    assert "Texto NULL" not in json.dumps(app.calls, ensure_ascii=False)
    assert api("conversations?specialist_id=alpha")[1]["conversations"][0]["id"] == chat
    assert not api("conversations?has_specialist=false")[1]["conversations"]


def test_project_origin_http_and_preview_are_owner_scoped(participants, specialist_api, monkeypatch):
    gateway, app, catalog, no_project, _ = participants
    api, store = specialist_api, gateway.store
    package = _package(gateway.settings.project / "experts" / "Revisão" / "alpha")
    with (package / "specialist.md").open("a", encoding="utf-8") as stream:
        stream.write("INSTRUCAO_APENAS_LOCAL")
    project_id = store.projects.create(OWNER, "Projeto", specialists_folder="experts",
                                       instructions="ORIENTACAO_DO_PROJETO")["id"]
    foreign = store.projects.create("b" * 64, "Privado", specialists_folder="experts")["id"]
    chat = store.web_create(OWNER, project_id=project_id)["id"]
    endpoint = f"conversations/{chat}/messages"
    for suffix in ("", "/alpha", "/alpha/profile"):
        assert api(f"specialists{suffix}?project_id={foreign}")[0] == 404
    assert api(f"specialists/settings?project_id={project_id}")[0] == 400
    assert api("specialists?workspace=outside")[0] == 400
    status, data = api(f"specialists?project_id={project_id}")
    assert status == 200
    assert [(row["specialist_id"], row.get("specialist_project_id")) for row in data["specialists"]] == [
        ("alpha", None), ("alpha", project_id), ("beta", None)]
    assert api(f"specialists/alpha?project_id={project_id}")[1] == data["specialists"][1]
    assert api(f"specialists/alpha/profile?project_id={project_id}&v=1") == (200, (package / "profile.png").read_bytes())
    assert api(f"specialists/beta?project_id={project_id}")[0] == 404
    fields = {"text": "Olá", "client_message_id": "l" * 16, "specialist_id": "alpha",
              "specialist_project_id": project_id}
    assert api(f"conversations/{no_project}/messages", fields)[0] == 400
    assert api(endpoint, {**fields, "specialist_project_id": foreign})[0] == 400
    assert api(endpoint, fields)[0] == 202
    wait_idle(gateway)
    assert api(endpoint)[1]["messages"][-1]["specialist"]["specialist_project_id"] == project_id
    assert not api("conversations?specialist_id=alpha")[1]["conversations"]
    filtered = api(f"conversations?specialist_id=alpha&specialist_project_id={project_id}")[1]
    assert [c["id"] for c in filtered["conversations"]] == [chat]
    monkeypatch.setattr("onmyoji_daemon.agent_notification.monitor.web_recipient", lambda _root: {"id": OWNER})
    params = {"channel": "web", "project": project_id}
    preview = gateway.handle("telegram.instructions.preview", params)
    key = f"project:{project_id}:alpha"
    assert key in {row["id"] for row in preview["participants"]}
    local = gateway.handle("telegram.instructions.preview", {"channel": "web", "conversation": chat, "participant": key})
    shared = gateway.handle("telegram.instructions.preview", {**params, "participant": "alpha"})
    assert "INSTRUCAO_APENAS_LOCAL" in local["text"] and "INSTRUCAO_APENAS_LOCAL" not in shared["text"]
    assert "ORIENTACAO_DO_PROJETO" in local["text"] and "ORIENTACAO_DO_PROJETO" in shared["text"]
    assert api(endpoint, {"client_message_id": "g" * 16, "text": "Outro pedido", "specialist_id": "alpha"})[0] == 202
    wait_idle(gateway)
    starts = [p["developerInstructions"] for m, p in app.calls if m == "thread/start"]
    assert starts == [local["text"], shared["text"]]
    assert "specialist_project_id" not in api(endpoint)[1]["messages"][-1]["specialist"]


@pytest.mark.parametrize("failure", [None, "workspace", "folder", "disabled"])
def test_project_queue_uses_original_root_and_live_instructions(participants, tmp_path, failure):
    gateway, app, catalog, _, _ = participants
    first, second = tmp_path / "first", tmp_path / "second"
    package = _package(first / "team" / "alpha")
    _package(second / "team" / "alpha")
    store = gateway.store
    project = store.projects.create(OWNER, "Revisão", workspace=str(first), specialists_folder="team")
    chat = store.web_create(OWNER, project_id=project["id"])["id"]

    def enqueue(key):
        return store.web_submit(OWNER, chat, key * 16, "Revisar " + key, specialist_id="alpha", work_id="review",
                                specialist_project_id=project["id"],
                                resolve_specialist=lambda sid, work, source: catalog.resolve(sid, work, source).metadata())

    enqueue("a")
    store.projects.update(OWNER, project["id"], revision=project["revision"], changes={"workspace": str(second)})
    enqueue("b")
    with (package / "specialist.md").open("a", encoding="utf-8") as stream:
        stream.write("REVISADO_DEPOIS_DO_ENVIO")
    if failure == "disabled":
        _publish(catalog, tmp_path / "catalog", enabled=False)
    elif failure:
        missing = first if failure == "workspace" else first / "team"
        missing.rename(tmp_path / "moved")
    gateway._wake_worker("web:" + chat)
    wait_idle(gateway)
    if failure:
        history = store.web_history(OWNER, chat)
        assert history["queue_paused"] and not app.turns
        assert history["queued_message"]["specialist_error"] == "specialist_unavailable"
        assert history["queued_message"]["specialist_context_changed"] is True
        if failure == "disabled":
            _publish(catalog, tmp_path / "catalog")
        else:
            (tmp_path / "moved").rename(missing)
        resume_queue(gateway, OWNER, chat, history["queue_revision"])
        wait_idle(gateway)
    starts = [p for m, p in app.calls if m == "thread/start"]
    assert [p["cwd"] for p in starts] == [str(first), str(second)]
    assert "REVISADO_DEPOIS_DO_ENVIO" in starts[0]["developerInstructions"]
    assert "REVISADO_DEPOIS_DO_ENVIO" not in starts[1]["developerInstructions"]
    assert app.turns == 2
