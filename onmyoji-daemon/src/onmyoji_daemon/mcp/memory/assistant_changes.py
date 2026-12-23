"""Prévia e aplicação das decisões confirmadas no diálogo privado de memória."""
from __future__ import annotations

import json
from pathlib import Path

from .extractor import safe_text
from .store import MemoryStore, MemoryStoreError, instruction_revision, normalize_text


_FIELDS = ("applies_when", "instruction", "keywords")
_ACTIONS = ("create", "revise", "revoke", "restore", "change_scope", "merge", "split")
_LIMIT = 24


def _scope(value, project):
    scope = MemoryStore.scope(value)
    if scope not in ("", project):
        raise MemoryStoreError("Este escopo não está disponível na conversa.", code="invalid_scope")
    return scope


def _safe(rule):
    if not all(safe_text(value) for value in (rule["applies_when"], rule["instruction"], *rule["keywords"])):
        raise ValueError("A instrução contém conteúdo sensível ou não permitido.")


def _fields(item):
    if not isinstance(item, dict):
        raise ValueError("Instrução de memória inválida.")
    values = MemoryStore.fields(*(item.get(key) for key in _FIELDS))
    rule = dict(zip(_FIELDS, values))
    _safe(rule)
    return rule


def _current(store, db, identifier, project, seen):
    item = store.inspect(identifier, db=db)
    rule = item["instruction"]
    details = item["details"]
    _scope(details["scope"], project)
    if rule["id"] in seen:
        raise ValueError("A mesma memória aparece mais de uma vez na proposta.")
    seen.add(rule["id"])
    _safe(rule)
    return {**rule, "scope": details["scope"], "version": details["version"],
            "active": bool(details["active"])}, item["revision"]


def _stale():
    raise MemoryStoreError("A memória mudou. Revise a proposta novamente.", code="stale_revision")


def _prepare(store, db, project, changes, *, confirmed=False):
    """Reconstrói a proposta usando o banco como fonte de IDs, revisões e conteúdo histórico."""
    if not isinstance(changes, list) or not 1 <= len(changes) <= _LIMIT:
        raise ValueError("Envie de uma a 24 alterações por vez.")
    seen, destinations = set(), set()
    result = []
    count = 0
    for item in changes:
        if not isinstance(item, dict) or item.get("action") not in _ACTIONS:
            raise ValueError("Operação de memória inválida.")
        action = item["action"]
        current, revision, version = None, "", 0
        sources, parts = [], []
        if action == "create":
            if item.get("target", "") != "":
                raise ValueError("Uma criação não pode substituir uma memória.")
            scope = _scope(item.get("scope", project), project)
        else:
            current, revision = _current(store, db, item.get("target"), project, seen)
            if confirmed and revision != item.get("revision"):
                _stale()
            scope = current["scope"]
            if action != "restore" and not current["active"]:
                raise ValueError("Restaure a memória desativada antes de alterá-la.")
            if action not in ("change_scope", "restore") and item.get("scope", scope) != scope:
                raise ValueError("Use a mudança de escopo para mover uma memória.")

        active = action != "revoke"
        if action == "restore":
            version = item.get("version")
            rule = store.historical(current["id"], version, db=db)
            scope = _scope(rule["scope"], project)
            active = rule["active"]
            _safe(rule)
        elif action in ("revoke", "change_scope"):
            rule = current
            if action == "change_scope":
                scope = _scope(item.get("scope"), project)
        elif action == "split":
            requested = item.get("parts")
            if not isinstance(requested, list) or not 2 <= len(requested) <= _LIMIT:
                raise ValueError("A divisão precisa de duas a 24 instruções.")
            parts = [_fields(part) for part in requested]
            rule = parts[0]
        else:
            rule = _fields(item)
            if action == "merge":
                ids = item.get("sources")
                if not isinstance(ids, list) or not 1 <= len(ids) < _LIMIT:
                    raise ValueError("Selecione as outras memórias a unificar.")
                for identifier in ids:
                    source, expected = _current(store, db, identifier, project, seen)
                    if confirmed and expected != item.get("source_revisions", {}).get(source["id"]):
                        _stale()
                    if not source["active"] or source["scope"] != scope:
                        raise ValueError("Unifique somente memórias ativas do mesmo escopo.")
                    sources.append((source, expected))

        target = current["id"] if current else ""
        # Uma divisão ou união pode preservar o texto da principal. Desfazer restaura aquela
        # versão mesmo assim, junto com as outras instruções envolvidas.
        if (current and not (parts or sources) and current["scope"] == scope and current["active"] == active
                and (action != "restore" or version == current["version"])
                and all(rule[key] == current[key] for key in _FIELDS)):
            raise ValueError("A memória já está assim.")
        count += max(len(parts), 1) + len(sources)
        if count > _LIMIT:
            raise ValueError("A decisão pode afetar até 24 memórias.")
        # Até as linhas inativas reservam a condição. Nunca reutilize a de outra regra no lote,
        # pois isso impediria restaurar a versão anterior ao desfazer a operação.
        for index, part in enumerate(parts or [rule]):
            key = (scope, normalize_text(part["applies_when"]))
            if key in destinations or db.execute(
                "SELECT 1 FROM instructions WHERE scope=? AND applies_when_normalized=? AND id<>?",
                (*key, target if not index else ""),
            ).fetchone():
                raise MemoryStoreError("Outra memória já usa essa condição.", code="duplicate_condition")
            destinations.add(key)
        result.append({
            "action": action, "target": target, "scope": scope, "active": active, "version": version,
            **{key: rule[key] for key in _FIELDS}, "parts": parts, "current": current, "revision": revision,
            "sources": [row["id"] for row, _ in sources], "source_rules": [row for row, _ in sources],
            "source_revisions": {row["id"]: expected for row, expected in sources},
        })
    return result


