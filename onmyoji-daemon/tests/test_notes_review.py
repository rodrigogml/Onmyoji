"""Contratos da revisão de Notas e do acesso local do agente."""

import asyncio
import base64
import os
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import shutil
import sqlite3

from PIL import Image
import pytest

from onmyoji_daemon.mcp.notes import NotesToolRegistry
from onmyoji_daemon.notes.contracts import NotesError
from onmyoji_daemon.notes.merge import review_blocks
from onmyoji_daemon.notes.service import DAY, HISTORY_DAYS, SCHEMA, Notes


def portal(notes, action, **args):
    return notes.execute(action, args)


def policy(notes, page, access="edit", review_required=True):
    return portal(notes, "note-policy", id=page["id"], revision=page["revision"],
                  access=access, review_required=review_required)


def mode(notes, value):
    config = portal(notes, "mcp-config")
    return portal(notes, "configure-mcp", mode=value, revision=config["revision"])


def make_note(notes, body, title="Pesquisa", parent=None, access="edit"):
    page = portal(notes, "create", title=title, parent=parent)
    if body:
        page = portal(notes, "save", id=page["id"], revision=page["revision"], body=body)
    return policy(notes, page, access=access)


def agent_edit(mcp, page, key, body):
    return mcp.call("notes.edit", {"id": page["id"], "base_version": page["version"], "body": body, "request_id": key})


def apply(notes, review, *decisions):
    return portal(notes, "apply-review", proposal=review["id"], note_revision=review["note_revision"],
                  revision=review["revision"], decisions=list(decisions))


def test_migration_keeps_phase_one_content_search_and_revision(tmp_path):
    notes = Notes(tmp_path)
    notes.directory.mkdir(parents=True)
    identifier = "a" * 32
    with sqlite3.connect(notes.path) as db:
        for statement in SCHEMA:
            db.execute(statement)
        db.execute("PRAGMA user_version = 1")
        db.execute("INSERT INTO notes VALUES (?, NULL, 'Reunião', 'reuniao', 3, 2, NULL)", (identifier,))
        db.execute("INSERT INTO versions VALUES (?, 2, 'Pauta', 100, NULL)", (identifier,))
        db.execute("INSERT INTO note_search VALUES (?, 'Reunião', 'Pauta')", (identifier,))
    assert portal(notes, "mcp-config") == {"mode": "off", "revision": 1}
    page = portal(notes, "page", id=identifier)
    assert (page["body"], page["revision"], page["review_required"], page["access"]) == ("Pauta", 3, True, "none")
    assert portal(notes, "search", query="reuniao")["results"][0]["id"] == identifier
    assert portal(notes, "history", id=identifier)["versions"][0]["origin"] == "user"
    assert portal(Notes(tmp_path), "page", id=identifier) == page


def test_mcp_search_respects_private_parents_and_disabling_is_live(tmp_path):
    notes = Notes(tmp_path)
    mcp = NotesToolRegistry(tmp_path)
    assert mcp.definitions() == []
    parent = make_note(notes, "segredo reunião", title="Pai privado", access="none")
    child = make_note(notes, "reunião da equipe", title="Filha", parent=parent["id"], access="read")
    assert mcp.definitions() == []
    with pytest.raises(NotesError) as error:
        mcp.call("notes.get", {"id": child["id"]})
    assert error.value.code == "mcp_disabled"

    mode(notes, "read")
    assert {tool["name"] for tool in mcp.definitions()} == {"notes.search", "notes.get"}
    found = mcp.call("notes.search", {"query": "REUNIAO"})["results"]
    assert [item["id"] for item in found] == [child["id"]]
    assert found[0]["path"] == ["Filha"]
    assert mcp.call("notes.get", {"id": child["id"]})["path"] == ["Filha"]
    with pytest.raises(NotesError) as error:
        mcp.call("notes.get", {"id": parent["id"]})
    assert error.value.code == "not_found"
    mode(notes, "review")
    with pytest.raises(NotesError) as error:
        agent_edit(mcp, child, "private", "Novo texto")
    assert error.value.code == "not_found"
    mode(notes, "off")
    assert mcp.definitions() == []
    with pytest.raises(NotesError) as error:
        mcp.call("notes.search", {"query": "reunião"})
    assert error.value.code == "mcp_disabled"


