"""Ferramentas para acompanhamento e baixa das tarefas delegadas."""

from ..rpc import RpcError, call
from ..supervisor import endpoint


class TasksToolRegistry:
    """Aceita apenas o token da tentativa emitido pelo Gateway de execução."""

    def __init__(self, root):
        self.root = root

    @staticmethod
    def definitions():
        token = {"type": "string", "pattern": "^[A-Za-z0-9_-]{43}$"}
        message = {"type": "string", "minLength": 1, "maxLength": 300}
        tools = (
            ("complete", "summary", "Dá baixa na tarefa atual ou solicita a validação obrigatória do usuário."),
            ("await_user", "reason", "Registra que a tarefa atual aguarda informação do usuário."),
        )
        return [{"name": f"tasks.{name}", "description": description, "input_schema": {
            "type": "object", "properties": {"run_token": token, key: message}, "required": ["run_token", key],
            "additionalProperties": False,
        }} for name, key, description in tools]

    def call(self, name, arguments):
        if name not in {"tasks.complete", "tasks.await_user"}:
            raise RpcError("Operação de Tarefas inválida.", "invalid_request")
        return call(*endpoint(self.root), name, arguments)
