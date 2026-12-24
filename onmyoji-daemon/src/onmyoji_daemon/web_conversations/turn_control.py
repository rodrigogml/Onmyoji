"""Parada vinculada à execução exibida e retomada independente da fila Web."""
from __future__ import annotations

import secrets

from .repository import WebConversationError, _validate_id


def _matches_turn(gateway, slot, run, destination: str, generation: int, token: str) -> bool:
    """A reserva já pode ser interrompida durante o preparo, antes da criação do turno."""
    if (not slot or slot.conversation_id != destination or slot.generation != generation
            or slot.done.is_set() or slot.cancel_requested or slot.inbox.get("origin") != "web"):
        return False
    active = slot.active
    if not active:
        return slot.identifier == token
    if (active.origin != "web" or active.channel_type != "web" or active.conversation_id != destination
            or active.generation != generation or active.execution_id != token or active.cancel_requested):
        return False
    if active.turn_id and (gateway.app_turns.get(active.thread_id) is not active
                           or getattr(gateway.app_server, "process_epoch", active.process_epoch) != active.process_epoch):
        return False
    if run:
        return run.slot is slot and not run.closing and run.active is active
    return slot.identifier == token and not active.completed.is_set()


def stop(gateway, owner: str, conversation: str, token: str) -> dict:
    """Confere posse e reserva antes de pausar. A espera do próprio turno envia a interrupção."""
    _validate_id(token)
    repository = gateway.store.web
    db = repository.db
    with gateway.store.lock, gateway.app_server_lock:
        owned = repository._owned(owner, conversation)
        repository._check_writable(repository._conversation(owned))
        destination, generation = owned[-2:]
        current = repository.turn_control(destination, generation)
        if db.execute("""SELECT 1 FROM web_queue_pauses WHERE gateway_id=? AND generation=? AND execution_id=?""",
                      (destination, generation, token)).fetchone():
            return current
        control = current["turn_control"]
        if control and control["token"] == token and control["state"] == "waiting_for_user":
            from ..specialists.delegation import cancel_waiting
            with repository._write():
                if cancel_waiting(db, destination, generation, token):
                    return repository.turn_control(destination, generation)
        slot = gateway._slots.get(destination)
        run = gateway._goal_runs().get(destination) if control and control["kind"] == "goal" else None
        if (not control or control["token"] != token or control["state"] != "running"
                or not _matches_turn(gateway, slot, run, destination, generation, token)):
            raise WebConversationError("turn_changed", "A execução exibida já mudou. Atualize a conversa.")
        with repository._write():
            db.execute("INSERT OR REPLACE INTO web_queue_pauses VALUES (?,?,?,?)",
                       (destination, generation, secrets.token_urlsafe(18), token))
            db.execute("UPDATE execution_turns SET web_stop_requested=1 WHERE execution_id=?", (token,))
            # Uma correção ainda sem envio volta à sua posição original e não orienta o próximo turno.
            db.execute("""UPDATE inbox_items SET route='queue' WHERE chat_id=? AND generation=? AND origin='web'
                AND state='pending' AND route='steer' AND execution_id IS NULL""", (destination, generation))
        slot.cancel_requested = True
        if slot.active:
            slot.active.cancel_requested = True
        if run:
            run.resume_project = False
            run.changed.set()
        return repository.turn_control(destination, generation)


def resume_queue(gateway, owner: str, conversation: str, revision: str) -> dict:
    """Libera apenas a pausa observada e mantém o estado da meta no App Server."""
    _validate_id(revision)
    repository = gateway.store.web
    with repository._write():
        owned = repository._owned(owner, conversation)
        repository._check_writable(repository._conversation(owned))
        destination, generation = owned[-2:]
        current = repository.turn_control(destination, generation)
        if current["queue_revision"] != revision:
            raise WebConversationError("queue_changed", "O estado da fila mudou. Atualize a conversa.")
        control = current["turn_control"]
        if control and control["state"] != "running":
            raise WebConversationError("turn_busy", "Aguarde a confirmação da interrupção.")
        repository.db.execute("DELETE FROM web_queue_pauses WHERE gateway_id=? AND generation=? AND revision=?",
                              (destination, generation, revision))
        result = repository.turn_control(destination, generation)
    gateway._wake_worker(destination)
    return result
