"""Decisões do operador no assistente de memória e recuperação entre os dois bancos."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest

from onmyoji_daemon.mcp.memory.assistant_changes import apply, preview, undo
from onmyoji_daemon.mcp.memory.store import MemoryStore, MemoryStoreError


PROJECT = "cedro"
QUOTE = "Agrupe os recibos por cliente."
RULE = {"applies_when": "Quando apresentar recibos.", "instruction": QUOTE,
        "keywords": ["recibos", "cliente", "agrupar"]}
OTHER = {"applies_when": "Quando apresentar faturas.", "instruction": "Agrupe as faturas por cliente.",
         "keywords": ["faturas", "cliente", "agrupar"]}


@pytest.fixture
def admin(tmp_path):
    return MemoryStore(tmp_path, project=None)


def test_preview_create_concurrent_receipt_undo_and_replay(tmp_path, admin):
    proposal = preview(tmp_path, PROJECT, [dict(RULE, action="create", keywords=["Recibos", "Cliente", "agrupar"])])
    assert proposal[0]["current"] is None and proposal[0]["keywords"] == RULE["keywords"]
    assert admin.list(10, 0)["total"] == 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, replay = pool.map(lambda _: apply(tmp_path, PROJECT, proposal, "criar", QUOTE), range(2))
    assert first == replay
    rule, = first["rules"]
    identifier = rule["id"]
    assert rule == dict(id=identifier, scope=PROJECT, version=1, active=True)
    assert MemoryStore(tmp_path).list(1, 0)["total"] == 0
    assert MemoryStore(tmp_path, project=PROJECT).get(identifier) == dict(RULE, id=identifier)
    assert admin.inspect(identifier)["details"]["origin"] == "assistant"
    assert admin.history(identifier)[0]["evidence"] == QUOTE
    restored = undo(tmp_path, PROJECT, "desfazer", json.loads(json.dumps(first)))
    assert restored == undo(tmp_path, PROJECT, "desfazer", first)
    assert restored["rules"] == [dict(rule, version=2, active=False)]
    assert apply(tmp_path, PROJECT, proposal, "criar", QUOTE) == first
    assert not admin.search("cliente", 1)["count"]
    assert not (tmp_path / "configs").exists()
    with admin.transaction() as db:
        assert all(QUOTE not in row[0] for row in db.execute("SELECT result FROM assistant_receipts"))


def test_revision_relocation_revoke_and_restore_use_saved_contents(tmp_path, admin):
    identifier = admin.learn(**RULE)["instruction"]["id"]

    def decide(action, **kwargs):
        proposal = preview(tmp_path, PROJECT, [dict(action=action, target=identifier, **kwargs)])
        assert proposal[0]["current"]["id"] == identifier
        return apply(tmp_path, PROJECT, proposal, action, QUOTE)["rules"][0]

    assert decide("revise", **OTHER)["version"] == 2
    assert admin.get(identifier) == dict(OTHER, id=identifier)
    assert decide("change_scope", scope=PROJECT)["scope"] == PROJECT
    assert not MemoryStore(tmp_path).search("faturas", 5)["count"]
    assert not decide("revoke")["active"]
    assert decide("restore", version=1, **OTHER) == dict(id=identifier, version=5, scope="", active=True)
    assert MemoryStore(tmp_path).get(identifier) == dict(RULE, id=identifier)
    assert [entry["operation"] for entry in admin.history(identifier)] == [
        "restore", "revoke", "revise", "revise", "create",
    ]
    disabled = preview(tmp_path, PROJECT, [dict(action="restore", target=identifier, version=4)])
    assert disabled[0]["active"] is False and disabled[0]["scope"] == PROJECT


def test_split_and_merge_preserve_identity_and_undo_all_changes(tmp_path, admin):
    original = dict(RULE, instruction="Agrupe os recibos e as faturas.")
    target = admin.learn(**original)["instruction"]["id"]
    split = preview(tmp_path, "", [dict(action="split", target=target, parts=[RULE, OTHER])])
    saved = apply(tmp_path, "", split, "dividir", QUOTE)
    first, second = saved["rules"]
    assert first["id"] == target and first["version"] == 2
    assert second["version"] == 1 and admin.search("cliente", 10)["count"] == 2
    source = second["id"]
    combined = preview(tmp_path, "", [dict(original, action="merge", target=target, sources=[source])])
    assert combined[0]["source_rules"][0]["instruction"] == OTHER["instruction"]
    merged = apply(tmp_path, "", combined, "unificar", QUOTE)
    assert merged["rules"] == [dict(first, version=3), dict(second, version=2, active=False)]
    assert admin.search("cliente", 10)["instructions"] == [dict(original, id=target)]
    undone = undo(tmp_path, "", "desfazer", merged)
    assert undone["rules"] == [dict(first, version=4), dict(second, version=3)]
    assert admin.get(target) == dict(RULE, id=target) and admin.get(source) == dict(OTHER, id=source)
    with pytest.raises(ValueError, match="mudou"):
        undo(tmp_path, "", "antigo", saved)


def test_invalid_split_rolls_back_even_failed_writes_and_allows_retry(tmp_path, admin, monkeypatch):
    identifier = admin.learn(**RULE)["instruction"]["id"]
    parts = [dict(RULE, instruction="Separe os recibos por cidade."), OTHER]
    proposal = preview(tmp_path, "", [dict(action="split", target=identifier, parts=parts)])

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("Interrupção simulada antes de gravar a segunda regra.")

    with monkeypatch.context() as patch:
        patch.setattr(MemoryStore, "learn", fail)
        with pytest.raises(sqlite3.OperationalError):
            apply(tmp_path, "", proposal, "lote", QUOTE)
    assert len(admin.history(identifier)) == 1
    assert admin.search("cliente", 5)["instructions"] == [dict(RULE, id=identifier)]
    result = apply(tmp_path, "", proposal, "lote", QUOTE)
    saved = undo(tmp_path, "", "desfazer", result)
    assert [r["active"] for r in saved["rules"]] == [True, False]
    assert admin.search("cliente", 5)["instructions"] == [dict(RULE, id=identifier)]


def test_merge_only_removing_duplicate_can_be_undone_without_editing_principal(tmp_path, admin):
    target = admin.learn(**RULE)["instruction"]["id"]
    second = admin.learn(**dict(RULE, applies_when="Quando exibir recibos."))["instruction"]["id"]
    proposal = preview(tmp_path, "", [dict(RULE, action="merge", target=target, sources=[second])])
    merged = apply(tmp_path, "", proposal, "unificar", QUOTE)
    assert admin.search("recibos", 5)["count"] == 1
    undo(tmp_path, "", "desfazer", merged)
    assert admin.search("recibos", 5)["count"] == 2
    assert admin.get(target) == dict(RULE, id=target)


def test_stale_source_prevents_merge_and_stale_target_blocks_undo(tmp_path, admin):
    first = admin.learn(**RULE)
    target = first["instruction"]["id"]
    second = admin.learn(**OTHER)["instruction"]["id"]
    proposal = preview(tmp_path, "", [dict(RULE, action="merge", target=target, sources=[second])])
    admin.revise(second, **dict(OTHER, instruction="Agrupe por bairro."))
    with pytest.raises(MemoryStoreError) as conflict:
        apply(tmp_path, "", proposal, "concorrente", QUOTE)
    assert conflict.value.code == "stale_revision"
    assert admin.inspect(target)["revision"] == first["revision"]
    assert admin.inspect(second)["details"]["active"]
    revoke = preview(tmp_path, "", [dict(action="revoke", target=target)])
    result = apply(tmp_path, "", revoke, "remover", QUOTE)
    admin.revise(target, **dict(RULE, instruction="Agrupe os recibos por data."))
    with pytest.raises(ValueError, match="mudou"):
        undo(tmp_path, "", "desfazer", result)
    assert not admin.inspect(target)["details"]["active"]


def test_no_access_to_unrelated_scope_or_earlier_project_in_history(tmp_path, admin):
    first = admin.learn(**RULE, scope="outra")
    target = first["instruction"]["id"]
    with pytest.raises(ValueError, match="escopo"):
        preview(tmp_path, PROJECT, [dict(action="revoke", target=target)])
    admin.revise(target, **RULE, scope=PROJECT)
    with pytest.raises(ValueError, match="escopo"):
        preview(tmp_path, PROJECT, [dict(action="restore", target=target, version=1)])
    move = preview(tmp_path, PROJECT, [dict(action="change_scope", target=target, scope="")])
    with pytest.raises(ValueError, match="escopo"):
        apply(tmp_path, "", move, "fora", QUOTE)
    moved = apply(tmp_path, PROJECT, move, "mover", QUOTE)
    with pytest.raises(ValueError, match="escopo"):
        undo(tmp_path, "", "voltar", moved)
    assert undo(tmp_path, PROJECT, "voltar", moved)["rules"][0]["scope"] == PROJECT


def test_unapproved_edited_snapshot_and_duplicate_condition_are_refused(tmp_path, admin):
    target = admin.learn(**RULE)["instruction"]["id"]
    proposal = preview(tmp_path, "", [dict(action="revoke", target=target)])
    proposal[0]["instruction"] = "Substituição indevida."
    with pytest.raises(ValueError, match="mudou"):
        apply(tmp_path, "", proposal, "alterada", QUOTE)
    assert admin.inspect(target)["details"]["active"]
    with pytest.raises(MemoryStoreError) as conflict:
        preview(tmp_path, "", [dict(RULE, action="create", applies_when="Quando APRESENTAR  recibos.")])
    assert conflict.value.code == "duplicate_condition"
    admin.revoke(target, expected_revision=admin.inspect(target)["revision"])
    with pytest.raises(ValueError, match="condição"):
        preview(tmp_path, "", [dict(RULE, action="create")])
    with pytest.raises(ValueError, match="desativada"):
        preview(tmp_path, "", [dict(action="revoke", target=target)])


def test_receipt_cannot_be_reassigned_or_forged_and_evidence_is_preserved(tmp_path, admin):
    proposal = preview(tmp_path, "", [dict(RULE, action="create")])
    with pytest.raises(ValueError, match="evidência"):
        apply(tmp_path, "", proposal, "mesmo", None)
    evidence = "Senha de acesso e encaminhamento para notas+entrada@example.org."
    original = apply(tmp_path, "", proposal, "mesmo", evidence)
    assert admin.history(original["rules"][0]["id"])[0]["evidence"] == evidence
    other = preview(tmp_path, "", [dict(OTHER, action="create")])
    with pytest.raises(ValueError, match="recibo"):
        apply(tmp_path, "", other, "mesmo", QUOTE)
    for invalid in [None, {}, {"receipt": "desconhecido"}, dict(original, rules=[])]:
        with pytest.raises(ValueError):
            undo(tmp_path, "", "desfazer", invalid)
    assert admin.list(5, 0)["total"] == 1


@pytest.mark.parametrize("changes", [
    None, [], [None], [dict(action="delete")], [dict(RULE, action="create", target="id")],
    [dict(RULE, action="create", scope="outro")], [dict(RULE, action="create", keywords=["curta"])],
    [dict(RULE, action="create", instruction="")],
    [dict(RULE, action="create")] * 2, [dict(RULE, action="create")] * 25,
])
def test_invalid_or_repeated_creation_is_refused(tmp_path, changes):
    with pytest.raises(ValueError):
        preview(tmp_path, PROJECT, changes)


def test_invalid_targets_versions_and_compound_changes(tmp_path, admin):
    target = admin.learn(**RULE)["instruction"]["id"]
    other = admin.learn(**OTHER, scope=PROJECT)["instruction"]["id"]
    for change in [
        dict(RULE, action="revise"), dict(OTHER, action="revise", scope=PROJECT),
        dict(action="restore", version=True), dict(action="restore", version=10),
        dict(action="split", parts=[RULE]), dict(action="split", parts=[RULE, None]),
        dict(RULE, action="merge", sources=[]), dict(RULE, action="merge", sources=[target]),
        dict(RULE, action="merge", sources=[other]),
    ]:
        with pytest.raises(ValueError):
            preview(tmp_path, PROJECT, [dict(change, target=target)])
    parts = [dict(RULE, applies_when=f"Quando listar recibos em {i}.") for i in range(24)]
    with pytest.raises(ValueError, match="até 24"):
        preview(tmp_path, PROJECT, [dict(action="split", target=target, parts=parts), dict(action="revoke", target=other)])