def test_partial_review_preserves_user_edits_and_requires_explicit_conflict_resolution(tmp_path):
    notes = Notes(tmp_path)
    mcp = NotesToolRegistry(tmp_path)
    mode(notes, "review")
    page = make_note(notes, "Introdução\n\nCentro\n\nConclusão\n")
    submitted = agent_edit(mcp, page, "review-1", "Início sugerido\n\nCentro\n\nFecho sugerido\n")
    assert submitted["status"] == "pending"
    assert portal(notes, "page", id=page["id"])["version"] == page["version"]
    assert portal(notes, "search", query="sugerido")["results"] == []
    assert portal(notes, "tree")["notes"][0]["pending"] == 1

    own = portal(notes, "save", id=page["id"], revision=page["revision"], body="Início humano\n\nCentro humano\n\nConclusão\n")
    review = portal(notes, "review", proposal=submitted["proposal"])
    conflict, clean = review["blocks"]
    assert (conflict["state"], conflict["base"], conflict["current"], conflict["proposed"]) == (
        "conflict", "Introdução\n", "Início humano\n", "Início sugerido\n")
    assert clean["state"] == "clean"
    with pytest.raises(NotesError) as error:
        apply(notes, review, {"id": conflict["id"], "action": "accept"})
    assert error.value.code == "invalid_input"

    newer = portal(notes, "save", id=page["id"], revision=own["revision"],
                   body=own["body"].replace("Centro humano", "Centro atualizado"))
    with pytest.raises(NotesError) as error:
        apply(notes, review, {"id": clean["id"], "action": "accept"})
    assert error.value.code == "conflict"
    refreshed = portal(notes, "review", proposal=submitted["proposal"])
    partial = apply(notes, refreshed, {"id": clean["id"], "action": "accept"})
    assert partial["status"] == "pending"
    assert partial["page"]["version"] == newer["version"] + 1
    assert partial["page"]["body"] == "Início humano\n\nCentro atualizado\n\nFecho sugerido\n"

    remaining = portal(notes, "review", proposal=submitted["proposal"])
    assert [block["id"] for block in remaining["blocks"]] == [conflict["id"]]
    result = apply(notes, remaining, {"id": conflict["id"], "action": "edit", "body": "Início combinado"})
    assert result["status"] == "resolved"
    assert result["page"]["body"] == "Início combinado\n\nCentro atualizado\n\nFecho sugerido\n"
    assert portal(notes, "tree")["notes"][0]["pending"] == 0
    assert portal(notes, "search", query="combinado")["results"][0]["id"] == page["id"]
    assert portal(notes, "history", id=page["id"])["versions"][0]["origin"] == "review"
    with pytest.raises(NotesError) as error:
        apply(notes, remaining, {"id": conflict["id"], "action": "keep"})
    assert error.value.code == "review_finished"


