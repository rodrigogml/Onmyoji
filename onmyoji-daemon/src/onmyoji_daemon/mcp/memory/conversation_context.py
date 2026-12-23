"""Recortes autorizados do histórico Web para o diálogo de memória, separados da fila automática."""
from __future__ import annotations

import json
import re
import time

from .learning_queue import SUSPENDED, eligible


# O histórico é material de referência. Citar permissões, tokens ou senhas em
# uma discussão técnica não invalida as outras decisões contidas na mensagem.
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.S)
_CREDENTIAL = re.compile(
    r"""(?ix)
    (?: \b(?:senha|password|passwd|(?:access_|refresh_|id_)?token|(?:client_)?secret|
             api[_ -]?key|chave\ da\ api|totp|otp|credencial)
            \b ["']? \s* (?:[:=]|\bé\b|\bis\b) \s*
        | \b(?:bearer|basic)\s+
    )
    (?:"[^"\r\n]+"|'[^'\r\n]+'|[^\s,;]+)
    | \b(?:sk-|gh[pousr]_)[a-z0-9_-]{10,}
    | \beyJ[\w-]+\.[\w-]+\.[\w-]+
    | (?<=://)[^/\s:@]+:[^/\s@]+@
    | [\w.+-]{1,128}@[\w.-]{1,255}\.[a-z]{2,}
    | \b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b
    | (?:\b[a-z]:[\\/]users[\\/]|/(?:home|users)/)[^\s/\\]+
    | (?P<opaque>\b[a-z0-9+/_-]{36,}\b={0,2})
    """)
_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", re.I)


def redact_context(text: str) -> str:
    """Mascara valores prováveis sem tratar o trecho como uma solicitação de permissão."""
    def hide(match):
        value = match.group()
        if match.lastgroup == "opaque" and (_UUID.fullmatch(value) or len(set(value)) < 6):
            return value
        return "[oculto]"

    return _CREDENTIAL.sub(hide, _PRIVATE_KEY.sub("[oculto]", text))


class ConversationContext:
    """Seleciona o texto na origem, sob o mutex do Gateway e após verificar o proprietário.

    A sessão guarda os identificadores do recorte. Mensagens concluídas durante
    a análise só participam de uma próxima solicitação. A posição de leitura
    independe das sugestões e dos lotes da extração automática.
    """

    def __init__(self, queue, chat, owner):
        link = queue.binding(chat)
        if not chat.startswith("web:") or not link or link["owner"] != owner:
            raise ValueError("not_found")
        epoch = queue.epoch()
        if not epoch or queue.effective(chat, link["project"])["mode"] in SUSPENDED:
            raise ValueError("learning_disabled")
        self.db = queue.db
        self.chat = chat
        self.scope = dict(owner=owner, epoch=epoch, generation=link["generation"], project=link["project"])
        self.key = "memory-analysis:" + chat
        row = self.db.execute("SELECT value FROM gateway_checkpoints WHERE key=?", (self.key,)).fetchone()
        saved = json.loads(row[0]) if row else {}
        self.last = saved if saved.get("scope") == self.scope else {}

    def _rows(self, *, before=None, after=0, ids=None, text=False):
        # Apenas turnos admitidos ou anteriores à implantação da captura. Uma
        # lacuna na fila após a implantação pode ser uma recusa do operador.
        query = """SELECT m.id,m.sequence,m.role,i.turn_context,{content}
            FROM web_messages m JOIN inbox_items i ON i.id=m.inbox_id
            LEFT JOIN learning_inputs q ON q.inbox=i.id
            WHERE m.conversation_id=:conversation AND i.chat_id=:chat AND i.generation=:generation
              AND i.origin='web' AND i.state='done' AND m.state='completed'
              AND m.role IN ('user','assistant') AND m.log_only=0 AND m.intermediate=0 AND trim(m.text)!=''
              AND m.sequence>:after AND (:before IS NULL OR m.sequence<:before)
              AND (:ids IS NULL OR m.id IN (SELECT value FROM json_each(:ids)))
              AND ((q.chat=:chat AND q.generation=:generation AND q.epoch=:epoch AND q.project=:project
                    AND q.state NOT IN ('waiting','expired'))
                OR (q.inbox IS NULL AND i.global_sequence>0 AND i.global_sequence<=CAST(
                    (SELECT value FROM gateway_checkpoints WHERE key='learning:legacy') AS INTEGER)
                    AND EXISTS (SELECT 1 FROM execution_turns e WHERE e.execution_id=i.execution_id
                        AND e.state='terminal' AND e.user_cancelled=0 AND e.result IN ('completed','completed_silent'))
                    AND EXISTS (SELECT 1 FROM input_operations o WHERE o.inbox_id=i.id
                        AND o.execution_id=i.execution_id AND o.method IN ('turn/start','turn/steer')
                        AND o.state='accepted')))
            ORDER BY m.sequence DESC""".format(content="m.text" if text else "NULL")
        params = dict(self.scope, chat=self.chat, conversation=self.chat[4:], before=before, after=after,
                      ids=json.dumps(ids) if ids is not None else None)
        for identifier, sequence, role, raw, content in self.db.execute(query, params):
            try:
                context = json.loads(raw)
            except ValueError:
                continue
            if eligible(self.chat, "web", context):
                yield identifier, sequence, role, content

    def stats(self, cutoff):
        new = total = 0
        for _, sequence, _, _ in self._rows():
            total += 1
            new += sequence > self.last.get("through", 0)
        latest = self.db.execute("""SELECT id FROM memory_dialogs
            WHERE principal=? AND chat=? AND generation=? AND project=? AND epoch=?
              AND linked=1 AND updated>=? AND json_type(body,'$.analysis')='object'
            ORDER BY updated DESC LIMIT 1""", ("web:" + self.scope["owner"], self.chat, self.scope["generation"],
                                              self.scope["project"], self.scope["epoch"], cutoff)).fetchone()
        return dict(total=total, new=new, last_at=self.last.get("at"), last_id=latest[0] if latest else "")

    def page(self, before=None):
        if before is not None and (type(before) is not int or not 0 < before < 2**63):
            raise ValueError("invalid_request")
        items = []
        for identifier, sequence, role, text in self._rows(before=before, text=True):
            if len(items) == 50:
                return {"items": items[::-1], "before": items[-1]["sequence"]}
            preview = redact_context(text.strip())
            items.append(dict(id=identifier, sequence=sequence, role=role,
                              text=preview[:260] + ("…" if len(preview) > 260 else "")))
        return {"items": items[::-1], "before": None}

    def select(self, kind, ids):
        after = self.last.get("through", 0) if kind == "since" else 0
        rows = list(self._rows(after=after, ids=ids or None))
        if ids and len(rows) != len(set(ids)):
            raise ValueError("selection_expired")
        if not rows:
            return None
        return ([row[0] for row in reversed(rows)],
                dict(kind=kind, total=len(rows), through=rows[0][1], redacted=0))

    def read(self, ids):
        rows = list(self._rows(ids=ids, text=True))
        if [row[0] for row in reversed(rows)] != ids:
            raise ValueError("selection_expired")
        return [{"role": role, "text": text.strip()} for _, _, role, text in reversed(rows)]

    def complete(self, through):
        # Uma retomada de um lote antigo não pode fazer o cursor retroceder.
        if through >= self.last.get("through", 0):
            value = dict(scope=self.scope, through=through, at=time.time())
            self.db.execute("INSERT OR REPLACE INTO gateway_checkpoints(key,value) VALUES (?,?)",
                            (self.key, json.dumps(value)))
