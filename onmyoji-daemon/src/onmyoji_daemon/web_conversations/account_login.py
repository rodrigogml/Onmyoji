"""Autorização do Codex no App Server compartilhado pela instância."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import queue
import secrets
import threading
import time
from typing import Any

from ..codex_app_server import CodexProtocolError
from ..codex_execution import CodexExecutionError
from ..setup_codex_login import LOGIN_TIMEOUT_SECONDS, device_login_challenge
from ..telegram_process import ProcessRecoveryError
from .repository import WebConversationError
from .usage_details import project_account


_RESULT_SECONDS = 300
_RPC_FAILURES = (CodexProtocolError, CodexExecutionError, ProcessRecoveryError, OSError)
_LOGIN_FAILURES = (*_RPC_FAILURES, ValueError, AttributeError)
_MESSAGES = {
    "idle": "",
    "starting": "Iniciando a autorização do Codex…",
    "awaiting_authorization": "Abra o endereço da OpenAI e informe o código para autorizar o Codex.",
    "validating": "Confirmando a conta conectada ao Codex…",
    "cancelling": "Cancelando a autorização do Codex…",
    "connected": "Conta ChatGPT conectada ao Codex.",
    "signing_out": "Saindo da conta ChatGPT no Codex…",
    "signed_out": "Conta ChatGPT desconectada do Codex.",
    "failed": "Não foi possível concluir a autorização do Codex. Confira o login por dispositivo e tente novamente.",
    "cancelled": "Autorização do Codex cancelada.",
    "expired": "O prazo para autorizar o Codex terminou. Inicie um novo login.",
}
_ADMISSION = {
    "login_unavailable": "O login exige o Codex App Server habilitado.",
    "login_updating": "Aguarde a atualização do Codex terminar.",
    "login_busy": "Já existe uma operação da conta Codex em andamento.",
    "login_runtime_busy": "Aguarde as execuções e operações pendentes do Codex antes de trocar a conta.",
}


@dataclass
class _LoginJob:
    owner: str
    id: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    deadline: float = field(default_factory=lambda: time.monotonic() + LOGIN_TIMEOUT_SECONDS)
    expires_at: int = field(default_factory=lambda: int(time.time() + LOGIN_TIMEOUT_SECONDS))
    status: str = "starting"
    error: str = ""
    challenge: tuple[str, str] | None = None
    completed_at: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    events: queue.Queue[tuple[str, object, bool, str]] = field(default_factory=lambda: queue.Queue(maxsize=32))
    session: dict[str, Any] = field(init=False)

    def __post_init__(self):
        self.session = {"state": "starting", "epoch": None, "observer": self.observe}

    def observe(self, method, params, epoch):
        try:
            self.events.put_nowait((method, params.get("loginId"), params.get("success") is True, epoch))
        except queue.Full:
            pass

    def public(self) -> dict:
        status = self.status
        if status == "awaiting_authorization" and time.monotonic() >= self.deadline:
            status = "cancelling"
        result = {"status": status, "job": self.id, "message": self.error or _MESSAGES[status]}
        if status == "awaiting_authorization" and self.challenge is not None:
            result.update(url=self.challenge[0], code=self.challenge[1], expires_at=self.expires_at)
        return result


class WebCodexLogin:
    """Mantém a autorização da conta do painel na mesma sessão do Gateway."""

    def __init__(self, gateway, invalidate: Callable[[], None]):
        self.gateway, self.invalidate = gateway, invalidate
        self.lock = threading.Lock()
        self.job = None
        self.worker = None
        self.closed = False

    def public(self, owner):
        with self.lock:
            job = self.job
            if job is None or job.owner != owner or (
                    job.completed_at is not None and time.monotonic() - job.completed_at >= _RESULT_SECONDS):
                return {"status": "idle", "message": _MESSAGES["idle"]}
            return job.public()

    def start(self, owner):
        return self._start_job(owner, "starting", self._run)

    def logout(self, owner):
        return self._start_job(owner, "signing_out", self._run_logout)

    def _start_job(self, owner, status, run):
        with self.lock:
            if self.closed:
                raise WebConversationError("login_unavailable", _ADMISSION["login_unavailable"])
            job = _LoginJob(owner, status=status)
            if reason := self.gateway._reserve_device_login(job.session):
                raise WebConversationError(reason, _ADMISSION[reason])
            self.job = job
            self.worker = threading.Thread(target=run, args=(job,), daemon=True, name="web-codex-login")
            try:
                self.worker.start()
            except RuntimeError:
                self.job = self.worker = None
                self.gateway._login_release(job.session)
                raise
            return job.public()

    def cancel(self, owner, identifier):
        with self.lock:
            job = self.job
            if job is None or job.owner != owner or not secrets.compare_digest(job.id, identifier):
                raise WebConversationError("login_job_missing", "Não há autorização do Codex para este pedido.")
            if job.status in ("starting", "awaiting_authorization"):
                job.status, job.challenge = "cancelling", None
                job.cancel.set()
            return job.public()

    def close(self):
        with self.lock:
            self.closed = True
            if self.job is not None:
                self.job.cancel.set()
            worker = self.worker
        if worker is not None:
            worker.join(timeout=3)

    def _interruption(self, job):
        if job.cancel.is_set() or self.gateway.stop_event.is_set():
            return "cancelled"
        return "expired" if time.monotonic() >= job.deadline else None

    def _finish(self, job, status, error=""):
        # A autenticação pode ter mudado mesmo quando o processo não confirmou
        # o resultado. A próxima consulta deve ler a conta do App Server.
        try:
            self.invalidate()
        finally:
            with self.lock:
                self.gateway._login_release(job.session)
                job.status, job.error, job.challenge = status, error, None
                job.completed_at = time.monotonic()

    def _account_status(self, client, epoch):
        account = client.request("account/read", {"refreshToken": False}, timeout=8, process_epoch=epoch)
        if self.gateway.app_server is client and client.running() and client.process_epoch == epoch:
            return project_account(account)[0]
        return "unavailable"

    def _run_logout(self, job):
        status = "failed"
        error = "O Codex não confirmou a saída. Confira a conta atual antes de tentar novamente."
        try:
            if outcome := self._interruption(job):
                status, error = outcome, ""
                return
            client = self.gateway._app_client()
            epoch = client.process_epoch
            if not isinstance(epoch, str) or not epoch:
                return
            with self.gateway._login_lock:
                job.session["epoch"] = epoch
            account_status = self._account_status(client, epoch)
            if account_status == "signed_out":
                status, error = "signed_out", ""
                return
            if account_status != "connected":
                error = "O Codex não confirmou uma conta ChatGPT para desconectar."
                return
            if outcome := self._interruption(job):
                status, error = outcome, ""
                return
            try:
                client.request("account/logout", {}, timeout=25, process_epoch=epoch)
            except CodexProtocolError as failure:
                if not failure.acceptance_unknown:
                    raise
            # Consulte a mesma instância mesmo se o retorno da saída se perder.
            # Repetir a mutação poderia encerrar outra conta após um novo login.
            if self._account_status(client, epoch) == "signed_out":
                status, error = "signed_out", ""
        except _LOGIN_FAILURES:
            pass  # A resposta privada do App Server não entra em logs ou mensagens.
        finally:
            self._finish(job, status, error)

    @staticmethod
    def _completion(job, epoch, login_id, timeout):
        deadline = time.monotonic() + timeout
        for _ in range(job.events.maxsize):
            try:
                method, identifier, success, actual = job.events.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                return None
            if actual != epoch:
                continue
            if method == "transport/lost":
                raise CodexProtocolError("O App Server encerrou durante a autorização.", kind="transport_lost")
            if method == "account/login/completed" and identifier == login_id:
                return success
        return None

    def _await_authorization(self, job, client, epoch, login_id):
        while True:
            completed = self._completion(job, epoch, login_id, 0.2)
            if completed is not None:
                return completed, None
            interruption = self._interruption(job)
            if interruption:
                break
        with self.lock:
            job.status, job.challenge = "cancelling", None
        result = client.request("account/login/cancel", {"loginId": login_id}, timeout=8, process_epoch=epoch)
        if result.get("status") == "canceled":
            completed = self._completion(job, epoch, login_id, 0)
            if completed is True:
                return True, None
            return None, interruption
        # Um resultado notFound pode significar que a autorização concluiu
        # enquanto o cancelamento era enviado. Só o evento correspondente decide.
        completed = self._completion(job, epoch, login_id, 2)
        if completed is not None:
            return completed, None
        return None, "expired" if interruption == "expired" else "failed"

    def _run(self, job):
        status, error, login_id, settled = "failed", "", None, False
        try:
            if interruption := self._interruption(job):
                status = interruption
                return
            client = self.gateway._app_client()
            epoch = client.process_epoch
            if not isinstance(epoch, str) or not epoch:
                return
            with self.gateway._login_lock:
                job.session["epoch"] = epoch
            if interruption := self._interruption(job):
                status = interruption
                return
            response = client.request(
                "account/login/start", {"type": "chatgptDeviceCode"}, timeout=30, process_epoch=epoch,
            )
            received_id = response.get("loginId")
            if not isinstance(received_id, str) or not received_id or len(received_id) > 256:
                return
            login_id = received_id
            challenge = device_login_challenge(response)
            # A confirmação pode chegar antes de account/login/start retornar.
            completed = self._completion(job, epoch, login_id, 0)
            if completed is None:
                with self.lock:
                    if not self._interruption(job):
                        job.status, job.challenge = "awaiting_authorization", challenge
                settled = True  # A espera é responsável pela única tentativa de cancelar.
                completed, outcome = self._await_authorization(job, client, epoch, login_id)
                if outcome:
                    status = outcome
                    if status == "failed":
                        error = "O Codex não confirmou o cancelamento. Confira a conta atual antes de tentar novamente."
                    return
            settled = True
            if completed is not True:
                return
            with self.lock:
                job.status, job.challenge = "validating", None
            if self._account_status(client, epoch) == "connected":
                status = "connected"
                return
            error = "O Codex não confirmou a conta ChatGPT depois da autorização."
        except _LOGIN_FAILURES:
            pass  # A resposta privada do App Server não entra em logs ou mensagens.
        finally:
            if login_id and not settled:
                try:
                    client.request("account/login/cancel", {"loginId": login_id}, timeout=5, process_epoch=epoch)
                except _RPC_FAILURES:
                    pass
            self._finish(job, status, error)