def test_multiple_proposals_idempotency_and_no_op_resolution(tmp_path):
    notes = Notes(tmp_path)
    mode(notes, "review")
    mcp = NotesToolRegistry(tmp_path)
    page = make_note(notes, "Pauta\n")

    def replay(_):
        return agent_edit(NotesToolRegistry(tmp_path), page, "repeatable", "Pauta aprovada\n")

    with ThreadPoolExecutor(max_workers=2) as workers:
        a, b = workers.map(replay, range(2))
    assert a == b
    with pytest.raises(NotesError, match="outro conteúdo"):
        agent_edit(mcp, page, "repeatable", "Outro assunto\n")
    other = agent_edit(mcp, page, "other", "Pauta reservada\n")
    assert len(portal(notes, "proposals", id=page["id"])["proposals"]) == 2
    review = portal(notes, "review", proposal=a["proposal"])
    first = apply(notes, review, {"id": review["blocks"][0]["id"], "action": "accept"})["page"]
    review = portal(notes, "review", proposal=other["proposal"])
    assert review["blocks"][0]["state"] == "conflict"
    rejected = apply(notes, review, {"id": review["blocks"][0]["id"], "action": "keep"})["page"]
    assert rejected["version"] == first["version"]

    new = agent_edit(mcp, first, "equivalent", "Pauta publicada\n")
    official = portal(notes, "save", id=first["id"], revision=first["revision"], body="Pauta publicada\n")
    review = portal(notes, "review", proposal=new["proposal"])
    assert review["blocks"][0]["state"] == "already_applied"
    assert apply(notes, review)["page"]["version"] == official["version"]


def test_direct_write_requires_both_permissions_and_refuses_stale_versions(tmp_path):
    notes = Notes(tmp_path)
    mcp = NotesToolRegistry(tmp_path)
    mode(notes, "review")
    page = make_note(notes, "Regra vigente\n")
    page = policy(notes, page, review_required=False)
    waiting = agent_edit(mcp, page, "still-review", "Primeira proposta\n")
    assert waiting["status"] == "pending"
    mode(notes, "direct")
    written = agent_edit(mcp, page, "direct", "Gravação direta\n")
    assert written["status"] == "applied"
    assert agent_edit(mcp, page, "direct", "Gravação direta\n") == written
    assert portal(notes, "history", id=page["id"])["versions"][0]["origin"] == "agent"
    with pytest.raises(NotesError) as error:
        agent_edit(mcp, page, "stale", "Outra versão\n")
    assert error.value.code == "conflict"
    assert portal(notes, "proposals", id=page["id"])["proposals"][0]["id"] == waiting["proposal"]
    latest = portal(notes, "page", id=page["id"])
    protected = policy(notes, latest)
    assert agent_edit(mcp, protected, "protected", "Mais uma proposta\n")["status"] == "pending"


def test_pinned_base_images_survive_history_pruning_backup_and_trash(tmp_path):
    now = [500 * DAY]
    notes = Notes(tmp_path / "instance", lambda: now[0])
    mcp = NotesToolRegistry(tmp_path / "instance")
    mcp.notes.clock = lambda: now[0]
    mode(notes, "review")
    payload = BytesIO()
    Image.new("RGB", (1, 1)).save(payload, format="PNG")
    encoded = base64.b64encode(payload.getvalue()).decode()
    image = portal(notes, "upload", content=encoded, _owner="admin")["id"]
    body = f"![Figura](onmyoji-image:{image})\n\nConclusão\n"
    page = portal(notes, "create", title="Imagem e revisão")
    page = portal(notes, "save", id=page["id"], revision=page["revision"], body=body, _owner="admin")
    page = policy(notes, page)
    proposal = agent_edit(mcp, page, "image", body.replace("Conclusão", "Resultado"))
    latest = portal(notes, "save", id=page["id"], revision=page["revision"], body="Texto novo\n\nConclusão\n")
    now[0] += (HISTORY_DAYS + 1) * DAY
    notes.maintain()
    assert len(portal(notes, "history", id=page["id"])["versions"]) == 1
    assert portal(notes, "asset", id=image)["content"] == encoded
    snapshot = Notes(tmp_path / "restored", lambda: now[0])
    shutil.copytree(notes.directory, snapshot.directory)
    portal(snapshot, "send-to-trash", id=page["id"], revision=latest["revision"])
    with pytest.raises(NotesError) as error:
        portal(snapshot, "review", proposal=proposal["proposal"])
    assert error.value.code == "in_trash"
    portal(snapshot, "restore-page", id=page["id"])
    restored = portal(snapshot, "review", proposal=proposal["proposal"])
    assert restored["blocks"][0]["state"] == "clean"
    finished = apply(snapshot, restored, {"id": restored["blocks"][0]["id"], "action": "accept"})
    assert finished["page"]["body"] == "Texto novo\n\nResultado\n"
    snapshot.maintain()
    assert not (snapshot.directory / "images" / image).exists()
    second = agent_edit(mcp, latest, "purge", "Versão posterior\n")
    portal(notes, "send-to-trash", id=page["id"], revision=latest["revision"])
    portal(notes, "purge", id=page["id"], confirm=True)
    with pytest.raises(NotesError) as error:
        portal(notes, "review", proposal=second["proposal"])
    assert error.value.code == "not_found"


