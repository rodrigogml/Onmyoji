"""Avisos do portal e entrega assíncrona ao serviço de push de cada navegador."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from contextlib import suppress

from ..agent_notification.monitor import web_recipient
from ..instance import identity
from ..rpc import RpcError
from .notification_store import NotificationStore, PUSH_TTL, TEST
from .web_push import WebPush, contact, validate_subscription


PATH = "/api/conversations/notifications"


def _error(status: int, code: str, message: str) -> tuple[int, dict]:
    return status, {"error": {"code": code, "message": message}}


def _device(owner, token) -> str:
    # O identificador exibido no catálogo permite remover, mas não reclamar avisos de outra instalação.
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ValueError
    return hashlib.sha256(f"{owner}:{token}".encode()).hexdigest()[:32]


class WebNotifications:
    def __init__(self, gateway):
        self.gateway = gateway
        self.root = gateway.settings.root
        self.store = NotificationStore(gateway.store.web)
        self.push = WebPush(self.root)
        self.wake = threading.Event()
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, name="web-notifications", daemon=True)

    def close(self):
        self.stopped.set()
        self.wake.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=2)

    def dispatch(self, owner: str, fields: dict | None, host: str) -> tuple[int, dict]:
        if fields is None:
            return 200, {"devices": self.store.devices(owner)}
        action = fields.get("action")
        if action == "remove" and fields.keys() == {"action", "id"}:
            identifier = fields["id"]
            if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
                raise ValueError
            self.store.remove(owner, identifier)
            return 200, {"devices": self.store.devices(owner)}

        device = _device(owner, fields.get("device"))
        args = fields.keys() - {"action", "device"}
        if action == "disconnect" and not args:
            self.store.remove(owner, device)
            return 200, {"ok": True}
        if action == "settings" and args <= {"test"}:
            result = {"devices": self.store.devices(owner), "current": device}
            if "test" in args:
                marker = fields["test"]
                if not isinstance(marker, str) or not re.fullmatch(r"[A-Za-z0-9_-]{24}", marker):
                    raise ValueError
                result["test_status"] = self.store.test_status(owner, device, marker)
            try:
                contact(host)
                public_key = self.push.public_key(create=True)
            except Exception:
                # O portal continua disponível durante a atualização das dependências.
                public_key = None
            return 200, {**result, "public_key": public_key}
        if action == "claim" and not args:
            return 200, self.store.claim(owner, device)
        if action == "ack" and args == {"ticket"}:
            if not isinstance(fields["ticket"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{24}", fields["ticket"]):
                raise ValueError
            self.store.acknowledge(device, fields["ticket"])
            return 200, {"ok": True}
        if action == "register" and args == {"label", "subscription"}:
            label = fields["label"]
            if not isinstance(label, str) or not label.isprintable() or not 1 <= len(label.strip()) <= 64:
                raise ValueError
            subscription = fields["subscription"]
            subject = None
            if subscription is not None:
                subject = contact(host)
                validate_subscription(subscription)
                try:
                    self.push.public_key()
                except Exception:
                    return _error(503, "push_unavailable", "Atualize o painel e confira a instalação do Web Push.")
            if not self.store.register(owner, device, label.strip(), subscription, subject):
                return _error(409, "subscription_conflict", "Remova a inscrição anterior no navegador e tente novamente.")
            return 200, {"devices": self.store.devices(owner), "current": device}
        if action == "email" and args == {"enabled"} and type(fields["enabled"]) is bool:
            if self.store.set_email(owner, device, fields["enabled"]):
                return 200, {"devices": self.store.devices(owner)}
        elif action == "test" and not args:
            result, notice = self.store.test(owner, device)
            if result == "limited":
                return _error(429, "rate_limited", "Aguarde dez segundos antes de testar novamente.")
            if result != "missing":
                self.wake.set()
                return 202, {"channel": result, "id": notice}
        else:
            raise ValueError
        return _error(404, "not_found", "Este dispositivo não está cadastrado. Atualize a página.")

    def deliver_one(self) -> bool:
        item = self.store.reserve()
        if item is None:
            return False
        # A transação já terminou. DNS, criptografia e HTTPS nunca bloqueiam a fila do agente.
        status, delay = 0, 0
        try:
            if web_recipient(self.root)["id"] != item.owner:
                status = 403
            else:
                payload = {"id": item.notice, "kind": item.kind, "conversation": item.conversation,
                           "title": identity(self.root)[:80]}
                ttl = max(1, min(PUSH_TTL, int(item.created + PUSH_TTL - time.time())))
                status, delay = self.push.send(json.loads(item.subscription), item.subject, payload,
                                               min(ttl, 60) if item.kind == TEST else ttl)
        except RpcError:
            status = 403
        except Exception:
            # Nem a URL secreta de push nem a resposta do provedor podem chegar ao log.
            status = 0
        if not self.stopped.is_set():
            state = self.store.finish(item, status, delay)
            if state in ("failed", "expired", "push"):
                self._diagnostic(state, http_status=status, count=item.attempt)
        return True

    def _diagnostic(self, state, **detail):
        # Falhas do arquivo de status não devem interromper o entregador.
        with suppress(OSError, ValueError, TypeError):
            self.gateway._diagnostic("web.notification", state=state, **detail)

    def _run(self):
        cleanup_at = 0
        while not self.stopped.is_set():
            self.wake.clear()
            try:
                if time.monotonic() >= cleanup_at:
                    self.store.prune()
                    cleanup_at = time.monotonic() + 600
                if self.deliver_one():
                    continue
                delay = self.store.next_delay()
            except Exception:
                if self.stopped.is_set():
                    break
                self._diagnostic("unavailable")
                delay = 15
            self.wake.wait(delay)
