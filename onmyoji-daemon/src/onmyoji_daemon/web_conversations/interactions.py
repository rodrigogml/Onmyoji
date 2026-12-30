"""Falas de delegação na cronologia Web, fora do histórico do modelo e do Log do Trabalho."""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
import time

from ..specialists import SpecialistCatalog, SpecialistError


# Mesmas posições de uma mensagem para a paginação conjunta. O corpo só é
# convertido em conteúdo público após aplicar a proteção vigente.
COLUMNS = """id,sequence,'specialist_interaction',body,'completed',NULL,NULL,created_at,created_at,
    NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,header,NULL,NULL,NULL,NULL,NULL,0,NULL,NULL,NULL"""

# Ler apenas os participantes durante a listagem, sem decodificar entradas e resultados.
AUTHORS = """SELECT a.conversation_id,a.author,m.id,m.created_at FROM web_specialist_replies a
    JOIN web_messages m ON m.id=a.message_id WHERE m.log_only=0
    UNION ALL SELECT conversation_id,json_extract(header,'$.specialist'),id,created_at
        FROM web_specialist_interactions WHERE phase='request'
    UNION ALL SELECT conversation_id,json_extract(header,'$.caller'),id,created_at
        FROM web_specialist_interactions WHERE phase='request' AND json_type(header,'$.caller')='object'"""

_HIDDEN = "[oculto]"
# Um título curto pode se repetir milhares de vezes em uma lista. O ganho
# visual não deve tornar o histórico maior que a resposta aceita pelo painel.
_TITLE_BYTES = 64 * 1024
_SECRET = (r"(?:password|passwd|senha|token|secret|segredo|api[-_ ]?key|app[-_ ]?key|private[-_ ]?key|"
           r"chave[-_ ]?privada|credential|credencial|authorization|cookie)")
