"""Lista de tarefas e delegação da instância."""

from pathlib import Path

from ..rpc import RpcError


class TasksError(RpcError):
    """Erro de contrato da lista de tarefas, com código público estável."""


MANAGED_BY = "onmyoji.tasks"
SCHEDULE_PREFIX = "onmyoji-tasks-"
GENERATED_SCHEDULES = Path("state/daemon/services/tasks/schedules")
