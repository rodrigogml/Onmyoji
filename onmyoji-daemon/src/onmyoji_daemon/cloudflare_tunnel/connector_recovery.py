"""Prazos de recuperação do transporte de um conector gerenciado."""
from __future__ import annotations

import math
import random
from typing import Any


class ConnectorRecovery:
    """Dá tempo à reconexão nativa e limita retentativas de partida.

    Cada proprietário mantém uma política por identidade de conector e
    serializa as chamadas. Os prazos usam o mesmo relógio monotônico.
    """

    def __init__(self, *, grace_seconds: float = 75.0, stable_seconds: float = 30.0):
        self.grace_seconds = grace_seconds
        self.stable_seconds = stable_seconds
        self.reset()

    def reset(self) -> None:
        self.starting = False
        self.unready_since: float | None = None
        self.ready_since: float | None = None
        self.next_attempt_at: float | None = None
        self.failed_attempts = 0

    def due(self, now: float) -> bool:
        return self.next_attempt_at is None or now >= self.next_attempt_at

    def started(self, now: float) -> None:
        """Concede uma nova janela de conexão a um processo recém-iniciado."""
        self.starting = True
        self.unready_since, self.ready_since = now, None
        self.next_attempt_at = None

    def failed(self, now: float) -> None:
        """Agenda uma nova tentativa com espera progressiva de até 60 segundos."""
        self.failed_attempts += 1
        self.ready_since = None
        limit = min(60.0, 2.0 ** min(self.failed_attempts, 6))
        self.next_attempt_at = now + random.uniform(max(2.0, limit * 0.8), limit)

    def observe(self, connected: bool, now: float) -> bool:
        """Indica quando substituir um conector vivo continuamente sem prontidão."""
        if connected:
            self.starting = False
            self.unready_since = None
            if self.ready_since is None:
                self.ready_since = now
            if now - self.ready_since >= self.stable_seconds:
                self.failed_attempts = 0
                self.next_attempt_at = None
            return False
        self.ready_since = None
        if self.unready_since is None:
            self.unready_since = now
        # A partida também precisa de tempo para o fallback nativo de QUIC para HTTP/2.
        grace = self.grace_seconds * (2 if self.starting else 1)
        return now - self.unready_since >= grace and self.due(now)

    def status(self, now: float) -> dict[str, Any]:
        return {
            "unready_seconds": int(max(0.0, now - self.unready_since)) if self.unready_since is not None else None,
            "retry_in_seconds": math.ceil(max(0.0, self.next_attempt_at - now)) if self.next_attempt_at is not None else None,
            "failed_attempts": self.failed_attempts,
        }