_SECRET_FIELD = re.compile(_SECRET, re.I)
_PERSONAL_FIELD = re.compile(r"(?:^|[_ .-])(?:e-?mail|cpf|cnpj|telefone|celular|phone|mobile|ssn)(?:$|[_ .-])", re.I)
_ASSIGNMENT = re.compile(
    rf"""(\b[\w-]{{0,64}}{_SECRET}[\w-]{{0,64}}["']?\s*[:=]\s*)"""
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|(?:Bearer|Basic)\s+\S+|[^\s,;}\]]+)""",
    re.I,
)
_FREE_TEXT = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-]*PRIVATE KEY-----|\Z)"
    r"|\b(?:Bearer|Basic)\s+[a-z0-9+/_.=~-]+"
    r"|\b(?:sk-|gh[pousr]_|github_pat_)[\w-]{12,}"
    r"|(?<![\w.+-])[\w.+-]{1,254}@[\w.-]+\.[a-z]{2,}"
    r"|(?:\+55\s*)?\(\d{2}\)\s*\d{4,5}[- ]?\d{4}\b"
    r"|\b(?:\d{3}\.?\d{3}\.?\d{3}-?\d{2}|\d\d\.?\d{3}\.?\d{3}/?\d{4}-?\d{2})\b",
    re.I,
)
_SIGNED_URL = re.compile(r"""(https?://[^\s?"'<>]+)\?[^\s"'<>]+""")
_PARTICIPANT_FIELDS = ("specialist_id", "specialist_project_id", "name", "version", "revision", "work_id")


def migrate_web_interactions(db: sqlite3.Connection) -> None:
    """Cada fase é imutável por chamada. Cópias de histórico não têm vínculo operacional."""
    db.execute("""CREATE TABLE IF NOT EXISTS web_specialist_interactions(
        conversation_id TEXT NOT NULL REFERENCES web_conversations(id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL, id TEXT NOT NULL UNIQUE,
        message_id TEXT NOT NULL REFERENCES web_messages(id) ON DELETE CASCADE,
        execution_id TEXT, call_id TEXT, phase TEXT NOT NULL CHECK(phase IN ('request','response')),
        header TEXT NOT NULL, body TEXT NOT NULL, created_at REAL NOT NULL,
        PRIMARY KEY(conversation_id,sequence), UNIQUE(execution_id,call_id,phase)
    )""")


def current_protection(store) -> str:
    """Obtém a preferência no início da leitura. Uma configuração ilegível não expõe dados."""
    settings = store.project_settings() if store.project_settings else None
    root = getattr(settings, "root", None)
    if root is None:
        return "off"
    try:
        return SpecialistCatalog(root).delegation_settings()["protection"]
    except SpecialistError:
        return "hidden"


def _pointer(base, key):
    return base + "/" + str(key).replace("~", "~0").replace("/", "~1")


def _schemas(root, schemas):
    """Considera alternativas e referências locais, sem ler recursos externos."""
    seen = set()
    pending = list(schemas)
    while pending:
        schema = pending.pop()
        if not isinstance(schema, dict) or id(schema) in seen:
            continue
        seen.add(id(schema))
        yield schema
        for kind in ("allOf", "oneOf", "anyOf"):
            pending.extend(schema.get(kind, ()))
        ref = schema.get("$ref")
        if isinstance(ref, str) and (ref == "#" or ref.startswith("#/")):
            target = root
            for part in ref.split("/")[1:]:
                part = part.replace("~1", "/").replace("~0", "~")
                target = target.get(part) if isinstance(target, dict) else None
            pending.append(target)


def _body(payload, schema):
    """Registra as anotações dos campos presentes, sem depender da próxima versão do pacote."""
    titles, private = {}, []
    remaining = _TITLE_BYTES

    def visit(value, path, candidates):
        nonlocal remaining
        rules = list(_schemas(schema, candidates))
        if not rules:
            return
        for rule in rules:
            if (rule.get("x-private") or rule.get("x-sensitive") or rule.get("writeOnly")
                    or rule.get("format") == "password"):
                private.append(path)
            title = rule.get("title")
            if remaining and path and isinstance(title, str) and len(title) <= 80 and title.strip():
                size = len(json.dumps([path, title]))
                if size <= remaining:
                    titles[path] = title.strip()
                    remaining -= size
        if isinstance(value, dict):
            for key, member in value.items():
                visit(member, _pointer(path, key), (
                    rule.get("properties", {}).get(key, rule.get("additionalProperties")) for rule in rules))
        elif isinstance(value, list):
            for index, member in enumerate(value):
                children = []
                for rule in rules:
                    prefix = rule.get("prefixItems", ())
                    items = rule.get("items")
                    children.append(prefix[index] if index < len(prefix) else items)
                visit(member, _pointer(path, index), children)

    if schema:
        visit(payload, "", [schema])
    return json.dumps({"payload": payload, "titles": titles, "private": private},
                      ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def _scrub_text(text):
    text = _SIGNED_URL.sub(r"\1?[oculto]", text)
    text = _ASSIGNMENT.sub(r"\1[oculto]", text)
    return _FREE_TEXT.sub(_HIDDEN, text)


def _protected(fields):
    private, titles = set(fields["private"]), {}

    def visit(value, path):
        if path in private:
            return _HIDDEN
        if path in fields["titles"]:
            titles[path] = _scrub_text(fields["titles"][path])
        if isinstance(value, dict):
            result = {}
            for i, (key, member) in enumerate(value.items()):
                if _scrub_text(key) != key:
                    # Chaves de mapas dinâmicos também podem conter dados pessoais.
                    result[f"{_HIDDEN} {i + 1}"] = _HIDDEN
                elif _SECRET_FIELD.search(key) or _PERSONAL_FIELD.search(key) or key == "raw":
                    result[key] = _HIDDEN
                else:
                    result[key] = visit(member, _pointer(path, key))
            return result
        if isinstance(value, list):
            return [visit(member, _pointer(path, i)) for i, member in enumerate(value)]
        return _scrub_text(value) if isinstance(value, str) else value

    return visit(fields["payload"], ""), titles


def present(header, body, protection):
    """A mesma representação alimenta a tela, a busca, a leitura individual e a exportação."""
    event = json.loads(header)
    payload, titles = {}, {}
    if protection in ("off", "sensitive"):
        fields = json.loads(body)
        payload, titles = _protected(fields) if protection == "sensitive" else (fields["payload"], fields["titles"])
    if not isinstance(payload, dict) or protection not in ("off", "sensitive"):
        payload = {"summary": _HIDDEN, "result": _HIDDEN} if event["phase"] == "response" else {"inputs": _HIDDEN}
    return {**event, "payload": payload, "titles": titles, "protection": protection}


def search_text(header, body, protection):
    event = present(header, body, protection)
    return " ".join((event["work_id"], event["work_name"], event["specialist"]["name"],
                     (event["caller"] or {}).get("name", ""), event["status"],
                     json.dumps(event["payload"], ensure_ascii=False), *event["titles"].values()))


def activity_details(details, protection):
    """Prévias MCP truncadas não permitem reconstituir com segurança as marcações de privacidade."""
    if protection != "off" and (details.get("server") == "onmyoji_specialists"
                                or details.get("tool") in ("list_specialists", "get_specialist", "call_specialist")):
        return {key: details[key] for key in ("server", "tool", "duration_ms") if key in details}
    return details


def _participant(metadata):
    if not metadata:
        return None
    return {key: metadata[key] for key in _PARTICIPANT_FIELDS if key in metadata}


def record(web, execution_id, call_id, *, phase, caller, specialist, work_id, payload, work_name="", schema=None, status=""):
    """Usa a transação do Gateway e aceita cada fase uma vez, sem publicar IDs operacionais."""
    if not execution_id or not call_id or not isinstance(payload, dict):
        return False
    db = web.db
    identifier = secrets.token_urlsafe(18)
    if phase == "request":
        anchor = db.execute("""SELECT m.conversation_id,m.id FROM execution_turns e
            JOIN inbox_items i ON i.execution_id=e.execution_id AND i.origin='web' AND i.route!='steer'
            JOIN web_messages m ON m.inbox_id=i.id AND m.role='user'
            JOIN web_conversations w ON w.id=m.conversation_id AND w.gateway_id=e.conversation_id
            JOIN conversations c ON c.chat_id=w.gateway_id AND c.generation=e.generation
            WHERE e.execution_id=? AND e.state='active' AND e.user_cancelled=0 AND i.generation=e.generation
            ORDER BY m.sequence LIMIT 1""", (execution_id,)).fetchone()
        if not anchor or not specialist:
            return False
        conversation, message = anchor
        header = {"call_id": identifier, "caller": _participant(caller), "specialist": _participant(specialist),
                  "work_id": work_id, "work_name": work_name or work_id}
        status = status or "requested"
    elif phase == "response":
        request = db.execute("""SELECT conversation_id,message_id,header FROM web_specialist_interactions
            WHERE execution_id=? AND call_id=? AND phase='request'""", (execution_id, call_id)).fetchone()
        if not request:
            return False
        conversation, message, raw_header = request
        header = json.loads(raw_header)
        result = payload.get("result")
        status = status or (result.get("status") if isinstance(result, dict) else None) or "failed"
    else:
        return False
    header.update(phase=phase, status=status)
    now = time.time()
    inserted = db.execute("""INSERT INTO web_specialist_interactions
        (conversation_id,sequence,id,message_id,execution_id,call_id,phase,header,body,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(execution_id,call_id,phase) DO NOTHING""",
        (conversation, web._sequence(conversation), identifier, message, execution_id, call_id, phase,
         json.dumps(header, ensure_ascii=True), _body(payload, schema), now))
    if inserted.rowcount:
        db.execute("UPDATE web_conversations SET updated_at=? WHERE id=?", (now, conversation))
    return bool(inserted.rowcount)


def close_pending(web, execution, cancelled):
    """Ao encerrar um turno sem retorno, deixa a lacuna explícita sem inventar resultado do especialista."""
    pending = web.db.execute("""SELECT p.call_id FROM web_specialist_interactions p
        WHERE p.execution_id=? AND p.phase='request' AND NOT EXISTS (
            SELECT 1 FROM web_specialist_interactions r WHERE r.execution_id=p.execution_id
            AND r.call_id=p.call_id AND r.phase='response') ORDER BY p.sequence DESC""", (execution,)).fetchall()
    for (call_id,) in pending:
        status = "cancelled" if cancelled else "interrupted"
        summary = "Chamada cancelada." if cancelled else "O turno terminou sem uma resposta confirmada do especialista."
        record(web, execution, call_id, phase="response", caller=None, specialist=None, work_id=None,
               payload={"summary": summary, "result": {"status": status}})


def copy_to_fork(db, source, target, through, messages):
    """Recria as referências públicas da cópia e deixa as sessões privadas com a origem."""
    calls = {}
    rows = db.execute("""SELECT sequence,message_id,phase,header,body,created_at FROM web_specialist_interactions
        WHERE conversation_id=? AND sequence<=? ORDER BY sequence""", (source, through))
    for sequence, message, phase, raw_header, body, created in rows:
        if message not in messages:
            continue
        header = json.loads(raw_header)
        identifier = secrets.token_urlsafe(18)
        header["call_id"] = calls.setdefault(header["call_id"], identifier)
        db.execute("""INSERT INTO web_specialist_interactions
            (conversation_id,sequence,id,message_id,phase,header,body,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", (target, sequence, identifier, messages[message], phase, json.dumps(header),
                                         body, created))