def test_one_human_replacement_groups_multiple_suggested_changes():
    base = "A\nB\nC\nD\nE\n"
    current = "A\nTexto humano\nE\n"
    proposal = "A\nMudança B\nC\nMudança D\nE\n"
    block, = review_blocks(base, current, proposal, set())
    assert block.parts == (0, 1)
    assert block.state == "conflict"
    assert (block.start, block.end) == (1, 2)
    assert block.proposed == "Mudança B\nC\nMudança D\n"


def test_incompatible_insertions_at_the_same_point_conflict():
    base = "A\nB\n"
    block, = review_blocks(base, "A\nHumano\nB\n", "A\nAgente\nB\n", set())
    assert (block.state, block.current, block.proposed) == ("conflict", "Humano\n", "Agente\n")


def test_mcp_stdio_rechecks_permissions_after_tool_discovery(tmp_path):
    pytest.importorskip("mcp")
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    notes = Notes(tmp_path)
    page = make_note(notes, "Texto vigente.")
    source = str(Path(__file__).resolve().parents[1] / "src")
    inherited = os.environ.get("PYTHONPATH")
    environment = {**os.environ, "PYTHONPATH": source + (os.pathsep + inherited if inherited else "")}
    parameters = StdioServerParameters(command=sys.executable, env=environment,
                                       args=["-B", "-m", "onmyoji_daemon.mcp.server", "--onmyoji-root", str(tmp_path)])

    async def verify():
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer, read_timeout_seconds=15) as session:
                await session.initialize()
                assert not any(tool.name.startswith("notes.") for tool in (await session.list_tools()).tools)
                mode(notes, "review")
                assert {tool.name for tool in (await session.list_tools()).tools if tool.name.startswith("notes.")} == {
                    "notes.search", "notes.get", "notes.edit"}
                read = await session.call_tool("notes.get", {"id": page["id"]})
                assert not read.is_error and read.structured_content["body"] == "Texto vigente."
                args = {"id": page["id"], "base_version": read.structured_content["version"],
                        "body": "Texto proposto.", "request_id": "stdio-review"}
                result = await session.call_tool("notes.edit", args)
                assert not result.is_error and result.structured_content["status"] == "pending"
                assert portal(notes, "page", id=page["id"])["body"] == "Texto vigente."
                mode(notes, "off")
                denied = await session.call_tool("notes.edit", args)
                assert denied.is_error and denied.structured_content["error"]["code"] == "mcp_disabled"
                assert not any(tool.name.startswith("notes.") for tool in (await session.list_tools()).tools)

    asyncio.run(verify())


def test_limits_pending_proposals_and_releases_slot_when_resolved(tmp_path):
    notes = Notes(tmp_path)
    mcp = NotesToolRegistry(tmp_path)
    mode(notes, "review")
    page = make_note(notes, "Base")
    pending = [agent_edit(mcp, page, str(number), f"Texto {number}") for number in range(10)]
    with pytest.raises(NotesError) as error:
        agent_edit(mcp, page, "extra", "Texto adicional")
    assert error.value.code == "proposal_limit"
    first = portal(notes, "review", proposal=pending[0]["proposal"])
    apply(notes, first, {"id": first["blocks"][0]["id"], "action": "keep"})
    assert agent_edit(mcp, page, "extra", "Texto adicional")["status"] == "pending"
