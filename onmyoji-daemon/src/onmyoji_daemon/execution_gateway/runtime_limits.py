"""Limites da instância em uso pelo escalonador e pelos turnos ativos."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import threading
import time


class ConversationCapacity:
    """Reduções deixam as vagas ocupadas escoar. O objeto é estável até a última liberação."""

    def __init__(self, maximum: int):
        self._changed = threading.Condition()
        self._maximum = maximum
        self._used = 0

    def resize(self, maximum: int) -> None:
        with self._changed:
            self._maximum = maximum
            self._changed.notify_all()

    def acquire(self, blocking: bool = True, timeout: float | None = None) -> bool:
        with self._changed:
            if not self._changed.wait_for(lambda: self._used < self._maximum, timeout if blocking else 0):
                return False
            self._used += 1
            return True

    def release(self) -> None:
        with self._changed:
            if not self._used:
                raise ValueError("Não há vaga de execução a liberar.")
            self._used -= 1
            self._changed.notify()


@dataclass
class TurnDeadline:
    """O relógio monotônico governa a espera. A hora civil permite persistir o vencimento."""

    duration: float | None
    start: float = field(default_factory=time.monotonic)
    wall_start: float = field(default_factory=time.time)

    @property
    def timestamp(self) -> float | None:
        return None if self.duration is None else self.wall_start + self.duration

    def remaining(self) -> float:
        return float("inf") if self.duration is None else self.start + self.duration - time.monotonic()

    def extend(self, duration: float | None) -> bool:
        if self.duration is None or duration is not None and duration <= self.duration:
            return False
        self.duration = duration
        return True


def begin_turn(gateway, active) -> TurnDeadline:
    """Registra o prazo na confirmação de início, antes da espera pelo resultado."""
    with gateway.database_lock, gateway.app_server_lock, gateway.database:
        if active.deadline is None:
            active.deadline = TurnDeadline(gateway.settings.turn_timeout)
        gateway.database.execute("UPDATE execution_turns SET deadline=? WHERE execution_id=? AND state='active'",
                                 (active.deadline.timestamp, active.execution_id))
        return active.deadline


def apply_policy(gateway, values: dict) -> None:
    """Publica limites já validados sem suspender turnos, perder reservas ou retomar filas."""
    duration = values["turn_timeout_seconds"] if values["turn_timeout_enabled"] else None
    with gateway.database_lock, gateway.app_server_lock, gateway.database:
        gateway.settings = replace(
            gateway.settings,
            parallel=values["max_parallel_conversations"],
            turn_timeout=duration,
            max_pending_items=values["max_pending_items"],
            max_global_pending_items=values["max_global_pending_items"],
            interrupt_grace_seconds=values["interrupt_grace_seconds"],
            post_turn_results=values["post_turn_results"],
        )
        gateway.work.resize(gateway.settings.parallel)
        gateway.related_work.enabled = gateway.settings.post_turn_results
        for active in gateway.app_turns.values():
            clock = active.deadline
            if (clock is None or active.completed.is_set() or active.cancel_requested
                    or not clock.extend(duration)):
                continue
            gateway.database.execute("UPDATE execution_turns SET deadline=? WHERE execution_id=? AND state='active'",
                                     (clock.timestamp, active.execution_id))
            for question in getattr(active, "web_question_requests", {}).values():
                question.changed.set()
    with gateway.workers_changed:
        gateway.workers_changed.notify_all()
