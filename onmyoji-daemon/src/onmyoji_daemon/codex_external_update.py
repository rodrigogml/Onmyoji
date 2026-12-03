"""Atualiza uma instalação externa do Codex por um procedimento local autorizado."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import tomllib
from collections.abc import Callable

from .codex_cli_configuration import CodexCliConfigurationError
from .setup_codex_jobs import kill_worker


CONFIGURATION = Path("configs/codex-cli-update.toml")
_COMMAND_TIMEOUT = 600
_MAX_CONFIGURATION_BYTES = 16 * 1024


@dataclass(frozen=True)
class ExternalCodexUpdater:
    """Associa uma instalação existente ao comando local responsável por atualizá-la."""

    executable: str
    command: tuple[str, ...]

    def run(self, root: Path, cancelled: Callable[[], bool]) -> None:
        """Executa o comando sob a conta do Gateway, sem entrada interativa."""
        try:
            temporary = root / "tmp"
            if temporary.resolve() != temporary:
                raise ValueError
            temporary.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix="codex-update-", dir=temporary) as work:
                environment = {**os.environ, "CODEX_NON_INTERACTIVE": "1"}
                with subprocess.Popen(
                    self.command, cwd=work, env=environment, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}),
                ) as process:
                    deadline = time.monotonic() + _COMMAND_TIMEOUT
                    try:
                        while process.poll() is None:
                            if cancelled() or time.monotonic() >= deadline:
                                raise CodexCliConfigurationError("update_interrupted", "A atualização externa do Codex foi interrompida.")
                            try:
                                process.wait(timeout=0.25)
                            except subprocess.TimeoutExpired:
                                continue
                    finally:
                        if process.poll() is None:
                            kill_worker(process)
                    if process.returncode != 0:
                        raise CodexCliConfigurationError("update_failed", "O atualizador externo retornou uma falha.")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise CodexCliConfigurationError("update_failed", "Não foi possível executar o atualizador externo do Codex.") from error


def external_codex_updater(root: Path, active: Path) -> ExternalCodexUpdater | None:
    """Lê o procedimento autorizado para o executável ativo.

    O painel não fornece caminhos, programas nem argumentos. A autorização
    é definida fora dele e vale apenas quando seu caminho resolve para o
    mesmo binário ativo. O caminho autorizado também pode ser um seletor
    estável da instalação externa, como /opt/codex/current/bin/codex.
    """
    path = root / CONFIGURATION
    try:
        if path.resolve() != path:
            raise ValueError
        with path.open("rb") as file:
            content = file.read(_MAX_CONFIGURATION_BYTES + 1)
        if len(content) > _MAX_CONFIGURATION_BYTES:
            raise ValueError
        document = tomllib.loads(content.decode("utf-8"))
        if document.keys() != {"schema_version", "executable", "command"} or type(document["schema_version"]) is not int or document["schema_version"] != 1:
            raise ValueError
        executable, command = document["executable"], document["command"]
        if not isinstance(executable, str) or not Path(executable).is_absolute():
            raise ValueError
        if not isinstance(command, list) or not 1 <= len(command) <= 32 or any(
            not isinstance(argument, str) or len(argument) > 4096 or "\0" in argument for argument in command
        ):
            raise ValueError
        executable_path = Path(executable)
        if executable_path.resolve() != active:
            return None
        updater = Path(command[0])
        if not updater.is_absolute() or not updater.is_file() or not os.access(updater, os.X_OK):
            raise ValueError
        return ExternalCodexUpdater(str(executable_path), tuple(command))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RuntimeError) as error:
        raise CodexCliConfigurationError("update_configuration_invalid", "A configuração local do atualizador externo do Codex é inválida.") from error