def preview(root: Path, project: str, changes: list[dict]) -> list[dict]:
    """Vincula todas as alterações propostas às versões mostradas ao operador."""
    store = MemoryStore(root, project=None)
    with store.transaction() as db:
        return _prepare(store, db, store.scope(project), changes)


def _write(store, changes, options):
    for item in changes:
        action, target, scope = item["action"], item["target"], item["scope"]
        expected = item["revision"]
        if action == "restore":
            yield store.restore(target, item["version"], expected_revision=expected, **options)
        elif action == "revoke":
            yield store.revoke(target, expected_revision=expected, **options)
        else:
            for index, part in enumerate(item["parts"] or [item]):
                fields = [part[key] for key in _FIELDS]
                if target and not index:
                    yield store.revise(target, *fields, expected_revision=expected, scope=scope, **options)
                else:
                    yield store.learn(*fields, scope=scope, **options)
            for source, revision in item["source_revisions"].items():
                yield store.revoke(source, expected_revision=revision, **options)


def _inverse(db, original):
    if not isinstance(original, dict) or not isinstance(original.get("receipt"), str):
        raise ValueError("Identifique a decisão que deseja desfazer.")
    prior = db.execute("SELECT result FROM assistant_receipts WHERE receipt=?", (original["receipt"],)).fetchone()
    if not prior or json.loads(prior[0]) != original:
        raise ValueError("O recibo da decisão não confere.")
    changes = []
    for rule in original["rules"]:
        version = rule["version"]
        changes.append({"action": "restore" if version > 1 else "revoke", "target": rule["id"],
                        "revision": MemoryStore.revision(rule),
                        "scope": rule["scope"], "version": version - 1})
    return changes


def _commit(root, project, receipt, request, evidence, *, reverting):
    """O recibo e todas as versões são gravados juntos, mesmo se o Gateway cair antes da resposta."""
    store = MemoryStore(root, project=None)
    project = store.scope(project)
    receipt = store._text(receipt, "receipt", 1, 256)
    signature = instruction_revision({"project": project, "reverting": reverting, "request": request})
    with store.transaction(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS assistant_receipts (
            receipt TEXT PRIMARY KEY, signature TEXT NOT NULL, result TEXT NOT NULL)""")
        previous = db.execute("SELECT signature,result FROM assistant_receipts WHERE receipt=?", (receipt,)).fetchone()
        if previous:
            if previous["signature"] != signature:
                raise ValueError("Este recibo já identifica outra decisão.")
            return json.loads(previous["result"])
        if not safe_text(evidence):
            raise ValueError("A evidência contém conteúdo sensível ou não permitido.")
        changes = _inverse(db, request) if reverting else request
        prepared = _prepare(store, db, project, changes, confirmed=True)
        if not reverting and prepared != changes:
            _stale()

        # O recibo conserva apenas as referências necessárias para recuperar uma decisão ou desfazê-la.
        rules = []
        for saved in _write(store, prepared, {"origin": "assistant", "evidence": evidence, "db": db}):
            info = saved["details"]
            rules.append({"id": saved["instruction"]["id"], "version": info["version"],
                          "scope": info["scope"], "active": bool(info["active"])})
        result = {"receipt": receipt, "rules": rules}
        db.execute("INSERT INTO assistant_receipts VALUES (?,?,?)", (receipt, signature, json.dumps(result)))
        return result


def apply(root: Path, project: str, changes: list[dict], receipt: str, evidence: str) -> dict:
    """Aplica uma prévia já confirmada pelo Gateway, sob a revisão exata mostrada ao usuário."""
    return _commit(root, project, receipt, changes, evidence, reverting=False)


def undo(root: Path, project: str, receipt: str, original: dict) -> dict:
    """Restaura cada versão anterior e desativa criações, sem apagar nenhuma regra."""
    return _commit(root, project, receipt, original, "Desfazer alteração pelo assistente.", reverting=True)
